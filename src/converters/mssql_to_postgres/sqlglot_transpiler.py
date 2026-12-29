"""Translate one embedded T-SQL statement to PostgreSQL with SQLGlot."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.dynamic_sql import (
    resolve_sequence_nextval_sql,
    split_sql_commas,
)
from src.converters.mssql_to_postgres.function_handlers import (
    FunctionHandlerError,
    apply_mssql_function_handler,
)
from src.converters.mssql_to_postgres.query_handlers import (
    QueryHandlerError,
    apply_mssql_query_handlers,
    rewrite_mssql_joined_delete,
    rewrite_mssql_joined_update,
    rewrite_mssql_updatable_cte,
)


class SQLFragmentTranslationError(ValueError):
    """Raised when SQLGlot cannot safely translate a SQL fragment."""


_IDENTIFIER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_SIMPLE_DELETE_TOP = re.compile(
    r"(?is)(?P<prefix>\bDELETE\s+)TOP\s*\(\s*(?P<count>[^()]+?)\s*\)"
    r"\s+(?P<percent>PERCENT\s+)?FROM\s+"
    r"(?P<table>(?:\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$]*)"
    r"(?:\s*\.\s*(?:\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$]*))*)"
    r"(?:\s+(?:AS\s+)?(?P<alias>(?!WHERE\b)(?:\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$]*)))?"
    r"(?P<where>\s+WHERE\s+[\s\S]*?)?(?P<semicolon>\s*;?)\s*$"
)
_SIMPLE_DELETE_TOP_COUNT = re.compile(r"(?:\d+|@[A-Za-z_][\w$]*)\Z")


def strip_tsql_national_string_prefixes(sql: str) -> str:
    """Remove T-SQL N prefixes from string literals without changing quoted text."""
    result = []
    index = 0
    while index < len(sql):
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            end = len(sql) if end < 0 else end
            result.append(sql[index:end])
            index = end
            continue

        if sql.startswith("/*", index):
            start = index
            index += 2
            depth = 1
            while index < len(sql) and depth:
                if sql.startswith("/*", index):
                    depth += 1
                    index += 2
                elif sql.startswith("*/", index):
                    depth -= 1
                    index += 2
                else:
                    index += 1
            result.append(sql[start:index])
            continue

        if sql[index] == "'":
            start = index
            escape_string = (
                index > 0
                and sql[index - 1] in "eE"
                and (
                    index == 1
                    or not (sql[index - 2].isalnum() or sql[index - 2] in "_$")
                )
            )
            index += 1
            while index < len(sql):
                if escape_string and sql[index] == "\\" and index + 1 < len(sql):
                    index += 2
                    continue
                if sql[index] == "'":
                    if index + 1 < len(sql) and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            result.append(sql[start:index])
            continue

        if sql[index] in {'"', '['}:
            opening = sql[index]
            closing = ']' if opening == '[' else opening
            start = index
            index += 1
            while index < len(sql):
                if sql[index] == closing:
                    if index + 1 < len(sql) and sql[index + 1] == closing:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            result.append(sql[start:index])
            continue

        if sql[index] == "$":
            delimiter = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|)\$", sql[index:])
            if delimiter:
                marker = delimiter.group(0)
                end = sql.find(marker, index + len(marker))
                if end >= 0:
                    end += len(marker)
                    result.append(sql[index:end])
                    index = end
                    continue

        previous_is_identifier = (
            index > 0
            and (sql[index - 1].isalnum() or sql[index - 1] in "_$")
        )
        if (
            sql[index] in "nN"
            and index + 1 < len(sql)
            and sql[index + 1] == "'"
            and not previous_is_identifier
        ):
            index += 1
            continue

        result.append(sql[index])
        index += 1

    return "".join(result)


def transpile_tsql_statement_to_postgres(
    sql: str,
    statement_kind: str | None = None,
    variable_names: dict[str, str] | None = None,
    function_handlers: dict[str, str] | None = None,
    datatype_mappings: dict[str, str] | None = None,
    function_handler_options: dict[str, dict[str, Any]] | None = None,
    function_mappings: dict[str, str] | None = None,
    variable_types: dict[str, str] | None = None,
    syntax_handlers: dict[str, str] | None = None,
    syntax_handler_options: dict[str, dict[str, Any]] | None = None,
    remove_select_into: bool = False,
    json_document_variables: dict[str, str] | None = None,
    sequence_value_config: dict[str, Any] | None = None,
    tvp_sources: dict[str, str] | None = None,
    openxml_handles: dict[str, str] | None = None,
) -> str:
    """Transpile a complete embedded statement, never a procedure body.

    ``statement_kind`` is omitted only for an IR node ANTLR could not classify.
    Such nodes retain the prior guard that only SQLGlot DDL/DML expressions are
    emitted as statements.
    """
    try:
        import sqlglot
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate T-SQL query fragments. Install project dependencies."
        ) from exc

    sql = strip_tsql_national_string_prefixes(sql)
    sql = _rewrite_simple_delete_top(sql)
    if statement_kind is None:
        _ensure_generic_statement_is_dml(sql)

    # PostgreSQL has no MAXRECURSION query hint. Capture the requested limit,
    # remove the SQL Server-only OPTION clause, and later apply the limit to
    # the recursive member of a CTE that carries an incrementing depth column.
    recursion_limit = None
    maxrecursion = re.search(
        r"\bOPTION\s*\(\s*MAXRECURSION\s+(\d+)\s*\)\s*;?\s*$",
        sql,
        re.IGNORECASE,
    )
    if maxrecursion:
        recursion_limit = int(maxrecursion.group(1))
        sql = sql[:maxrecursion.start()].rstrip().rstrip(";")

    sql = _rewrite_for_xml_path_stuff_aggregation(sql)
    sql = _rewrite_openxml_clauses(
        sql,
        datatype_mappings=datatype_mappings,
        syntax_handlers=syntax_handlers,
        syntax_handler_options=syntax_handler_options,
        openxml_handles=openxml_handles,
    )

    handlers = {
        name.strip().upper().removesuffix("()"): value
        for name, value in (function_handlers or {}).items()
    }
    direct_function_mappings = {
        name.strip().upper().removesuffix("()"): target
        for name, target in (function_mappings or {}).items()
        if name.strip().upper().removesuffix("()") not in handlers
    }
    sql_with_markers, function_aliases, _ = _map_sql_tokens(
        _map_temp_table_names(sql),
        variable_names or {},
        {**handlers, **{name: "" for name in direct_function_mappings}},
        zero_arg_functions=set(direct_function_mappings),
        map_merge_action=bool(statement_kind and statement_kind.lower() == "merge"),
    )
    try:
        read_dialect = "tsql"
        tablesample_options = (syntax_handler_options or {}).get("TABLESAMPLE", {})
        if tablesample_options:
            from sqlglot.dialects.tsql import TSQL

            read_dialect = type(
                "ConfiguredMSSQLDialect",
                (TSQL,),
                {
                    "TABLESAMPLE_SIZE_IS_PERCENT": (
                        str(tablesample_options.get("default_unit", "")).upper()
                        == "PERCENT"
                    )
                },
            )
        expressions = sqlglot.parse(sql_with_markers, read=read_dialect)
        expressions = [
            _normalize_tsql_top_with_ties(expression, sqlglot.exp)
            for expression in expressions
            if expression is not None
        ]
        expressions = [
            _mark_recursive_ctes(expression, sqlglot.exp)
            for expression in expressions
            if expression is not None
        ]
        if recursion_limit:
            expressions = [
                _apply_maxrecursion_limit(expression, recursion_limit, sqlglot.exp)
                for expression in expressions
            ]
        expressions = [
            rewrite_mssql_joined_delete(expression, sqlglot)
            for expression in expressions
        ]
        expressions = [
            rewrite_mssql_joined_update(expression, sqlglot)
            for expression in expressions
        ]
        expressions = [
            rewrite_mssql_updatable_cte(expression, sqlglot)
            for expression in expressions
        ]
        if remove_select_into:
            if len(expressions) != 1 or not isinstance(expressions[0], sqlglot.exp.Select):
                raise SQLFragmentTranslationError(
                    "SELECT INTO table conversion requires one top-level SELECT statement."
                )
            if expressions[0].args.get("into") is None:
                raise SQLFragmentTranslationError(
                    "SQLGlot did not identify the SELECT INTO target clause."
                )
            expressions[0].set("into", None)
        expressions = [
            _normalize_tsql_merge_output(expression, sqlglot.exp)
            for expression in expressions
        ]
        expressions = [
            apply_mssql_query_handlers(
                expression,
                sqlglot,
                syntax_handlers,
                syntax_handler_options,
                datatype_mappings=datatype_mappings,
            )
            for expression in expressions
        ]
        expressions = [
            _quote_postgres_keyword_aliases(expression, sqlglot)
            for expression in expressions
        ]
        expressions = [
            _rewrite_boolean_name_contexts(
                expression,
                sqlglot.exp,
                variable_types=variable_types or {},
                datatype_mappings=datatype_mappings or {},
            )
            for expression in expressions
        ]
        expressions = [
            _rewrite_tsql_string_addition(expression, sqlglot, variable_types or {})
            for expression in expressions
        ]
        expressions = [
            _use_cached_json_documents(
                expression, sqlglot, function_aliases,
                json_document_variables or {},
            )
            for expression in expressions
        ]
        if tvp_sources:
            expressions = [
                _rewrite_tvp_table_sources(expression, sqlglot, tvp_sources)
                for expression in expressions
            ]
        datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
        expressions = [
            item.transform(
                lambda node: _apply_data_type_mapping(
                    node, datatype_converter, sqlglot
                )
            )
            for item in expressions
            if item is not None
        ]
        matched_handlers: set[str] = set()
        error_number_options = (function_handler_options or {}).get("ERROR_NUMBER", {})
        if isinstance(error_number_options, dict):
            expressions = [
                _rewrite_error_number_comparisons(
                    item, function_aliases, error_number_options, matched_handlers, sqlglot.exp
                )
                for item in expressions
            ]
        expressions = [
            item.transform(
                lambda node: _apply_function_handler(
                    node,
                    handlers,
                    function_aliases,
                    sqlglot,
                    matched_handlers,
                    function_handler_options,
                    datatype_mappings,
                )
            )
            for item in expressions
            if item is not None
        ]
        expressions = [
            _rewrite_isjson_predicates(expression, sqlglot)
            for expression in expressions
        ]
        expressions = [
            _apply_direct_function_mappings(
                expression, function_aliases, direct_function_mappings, sqlglot
            )
            for expression in expressions
        ]
        expressions = [
            _apply_current_timestamp_mapping(
                expression, direct_function_mappings, sqlglot, sqlglot.exp
            )
            for expression in expressions
        ]
        expressions = [
            _restore_string_split_value_column(expression, sqlglot.exp)
            for expression in expressions
        ]
        expressions = [
            _rewrite_tsql_next_value_for(
                expression, sqlglot, sequence_value_config
            )
            for expression in expressions
        ]
        requested_handlers = set(function_aliases.values()) & set(handlers)
        missed_handlers = requested_handlers - matched_handlers
        if missed_handlers:
            raise SQLFragmentTranslationError(
                "SQLGlot did not expose mapped function call(s) as supported AST nodes: "
                + ", ".join(sorted(missed_handlers))
            )
        statements = [
            _render_switchoffset_comments(
                expression,
                expression.sql(dialect="postgres", unsupported_level=ErrorLevel.RAISE),
            )
            for expression in expressions
        ]
    except SQLFragmentTranslationError:
        raise
    except QueryHandlerError as exc:
        raise SQLFragmentTranslationError(str(exc)) from exc
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not translate the T-SQL statement: {exc}"
        ) from exc

    if len(statements) != 1 or not statements[0].strip():
        raise SQLFragmentTranslationError(
            "Expected exactly one embedded SQL statement."
        )
    postgres_sql = statements[0].strip().rstrip(";").rstrip()
    postgres_sql = _rewrite_bytea_hex_literals(postgres_sql)
    if statement_kind and statement_kind.lower() in {"insert", "update", "delete"}:
        _ensure_no_unhandled_returning(postgres_sql)
    return postgres_sql

    
def _render_switchoffset_comments(expression, rendered: str) -> str:
    """Place SWITCHOFFSET notes immediately around their select expression."""
    for node in expression.walk():
        comments = node.meta.get("switchoffset_comments")
        if not isinstance(comments, dict):
            continue
        active_sql = node.sql(dialect="postgres")
        if not active_sql or active_sql not in rendered:
            continue
        prefix = (
            f"\n         /* {comments['active']} */\n         "
            if comments.get("active")
            else ""
        )
        suffix = ""
        if comments.get("alternative"):
            suffix = (
                f" /* {comments['alternative']}\n"
                f"   {comments['alternative_sql']} */"
            )
        rendered = rendered.replace(active_sql, prefix + active_sql + suffix, 1)
    return rendered

def _rewrite_bytea_hex_literals(sql: str) -> str:
    """Render SQL Server hex literals cast to BYTEA as PostgreSQL decode calls."""
    pattern = re.compile(
        r"(?is)\bCAST\s*\(\s*[xX]'([0-9a-fA-F]*)'\s+AS\s+BYTEA\s*\)"
    )
    return pattern.sub(lambda match: f"decode('{match.group(1)}', 'hex')", sql)


def _rewrite_simple_delete_top(sql: str) -> str:
    """Rewrite simple DELETE TOP before SQLGlot can misparse TOP as a table alias."""
    match = _SIMPLE_DELETE_TOP.search(sql)
    if not match:
        return sql

    count = match.group("count").strip()
    if match.group("percent"):
        raise SQLFragmentTranslationError("DELETE TOP PERCENT cannot be translated safely.")
    if not _SIMPLE_DELETE_TOP_COUNT.fullmatch(count):
        # Let SQLGlot handle other TOP expressions rather than guessing their
        # meaning in a textual rewrite.
        return sql

    target = match.group("table").strip()
    alias = match.group("alias")
    source_target = target + (f" AS {alias}" if alias else "")
    where = match.group("where") or ""
    predicate = where.strip()[5:].strip() if where else ""
    limited = f"SELECT ctid FROM {source_target}"
    if predicate:
        limited += f" WHERE {predicate}"
    limited += f" LIMIT {count}"
    replacement = (
        f"{match.group('prefix')}FROM {target}"
        f" WHERE ctid IN ({limited}){match.group('semicolon')}"
    )
    return sql[:match.start()] + replacement


_FOR_XML_PATH_STUFF_AGGREGATION = re.compile(
    r"""
    \bSTUFF\s*\(\s*
      \(\s*SELECT\s+
      (?P<separator>N?'(?:''|[^'])*')\s*\+\s*
      (?P<value>[\s\S]+?)\s+FROM\s+
      (?P<query>[\s\S]+?)\s+FOR\s+XML\s+PATH\s*
      \(\s*''\s*\)\s*,\s*TYPE\s*\)
      \s*\.\s*value\s*\(\s*'\.'\s*,\s*'N?VARCHAR\s*\(\s*MAX\s*\)'\s*\)
      \s*,\s*(?P<start>\d+)\s*,\s*(?P<length>\d+)\s*,\s*''\s*\)
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _rewrite_for_xml_path_stuff_aggregation(sql: str) -> str:
    """Lower SQL Server's STUFF/FOR XML PATH string-aggregation idiom."""
    replacements = []
    for match in _FOR_XML_PATH_STUFF_AGGREGATION.finditer(sql):
        if not _is_sql_code_position(sql, match.start()):
            continue

        separator_literal = match.group("separator")
        literal_body = separator_literal[1:] if separator_literal[:1].upper() == "N" else separator_literal
        delimiter = literal_body[1:-1].replace("''", "'")
        start = int(match.group("start"))
        length = int(match.group("length"))
        # STUFF removes the prefixed delimiter only when it begins at position
        # 1 and its deletion length matches that delimiter.
        if start != 1 or length != len(delimiter):
            continue

        source_and_filters = match.group("query").strip()
        order_by = re.search(
            r"\bORDER\s+BY\b([\s\S]*)$",
            source_and_filters,
            re.IGNORECASE,
        )
        order_clause = ""
        if order_by:
            order_clause = " ORDER BY " + order_by.group(1).strip()
            source_and_filters = source_and_filters[:order_by.start()].rstrip()

        value_expression = match.group("value").strip()
        aggregate = (
            f"(SELECT STRING_AGG({value_expression}, {separator_literal}"
            f"{order_clause}) FROM {source_and_filters})"
        )
        replacements.append((match.start(), match.end(), aggregate))

    for start, end, replacement in reversed(replacements):
        sql = sql[:start] + replacement + sql[end:]
    return sql


_OPENXML_CLAUSE_KEYWORD_STOP = frozenset({
    "WHERE", "ORDER", "GROUP", "HAVING", "INNER", "LEFT", "RIGHT", "FULL",
    "CROSS", "OUTER", "JOIN", "ON", "UNION", "EXCEPT", "INTERSECT", "SET",
    "VALUES", "OUTPUT", "RETURNING", "OPTION", "FOR", "INTO", "FROM",
    "USING", "WHEN", "THEN", "ELSE", "END", "AS",
})
_OPENXML_XQUERY_EXT_RE = re.compile(
    r"\bsql\s*:\s*(?:variable|column)\s*\(", re.IGNORECASE
)


def _find_matching_paren(sql: str, open_pos: int) -> int | None:
    """Return index of the matching ')' for '(' at open_pos, skipping literals/comments."""
    depth = 1
    index = open_pos + 1
    while index < len(sql):
        if sql.startswith("--", index):
            newline = sql.find("\n", index + 2)
            index = len(sql) if newline < 0 else newline + 1
            continue
        if sql.startswith("/*", index):
            index = _block_comment_end(sql, index)
            continue
        if sql[index] in {"'", '"', "["}:
            closing = "]" if sql[index] == "[" else sql[index]
            index = _quoted_end(sql, index, closing)
            continue
        if sql[index] == "(":
            depth += 1
        elif sql[index] == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _split_openxml_column_spec(spec: str) -> tuple[str, str, str | None]:
    """Parse '<ColName> <DataType> [ColPattern]' inside OPENXML WITH (...)."""
    stripped = spec.strip()
    ident_match = re.match(
        r"^(?P<ident>\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$]*)\s+(?P<rest>[\s\S]+)$",
        stripped,
    )
    if not ident_match:
        raise SQLFragmentTranslationError(
            f"Unsupported column specification in OPENXML WITH clause: {spec!r}"
        )
    ident = ident_match.group("ident").strip()
    rest = ident_match.group("rest").strip()
    # Find optional trailing string literal ColPattern outside parentheses.
    pattern_start = None
    index = 0
    depth = 0
    while index < len(rest):
        ch = rest[index]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0 and (
            ch == "'"
            or (
                ch in "nN"
                and index + 1 < len(rest)
                and rest[index + 1] == "'"
                and (index == 0 or rest[index - 1].isspace())
            )
        ):
            quote_pos = index if ch == "'" else index + 1
            end_pos = _quoted_end(rest, quote_pos, "'")
            if not rest[end_pos:].strip():
                pattern_start = index
                break
        index += 1

    if pattern_start is not None:
        raw_type = rest[:pattern_start].strip()
        raw_pattern = rest[pattern_start:].strip()
    else:
        raw_type = rest
        raw_pattern = None
    if not raw_type:
        raise SQLFragmentTranslationError(
            f"Missing data type in OPENXML WITH column specification: {spec!r}"
        )
    return ident, raw_type, raw_pattern


def extract_openxml_with_types(sql: str) -> set[str]:
    """Collect T-SQL column data types declared inside OPENXML(...) WITH (...)."""
    found: set[str] = set()
    for match in re.finditer(r"\bOPENXML\s*\(", sql, re.IGNORECASE):
        if not _is_sql_code_position(sql, match.start()):
            continue
        open_paren = sql.find("(", match.start())
        close_paren = _find_matching_paren(sql, open_paren)
        if close_paren is None:
            continue
        after_call = sql[close_paren + 1 :]
        with_match = re.match(r"\s+WITH\s*\(", after_call, re.IGNORECASE)
        if not with_match:
            continue
        with_open = close_paren + 1 + with_match.end() - 1
        with_close = _find_matching_paren(sql, with_open)
        if with_close is None:
            continue
        for item in split_sql_commas(sql[with_open + 1 : with_close]):
            if not item.strip():
                continue
            try:
                _, raw_type, _ = _split_openxml_column_spec(item)
            except SQLFragmentTranslationError:
                continue
            found.add(raw_type)
    return found


def _normalize_openxml_xpath_literal(raw_literal: str, context: str) -> str:
    text = raw_literal.strip()
    if text[:2].upper() == "N'":
        text = text[1:]
    if not (text.startswith("'") and text.endswith("'") and len(text) >= 2):
        raise SQLFragmentTranslationError(
            f"{context} requires a static string XPath literal, got {raw_literal!r}."
        )
    inner = text[1:-1].replace("''", "'")
    if not inner.strip():
        raise SQLFragmentTranslationError(f"{context} XPath expression cannot be empty.")
    if _OPENXML_XQUERY_EXT_RE.search(inner):
        raise SQLFragmentTranslationError(
            f"{context} with sql:variable()/sql:column() cannot be translated to XMLTABLE."
        )
    return "'" + inner.replace("'", "''") + "'"


def _rewrite_openxml_clauses(
    sql: str,
    datatype_mappings: dict[str, str] | None = None,
    syntax_handlers: dict[str, str] | None = None,
    syntax_handler_options: dict[str, dict[str, Any]] | None = None,
    openxml_handles: dict[str, str] | None = None,
) -> str:
    """Lower SQL Server OPENXML(...) WITH (...) sources to PostgreSQL XMLTABLE."""
    matches = [
        match
        for match in re.finditer(r"\bOPENXML\s*\(", sql, re.IGNORECASE)
        if _is_sql_code_position(sql, match.start())
    ]
    if not matches:
        return sql

    handler_name = (syntax_handlers or {}).get("OPENXML", "")
    if handler_name.casefold() != "openxml_handler":
        raise SQLFragmentTranslationError(
            f"No structural query handler is registered for OPENXML (configured handler: {handler_name or 'none'})."
        )
    options = (syntax_handler_options or {}).get("OPENXML", {})
    default_alias = str(options.get("default_alias") or "_openxml").strip() or "_openxml"
    default_flags = int(options.get("default_flags", 1))
    xml_type = str(options.get("xml_type") or "XML").strip() or "XML"
    flag_templates = options.get("flag_path_templates") or {
        "1": "@{column}",
        "2": "{column}",
        "3": "@{column}|{column}",
        "8": "@{column}",
    }

    datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
    handles = {
        str(key).strip().lstrip("@").strip("[]\" ").casefold(): str(val).strip()
        for key, val in (openxml_handles or {}).items()
        if str(key).strip() and str(val).strip()
    }

    replacements: list[tuple[int, int, str]] = []
    for match in matches:
        open_paren = sql.find("(", match.start())
        close_paren = _find_matching_paren(sql, open_paren)
        if close_paren is None:
            raise SQLFragmentTranslationError("Unclosed OPENXML(...) argument list.")
        args = split_sql_commas(sql[open_paren + 1 : close_paren])
        if len(args) not in {2, 3}:
            raise SQLFragmentTranslationError(
                "OPENXML expects 2 or 3 arguments: (idoc, rowpattern[, flags])."
            )
        handle_token = args[0].strip()
        handle_key = handle_token.lstrip("@").strip("[]\" ").casefold()
        xml_source = handles.get(handle_key)
        if not xml_source:
            raise SQLFragmentTranslationError(
                f"OPENXML handle {handle_token!r} has no active sp_xml_preparedocument binding."
            )
        row_xpath_lit = _normalize_openxml_xpath_literal(args[1], "OPENXML rowpattern")
        flags = default_flags
        if len(args) == 3 and args[2].strip():
            flags_str = args[2].strip()
            if not re.fullmatch(r"\d+", flags_str):
                raise SQLFragmentTranslationError(
                    f"OPENXML flags must be an integer constant, got {flags_str!r}."
                )
            flags = int(flags_str)
        flag_mode = str((flags & 3) or 1)
        path_template = str(flag_templates.get(flag_mode) or flag_templates.get("1") or "@{column}")

        after_call = sql[close_paren + 1 :]
        with_match = re.match(r"\s+WITH\s*", after_call, re.IGNORECASE)
        if not with_match:
            raise SQLFragmentTranslationError(
                "OPENXML requires a WITH (...) column schema to translate to PostgreSQL XMLTABLE."
            )
        with_pos = close_paren + 1 + with_match.end()
        if with_pos >= len(sql) or sql[with_pos] != "(":
            raise SQLFragmentTranslationError(
                "OPENXML ... WITH table_name without an explicit column list cannot be "
                "translated to PostgreSQL XMLTABLE without target column metadata."
            )
        with_close = _find_matching_paren(sql, with_pos)
        if with_close is None:
            raise SQLFragmentTranslationError("Unclosed OPENXML WITH (...) column schema.")

        col_specs = [
            item.strip()
            for item in split_sql_commas(sql[with_pos + 1 : with_close])
            if item.strip()
        ]
        if not col_specs:
            raise SQLFragmentTranslationError("OPENXML WITH (...) column schema cannot be empty.")

        rendered_cols: list[str] = []
        for col_spec in col_specs:
            col_ident, raw_type, raw_pattern = _split_openxml_column_spec(col_spec)
            pg_type, found = datatype_converter.convert_with_status(raw_type)
            if not found:
                raise SQLFragmentTranslationError(
                    f"No PostgreSQL data type mapping is configured for {raw_type!r} in OPENXML WITH."
                )
            clean_col = col_ident.strip("[]\" ")
            if raw_pattern is not None:
                col_xpath_lit = _normalize_openxml_xpath_literal(
                    raw_pattern, f"OPENXML column {clean_col!r}"
                )
            else:
                default_xpath = path_template.format(column=clean_col)
                col_xpath_lit = "'" + default_xpath.replace("'", "''") + "'"
            safe_col_ident = (
                col_ident
                if re.fullmatch(r"[A-Za-z_][\w$]*", col_ident)
                else '"' + clean_col.replace('"', '""') + '"'
            )
            rendered_cols.append(f"{safe_col_ident} {pg_type} PATH {col_xpath_lit}")

        trailing = sql[with_close + 1 :]
        alias_match = re.match(
            r"\s+(?:(?P<as_kw>AS)\s+)?(?P<alias>\[[^\]]+\]|\"[^\"]+\"|[A-Za-z_][\w$]*)",
            trailing,
            re.IGNORECASE,
        )
        has_explicit_alias = bool(
            alias_match
            and (
                alias_match.group("as_kw")
                or alias_match.group("alias").strip("[]\" ").upper()
                not in _OPENXML_CLAUSE_KEYWORD_STOP
            )
        )
        alias_clause = "" if has_explicit_alias else f" AS {default_alias}"
        xmltable_sql = (
            f"XMLTABLE({row_xpath_lit} PASSING CAST({xml_source} AS {xml_type}) "
            f"COLUMNS {', '.join(rendered_cols)}){alias_clause}"
        )
        replacements.append((match.start(), with_close + 1, xmltable_sql))

    for start, end, replacement in reversed(replacements):
        sql = sql[:start] + replacement + sql[end:]
    return sql


def _is_sql_code_position(sql: str, position: int) -> bool:
    """Check that a match starts outside SQL strings, identifiers, and comments."""
    index = 0
    while index < position:
        if sql.startswith("--", index):
            newline = sql.find("\n", index + 2)
            index = position if newline < 0 else newline + 1
            continue
        if sql.startswith("/*", index):
            index = _block_comment_end(sql, index)
            continue
        if sql[index] in {"'", '"', "["}:
            closing = "]" if sql[index] == "[" else sql[index]
            index = _quoted_end(sql, index, closing)
            continue
        if sql[index] == "$":
            delimiter_match = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|)\$", sql[index:])
            if delimiter_match:
                delimiter = delimiter_match.group(0)
                closing = sql.find(delimiter, index + len(delimiter))
                if closing >= 0:
                    index = closing + len(delimiter)
                    continue
        index += 1
    return index == position


def _rewrite_isjson_predicates(expression, sqlglot):
    """Use ISJSON's boolean form when it is compared with SQL Server's 0/1 result."""
    exp = sqlglot.exp

    def unwrap(node):
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    def is_zero_or_one(node):
        node = unwrap(node)
        if not isinstance(node, exp.Literal) or node.is_string:
            return None
        if node.this == "1":
            return 1
        if node.this == "0":
            return 0
        return None

    def rewrite(node):
        if not isinstance(node, (exp.EQ, exp.NEQ)):
            return node

        left, right = node.this, node.expression
        function_result = unwrap(left)
        comparison_value = is_zero_or_one(right)
        if "mssql_isjson_predicate" not in getattr(function_result, "meta", {}):
            function_result = unwrap(right)
            comparison_value = is_zero_or_one(left)
        if (
            "mssql_isjson_predicate" not in getattr(function_result, "meta", {})
            or comparison_value is None
        ):
            return node

        predicate = sqlglot.parse_one(
            function_result.meta["mssql_isjson_predicate"], read="postgres"
        )
        negate = (isinstance(node, exp.EQ) and comparison_value == 0) or (
            isinstance(node, exp.NEQ) and comparison_value == 1
        )
        return exp.Not(this=predicate) if negate else predicate

    return expression.transform(rewrite)


def transpile_tsql_expression_to_postgres(
    expression: str,
    variable_names: dict[str, str] | None = None,
    function_handlers: dict[str, str] | None = None,
    datatype_mappings: dict[str, str] | None = None,
    function_handler_options: dict[str, dict[str, Any]] | None = None,
    function_mappings: dict[str, str] | None = None,
    variable_types: dict[str, str] | None = None,
    syntax_handlers: dict[str, str] | None = None,
    syntax_handler_options: dict[str, dict[str, Any]] | None = None,
    json_document_variables: dict[str, str] | None = None,
    sequence_value_config: dict[str, Any] | None = None,
    tvp_sources: dict[str, str] | None = None,
    openxml_handles: dict[str, str] | None = None,
) -> str:
    """Translate one T-SQL expression using the statement handler pipeline."""
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate T-SQL expressions. Install project dependencies."
        ) from exc

    translated = transpile_tsql_statement_to_postgres(
        f"SELECT {expression} AS __codex_expression",
        statement_kind="select",
        variable_names=variable_names,
        function_handlers=function_handlers,
        datatype_mappings=datatype_mappings,
        function_handler_options=function_handler_options,
        function_mappings=function_mappings,
        variable_types=variable_types,
        syntax_handlers=syntax_handlers,
        syntax_handler_options=syntax_handler_options,
        json_document_variables=json_document_variables,
        sequence_value_config=sequence_value_config,
        tvp_sources=tvp_sources,
        openxml_handles=openxml_handles,
    )
    try:
        select = sqlglot.parse_one(translated, read="postgres")
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not read the translated expression: {exc}"
        ) from exc
    if not isinstance(select, exp.Select) or len(select.expressions) != 1:
        raise SQLFragmentTranslationError(
            "Expected one translated expression in the SQLGlot SELECT result."
        )
    projection = select.expressions[0]
    if isinstance(projection, exp.Alias):
        projection = projection.this
    while isinstance(projection, exp.Paren):
        projection = projection.this
    return projection.sql(dialect="postgres")


def _apply_maxrecursion_limit(expression, limit: int, exp):
    """Apply MAXRECURSION to recursive CTEs with an incrementing depth column."""
    recursive_ctes = [
        cte
        for with_clause in expression.find_all(exp.With)
        if with_clause.args.get("recursive")
        for cte in with_clause.expressions
        if isinstance(cte, exp.CTE)
    ]
    if not recursive_ctes:
        raise SQLFragmentTranslationError(
            "OPTION (MAXRECURSION n) requires a recursive CTE with a depth column."
        )

    for cte in recursive_ctes:
        union = cte.this if isinstance(cte.this, exp.Union) else cte.this.find(exp.Union)
        if union is None:
            continue
        anchor, recursive = union.this, union.expression
        if not isinstance(anchor, exp.Select) or not isinstance(recursive, exp.Select):
            continue
        cte_name = cte.alias_or_name
        anchor_columns = cte.args.get("alias").args.get("columns") if cte.args.get("alias") else None
        output_names = [
            column.name for column in anchor_columns
        ] if anchor_columns else [item.alias for item in anchor.expressions]
        recursive_names = {name.casefold() for name in output_names if name}
        recursive_aliases = {
            (table.alias or table.name).casefold()
            for table in recursive.find_all(exp.Table)
            if not table.args.get("db")
            and not table.args.get("catalog")
            and table.name.casefold() == cte_name.casefold()
        }

        # Find a projected recursive expression that increments a column
        # supplied by the same CTE (for example eh.HierarchyLevel + 1).
        for projected in recursive.expressions:
            incremented = next(
                (
                    column for column in projected.find_all(exp.Column)
                    if column.name.casefold() in recursive_names
                    and (column.table or "").casefold() in recursive_aliases
                ),
                None,
            )
            if incremented is None:
                continue
            predicate = exp.LT(
                this=incremented.copy(),
                expression=exp.Literal.number(limit),
            )
            where = recursive.args.get("where")
            recursive.set(
                "where",
                exp.Where(
                    this=exp.and_(where.this.copy(), predicate)
                    if where else predicate
                ),
            )
            return expression
    raise SQLFragmentTranslationError(
        "Could not apply MAXRECURSION: the recursive CTE needs an incrementing depth column."
    )


def _map_temp_table_names(sql: str) -> str:
    """Map SQL Server #table and ##table references to PostgreSQL temp names."""
    protected = re.compile(r"('(?:''|[^'])*'|--[^\r\n]*|/\*[\s\S]*?\*/)")
    pieces = protected.split(sql)
    for index in range(0, len(pieces), 2):
        code = pieces[index]
        code = re.sub(
            r"\[#{1,2}([^\]]+)\]",
            lambda match: match.group(1),
            code,
        )
        code = re.sub(r"#{1,2}([A-Za-z_][\w$]*)", r"\1", code)
        # SQL Server commonly qualifies global temp tables through tempdb.
        code = re.sub(r"\btempdb\s*\.\s*\.\s*(?=[A-Za-z_])", "", code, flags=re.IGNORECASE)
        pieces[index] = code
    return "".join(pieces)


def _rewrite_tsql_string_addition(expression, sqlglot, variable_types: dict[str, str]):
    """Use SQLGlot type annotations to distinguish concatenation from addition."""
    from sqlglot.optimizer.annotate_types import annotate_types

    exp = sqlglot.exp
    normalized_types = {
        name.casefold(): data_type for name, data_type in variable_types.items()
    }

    # SQLGlot cannot infer procedure-local variable types on its own. Seed those
    # types from the declarations; annotate_types then propagates them through
    # casts, COALESCE/ISNULL, CASE, and functions whose return types it knows.
    for node in expression.walk():
        if not isinstance(node, (exp.Column, exp.Var)):
            continue
        data_type = normalized_types.get(node.name.casefold())
        if not data_type:
            continue
        try:
            node.type = exp.DataType.build(data_type, dialect="tsql")
        except Exception:
            # An unrecognized/user-defined type remains unknown and is not used
            # to decide whether a plus operator is string concatenation.
            continue

    try:
        annotate_types(expression, dialect="tsql", overwrite_types=False)
    except Exception:
        # Type annotation is a best-effort semantic aid. If it cannot annotate
        # this statement, leave its plus operators unchanged and let normal
        # translation/fallback handling proceed.
        return expression

    def is_type(node, type_names) -> bool:
        if node is None:
            return False
        inferred_type = getattr(node, "type", None)
        if inferred_type is not None and inferred_type.is_type(*type_names):
            return True
        if isinstance(node, exp.Cast):
            target_type = node.args.get("to")
            return bool(
                target_type is not None
                and target_type.is_type(*type_names)
            )
        return False

    def is_text(node) -> bool:
        if node is None:
            return False
        if isinstance(node, exp.Literal) and node.is_string:
            return True
        if isinstance(node, exp.DPipe) or is_type(node, exp.DataType.TEXT_TYPES):
            return True
        # Type inference does not propagate through every recursive CTE
        # reference. Still recognize an addition already proven to be text.
        return isinstance(node, exp.Add) and is_text(node.this) and is_text(
            node.expression
        )

    def is_numeric(node) -> bool:
        if node is None:
            return False
        if isinstance(node, exp.Literal) and not node.is_string:
            return True
        return is_type(node, exp.DataType.NUMERIC_TYPES)

    def visit(node):
        if not isinstance(node, exp.Expression):
            return node

        rewritten = node.copy()
        for key, value in list(rewritten.args.items()):
            if isinstance(value, exp.Expression):
                rewritten.set(key, visit(value))
            elif isinstance(value, list):
                rewritten.set(
                    key,
                    [
                        visit(item) if isinstance(item, exp.Expression) else item
                        for item in value
                    ],
                )

        if (
            isinstance(rewritten, exp.Add)
            and (is_text(rewritten.this) or is_text(rewritten.expression))
            and not (
                is_numeric(rewritten.this)
                or is_numeric(rewritten.expression)
            )
        ):
            return exp.DPipe(this=rewritten.this, expression=rewritten.expression)
        return rewritten

    return visit(expression)


def _normalize_tsql_top_with_ties(expression, exp):
    """Render TOP ... WITH TIES through SQLGlot's FETCH AST node."""
    for limit in list(expression.find_all(exp.Limit)):
        limit_options = limit.args.get("limit_options")
        if not limit_options or not limit_options.args.get("with_ties"):
            continue

        query = limit.parent
        if query is None or not isinstance(query, exp.Query):
            raise SQLFragmentTranslationError(
                "TOP WITH TIES could not be attached to its query expression."
            )
        if not query.args.get("order"):
            raise SQLFragmentTranslationError(
                "TOP WITH TIES requires ORDER BY to preserve tied rows."
            )
        if limit_options.args.get("percent"):
            raise SQLFragmentTranslationError(
                "TOP PERCENT WITH TIES has no direct PostgreSQL FETCH equivalent."
            )

        count = limit.args.get("expression")
        if count is None:
            raise SQLFragmentTranslationError(
                "TOP WITH TIES requires a row count."
            )
        query.set(
            "limit",
            exp.Fetch(
                direction=exp.Var(this="FIRST"),
                count=count.copy(),
                limit_options=exp.LimitOptions(rows=True, with_ties=True),
            ),
        )
    return expression


def _apply_current_timestamp_mapping(expression, mappings, sqlglot, exp):
    """Apply the seeded mapping to SQLGlot's special CURRENT_TIMESTAMP node."""
    target = mappings.get("CURRENT_TIMESTAMP")
    if not target:
        return expression
    try:
        parsed = sqlglot.parse_one(f"SELECT {target}", read="postgres")
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"Configured CURRENT_TIMESTAMP mapping {target!r} is not valid PostgreSQL: {exc}"
        ) from exc
    if not isinstance(parsed, exp.Select) or len(parsed.expressions) != 1:
        raise SQLFragmentTranslationError(
            "Configured CURRENT_TIMESTAMP mapping must be one PostgreSQL expression."
        )
    replacement = parsed.expressions[0]
    if isinstance(replacement, exp.Alias):
        replacement = replacement.this
    return expression.transform(
        lambda node: replacement.copy()
        if isinstance(node, exp.CurrentTimestamp)
        else node
    )


def _mark_recursive_ctes(expression, exp):
    """Set WITH RECURSIVE only when a CTE body references its own name."""
    for with_clause in expression.find_all(exp.With):
        recursive = False
        for cte in with_clause.expressions:
            alias = cte.args.get("alias")
            cte_name = getattr(getattr(alias, "this", None), "this", None)
            if not isinstance(cte_name, str) or not cte_name:
                continue
            normalized_name = cte_name.casefold()
            for table in cte.this.find_all(exp.Table):
                # A qualified table is a relation name, not a reference to
                # this WITH clause's local CTE.
                if table.args.get("db") or table.args.get("catalog"):
                    continue
                if table.name.casefold() == normalized_name:
                    recursive = True
                    break
            if recursive:
                break
        if recursive:
            with_clause.set("recursive", True)
    return expression


def _normalize_tsql_merge_output(expression, exp):
    """Map SQL Server OUTPUT aliases to PostgreSQL MERGE RETURNING names."""
    for merge in expression.find_all(exp.Merge):
        returning = merge.args.get("returning")
        if returning is None:
            continue
        target = merge.args.get("this")
        target_alias = getattr(target, "args", {}).get("alias") if target else None
        target_identifier = getattr(target_alias, "this", None)
        target_name = getattr(target_identifier, "this", None)
        if not isinstance(target_name, str) or not target_name:
            target_name = getattr(target, "name", None)
        if not isinstance(target_name, str) or not target_name:
            raise SQLFragmentTranslationError(
                "Could not identify the MERGE target for SQL Server OUTPUT columns."
            )

        for column in returning.find_all(exp.Column):
            qualifier = column.args.get("table")
            qualifier_name = getattr(qualifier, "this", "")
            if str(qualifier_name).casefold() == "inserted":
                column.set("table", exp.Identifier(this=target_name))
            elif str(qualifier_name).casefold() == "deleted":
                raise SQLFragmentTranslationError(
                    "MERGE OUTPUT deleted columns need explicit PostgreSQL OLD-row handling."
                )
    return expression


def _quote_postgres_keyword_aliases(expression, sqlglot):
    """Quote keyword table aliases and their qualifiers for PostgreSQL output.

    SQLGlot's Postgres tokenizer keyword map is the dynamic source of words
    recognized by that dialect. Quoting is limited to table aliases and their
    column qualifiers, so an unrelated source column with the same name is
    left alone.
    """
    from sqlglot.dialects.postgres import Postgres

    keywords = {word.upper() for word in Postgres.Tokenizer.KEYWORDS}
    exp = sqlglot.exp
    aliases: set[str] = set()

    for relation in expression.walk():
        if not isinstance(relation, (exp.Table, exp.Subquery)):
            continue
        table_alias = relation.args.get("alias")
        identifier = getattr(table_alias, "this", None)
        name = getattr(identifier, "this", None)
        if isinstance(name, str) and name.upper() in keywords:
            aliases.add(name.casefold())
            identifier.set("quoted", True)

    # Quote references such as DO.TotalOrders alongside the declaration.
    for column in expression.find_all(exp.Column):
        qualifier = column.args.get("table")
        name = getattr(qualifier, "this", None)
        if isinstance(name, str) and name.casefold() in aliases:
            qualifier.set("quoted", True)

    return expression


def _rewrite_tvp_table_sources(expression, sqlglot_module, tvp_sources: dict[str, Any]):
    """Replace table-valued parameter relations with UNNEST(...) AS alias(col1, col2, ...)."""
    exp = sqlglot_module.exp
    normalized_sources = {
        key.casefold(): value for key, value in tvp_sources.items() if value
    }

    def rewrite(node):
        if (
            isinstance(node, exp.Table)
            and not node.args.get("db")
            and not node.args.get("catalog")
        ):
            spec = normalized_sources.get(node.name.casefold())
            if spec:
                if isinstance(spec, dict):
                    target_expr = str(spec.get("expression") or "")
                    default_alias = str(spec.get("default_alias") or f"_tvp_{node.name}")
                    columns = spec.get("columns") or []
                else:
                    target_expr = str(spec)
                    default_alias = f"_tvp_{node.name}"
                    columns = []
                parsed = sqlglot_module.parse_one(target_expr, read="postgres")
                alias = node.args.get("alias")
                alias_id = (
                    alias.this
                    if isinstance(alias, exp.TableAlias) and alias.this is not None
                    else exp.to_identifier(default_alias)
                )
                col_identifiers = (
                    alias.args.get("columns")
                    if isinstance(alias, exp.TableAlias) and alias.args.get("columns")
                    else [
                        exp.to_identifier(
                            str(col["name"]),
                            quoted=bool(col.get("quoted")),
                        )
                        for col in columns
                        if isinstance(col, dict) and col.get("name")
                    ]
                )
                if col_identifiers or alias is not None:
                    return exp.Table(
                        this=parsed,
                        alias=exp.TableAlias(
                            this=alias_id,
                            columns=col_identifiers or None,
                        ),
                    )
                return parsed
        return node

    return expression.transform(rewrite)


def _rewrite_boolean_name_contexts(
    expression,
    exp,
    *,
    variable_types: dict[str, str] | None = None,
    datatype_mappings: dict[str, str] | None = None,
):
    """Rewrite 0/1 values for boolean columns and variables in expression contexts."""
    boolean_name = re.compile(
        r"^(?:(?:Is|Has|Can|Should)[A-Z]|(?:is|has|can|should)_)"
    )
    normalized_variable_types = {
        str(name).strip().removeprefix("@").casefold(): str(data_type).strip()
        for name, data_type in (variable_types or {}).items()
    }

    def type_name(data_type: str) -> str:
        return re.split(r"[\s(]", data_type.strip(), maxsplit=1)[0].upper()

    boolean_source_types = {
        type_name(str(source))
        for source, target in (datatype_mappings or {}).items()
        if type_name(str(target)) in {"BOOLEAN", "BOOL"}
    }

    def is_boolean_column(node):
        while isinstance(node, exp.Paren):
            node = node.this
        if not isinstance(node, (exp.Column, exp.Var)):
            return False
        name = node.name
        if boolean_name.match(name):
            return True
        declared_type = normalized_variable_types.get(name.casefold())
        return bool(
            declared_type
            and type_name(declared_type) in boolean_source_types
        )

    def boolean_literal(node):
        if isinstance(node, exp.Literal) and not node.is_string:
            if node.this in {"0", "1"}:
                return exp.Boolean(this=node.this == "1")
        return None

    def boolean_value(node):
        if node is None:
            return None
        replacement = boolean_literal(node)
        if replacement is not None:
            return replacement
        rewritten = node.copy()
        if isinstance(rewritten, exp.Alias):
            rewritten.set("this", boolean_value(rewritten.this))
        elif isinstance(rewritten, exp.Case):
            for branch in rewritten.args.get("ifs") or []:
                branch.set("true", boolean_value(branch.args.get("true")))
            if rewritten.args.get("default") is not None:
                rewritten.set("default", boolean_value(rewritten.args["default"]))
        elif isinstance(rewritten, exp.Coalesce):
            args = [rewritten.this, *(rewritten.expressions or [])]
            if any(is_boolean_column(arg) for arg in args):
                rewritten.set("this", boolean_value(args[0]))
                rewritten.set("expressions", [boolean_value(arg) for arg in args[1:]])
        elif isinstance(rewritten, exp.Nullif) and is_boolean_column(rewritten.this):
            rewritten.set("expression", boolean_value(rewritten.expression))
        return rewritten

    for node in list(expression.walk()):
        if isinstance(node, (exp.EQ, exp.NEQ)):
            boolean_side = (
                node.this
                if is_boolean_column(node.this)
                else node.expression
                if is_boolean_column(node.expression)
                else None
            )
            if boolean_side is not None:
                other = "expression" if boolean_side is node.this else "this"
                node.set(other, boolean_value(node.args[other]))
        elif (
            isinstance(node, exp.In)
            and is_boolean_column(node.this)
            and not node.args.get("query")
        ):
            node.set(
                "expressions",
                [boolean_value(value) for value in node.expressions or []],
            )
        elif isinstance(node, exp.Coalesce):
            args = [node.this, *(node.expressions or [])]
            if any(is_boolean_column(arg) for arg in args):
                node.set("this", boolean_value(args[0]))
                node.set("expressions", [boolean_value(arg) for arg in args[1:]])
        elif isinstance(node, exp.Nullif) and is_boolean_column(node.this):
            node.set("expression", boolean_value(node.expression))
        elif isinstance(node, exp.Case) and is_boolean_column(node.this):
            for branch in node.args.get("ifs") or []:
                branch.set("this", boolean_value(branch.this))

    def coerce_targets(columns, values):
        paired = [
            boolean_value(value)
            if boolean_name.match(getattr(column, "name", ""))
            else value
            for column, value in zip(columns, values)
        ]
        return paired + values[len(paired):]

    for insert in expression.find_all(exp.Insert):
        target = insert.this
        columns = (
            list(target.expressions or [])
            if isinstance(target, exp.Schema)
            else list(insert.args.get("columns") or [])
        )
        if not columns:
            continue
        source = insert.args.get("expression")
        if isinstance(source, exp.Values):
            rows = []
            for row in source.expressions:
                values = row.expressions if isinstance(row, exp.Tuple) else [row]
                converted = coerce_targets(columns, values)
                if isinstance(row, exp.Tuple):
                    row.set("expressions", converted)
                else:
                    row = converted[0]
                rows.append(row)
            source.set("expressions", rows)
        elif isinstance(source, exp.Select):
            source.set("expressions", coerce_targets(columns, list(source.expressions)))

    return expression


def _apply_direct_function_mappings(expression, aliases, mappings, sqlglot):
    """Apply configured expression targets to zero-argument function calls."""
    exp = sqlglot.exp

    def replace(node):
        if not isinstance(node, exp.Anonymous):
            return node
        source_name = aliases.get(str(node.this).upper())
        target = mappings.get(source_name)
        if target is None or node.expressions:
            return node
        try:
            replacement = sqlglot.parse_one(target, read="postgres")
        except Exception as exc:
            raise SQLFragmentTranslationError(
                f"Invalid PostgreSQL expression mapping for {source_name}(): {exc}"
            ) from exc
        if replacement is None:
            raise SQLFragmentTranslationError(
                f"Empty PostgreSQL expression mapping for {source_name}()."
            )
        return replacement

    return expression.transform(replace)


def _restore_string_split_value_column(expression, exp):
    """Preserve STRING_SPLIT's `value` column after mapping it to STRING_TO_TABLE."""
    relations = [*expression.find_all(exp.Lateral), *expression.find_all(exp.Table)]
    for relation in relations:
        source = relation.this
        alias = relation.args.get("alias")
        if (
            not isinstance(source, exp.Anonymous)
            or str(source.this).casefold() != "string_to_table"
            or not isinstance(alias, exp.TableAlias)
            or alias.args.get("columns")
        ):
            continue
        alias.set("columns", [exp.to_identifier("value")])
    return expression


def extract_tsql_data_types(sql: str) -> set[str]:
    """Find source type nodes in a T-SQL statement for metadata lookup."""
    try:
        import sqlglot
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to inspect T-SQL data types. Install project dependencies."
        ) from exc

    expressions = sqlglot.parse(sql, read="tsql", error_level=ErrorLevel.IGNORE)
    found = {
        spelling
        for expression in expressions
        if expression is not None
        for data_type in expression.find_all(sqlglot.exp.DataType)
        for spelling in {
            data_type.sql(),
            data_type.sql(dialect="tsql"),
        }
    }
    # SQL Server XML .value(xpath, sql_type) passes its target SQL type as a
    # string literal; parse those literals so DB DATA_TYPE mappings load too.
    for expression in expressions:
        if expression is None:
            continue
        for anon in expression.find_all(sqlglot.exp.Anonymous):
            if (
                isinstance(anon.parent, sqlglot.exp.Dot)
                and str(anon.this).casefold() == "value"
                and len(anon.expressions) == 2
                and isinstance(anon.expressions[1], sqlglot.exp.Literal)
                and anon.expressions[1].is_string
            ):
                raw_type = str(anon.expressions[1].this).strip()
                if not raw_type:
                    continue
                found.add(raw_type)
                parsed_cast = sqlglot.parse_one(
                    f"CAST(NULL AS {raw_type})",
                    read="tsql",
                    error_level=ErrorLevel.IGNORE,
                )
                if isinstance(parsed_cast, sqlglot.exp.Cast) and isinstance(
                    parsed_cast.args.get("to"), sqlglot.exp.DataType
                ):
                    dt = parsed_cast.args["to"]
                    found.add(dt.sql())
                    found.add(dt.sql(dialect="tsql"))
    return found


def _apply_data_type_mapping(node, datatype_converter, sqlglot):
    if not isinstance(node, sqlglot.exp.DataType):
        return node
    source_type = node.sql(dialect="tsql")
    target_type, found = datatype_converter.convert_with_status(source_type)
    if not found:
        return node
    return sqlglot.exp.DataType.build(target_type, dialect="postgres")


def _rewrite_error_number_comparisons(expression, aliases, options, matched, exp):
    """Rewrite ERROR_NUMBER() = n to a metadata-backed SQLSTATE predicate."""
    mappings = options.get("error_code_mappings")
    if not isinstance(mappings, list):
        return expression

    def replace(node):
        if not isinstance(node, (exp.EQ, exp.NEQ, exp.In)):
            return node
        left = node.this

        def is_error_number(value):
            return (
                isinstance(value, exp.Anonymous)
                and aliases.get(str(value.this).upper()) == "ERROR_NUMBER"
                and not value.expressions
            )

        if isinstance(node, exp.In):
            if not is_error_number(left):
                return node
            raw_literals = node.expressions
            negate = bool(node.args.get("not"))
        else:
            right = node.expression
            call, literal = (left, right) if is_error_number(left) else (right, left)
            if call is None or not is_error_number(call):
                return node
            raw_literals = [literal]
            negate = isinstance(node, exp.NEQ)
        if any(not isinstance(item, exp.Literal) or item.is_string for item in raw_literals):
            return node
        try:
            source_codes = {int(str(item.this)) for item in raw_literals}
        except (TypeError, ValueError):
            return node
        states = sorted({
            str(item.get("sqlstate", "")).upper()
            for item in mappings
            if isinstance(item, dict)
            and source_codes.intersection(item.get("mssql_codes", []))
            and re.fullmatch(r"[0-9A-Z]{5}", str(item.get("sqlstate", "")).upper())
        })
        matched.add("ERROR_NUMBER")
        state_column = exp.Column(this=exp.to_identifier("SQLSTATE"))
        predicate = (
            exp.In(
                this=state_column,
                expressions=[exp.Literal.string(state) for state in states],
            )
            if states
            else exp.Boolean(this=False)
        )
        return exp.Not(this=predicate) if negate else predicate

    return expression.transform(replace)


def _apply_function_handler(
    node,
    handlers: dict[str, str],
    aliases: dict[str, str],
    sqlglot,
    matched_handlers: set[str],
    handler_options: dict[str, dict[str, Any]] | None = None,
    datatype_mappings: dict[str, str] | None = None,
):
    try:
        return apply_mssql_function_handler(
            node,
            handlers,
            aliases,
            sqlglot,
            matched_handlers,
            handler_options,
            datatype_mappings,
        )
    except FunctionHandlerError as exc:
        raise SQLFragmentTranslationError(str(exc)) from exc


def _use_cached_json_documents(expression, sqlglot, aliases, cache_variables):
    """Replace JSON_VALUE's repeated text argument with its procedure JSONB local."""
    if not cache_variables:
        return expression
    exp = sqlglot.exp

    def replace(node):
        if not isinstance(node, exp.Anonymous):
            return node
        if aliases.get(str(node.this).upper()) != "JSON_VALUE" or len(node.expressions) != 2:
            return node
        source = node.expressions[0]
        if isinstance(source, exp.Column):
            name = source.name
        elif isinstance(source, exp.Identifier):
            name = source.this
        else:
            return node
        cache_name = cache_variables.get(name.casefold())
        if not cache_name:
            return node
        cached_document = exp.Column(this=exp.to_identifier(cache_name))
        cached_document.meta["mssql_jsonb_cached"] = True
        node.set("expressions", [cached_document, node.expressions[1]])
        return node

    return expression.transform(replace)


def find_mapped_function_calls(
    sql: str,
    function_names: Iterable[str],
) -> set[str]:
    """Find mapped call names present in SQL text."""
    _, aliases, _ = _map_sql_tokens(
        sql, None, {name: "" for name in function_names}
    )
    return set(aliases.values())


def rewrite_tsql_operators(
    sql: str,
    operator_mappings: dict[str, str] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Rewrite configured operator tokens outside strings, identifiers, and comments."""
    rewritten_sql, _, applied = _map_sql_tokens(
        sql,
        None,
        {},
        operator_mappings,
    )
    return rewritten_sql, applied


def _map_sql_tokens(
    sql: str,
    variable_names: dict[str, str] | None,
    function_handlers: dict[str, str],
    operator_mappings: dict[str, str] | None = None,
    zero_arg_functions: set[str] | None = None,
    map_merge_action: bool = False,
) -> tuple[str, dict[str, str], list[dict[str, str]]]:
    """Map declared variables, operators, and function calls outside literals."""
    names = {
        name.strip().upper().removesuffix("()")
        for name in function_handlers
        if name.strip()
    }
    zero_arg_names = {
        name.strip().upper().removesuffix("()")
        for name in (zero_arg_functions or set())
    }
    variables = (
        {
            (source[1:] if source.startswith("@") else source).casefold(): target
            for source, target in variable_names.items()
        }
        if variable_names is not None
        else None
    )

    output: list[str] = []
    aliases: dict[str, str] = {}
    applied_operators: list[dict[str, str]] = []
    operator_patterns = _operator_patterns(operator_mappings or {})
    marker_prefix = "__sp_migration_mssql_fn_"
    while marker_prefix.casefold() in sql.casefold():
        marker_prefix = f"_{marker_prefix}"
    index = 0
    while index < len(sql):
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            end = len(sql) if end < 0 else end
            output.append(sql[index:end])
            index = end
            continue
        if sql.startswith("/*", index):
            end = _block_comment_end(sql, index)
            output.append(sql[index:end])
            index = end
            continue

        char = sql[index]
        if map_merge_action and char == "$":
            action_match = re.match(r"\$action\b", sql[index:], re.IGNORECASE)
            if action_match:
                output.append("merge_action()")
                index += action_match.end()
                continue

        if char in {'[', '"'}:
            end = _quoted_end(sql, index, "]" if char == "[" else char)
            source_name = sql[index + 1:end - 1]
            if char == "[":
                source_name = source_name.replace("]]", "]")
            source_name = source_name.upper()
            next_index = _next_call_paren(sql, end)
            if (
                source_name in names
                and next_index < len(sql)
                and sql[next_index] == "("
                and (
                    source_name not in zero_arg_names
                    or _is_zero_arg_call(sql, next_index)
                )
            ):
                marker = f"{marker_prefix}{len(aliases)}"
                aliases[marker.upper()] = source_name
                output.append(marker)
            else:
                output.append(sql[index:end])
            index = end
            continue
        if char == "'":
            end = _quoted_end(sql, index, char)
            output.append(sql[index:end])
            index = end
            continue

        operator_match = None
        operator_target = None
        operator_source = None
        for source, target, pattern in operator_patterns:
            match = pattern.match(sql, index)
            if match:
                operator_match = match
                operator_target = target
                operator_source = source
                break
        if operator_match is not None:
            output.append(operator_target)
            applied = {"source": operator_source, "target": operator_target}
            if operator_source != operator_target and applied not in applied_operators:
                applied_operators.append(applied)
            index = operator_match.end()
            continue

        if char == "@":
            if sql.startswith("@@", index) and variables is not None:
                raise SQLFragmentTranslationError(
                    "SQL Server system variables need explicit PostgreSQL handling."
                )
            match = _IDENTIFIER_NAME.match(sql, index + 1)
            if match:
                if variables is None:
                    output.append(sql[index:match.end()])
                else:
                    source_name = match.group(0)
                    target_name = variables.get(source_name.casefold())
                    if target_name is None:
                        raise SQLFragmentTranslationError(
                            f"SQL Server variable @{source_name} is not declared "
                            "as a procedure parameter or local variable in the IR."
                        )
                    output.append(target_name)
                index = match.end()
                continue

        match = _IDENTIFIER_NAME.match(sql, index)
        if match:
            source_name = match.group(0).upper()
            next_index = _next_call_paren(sql, match.end())
            if (
                source_name in names
                and next_index < len(sql)
                and sql[next_index] == "("
                and (
                    source_name not in zero_arg_names
                    or _is_zero_arg_call(sql, next_index)
                )
            ):
                marker = f"{marker_prefix}{len(aliases)}"
                aliases[marker.upper()] = source_name
                output.append(marker)
            else:
                output.append(match.group(0))
            index = match.end()
            continue

        output.append(char)
        index += 1

    return "".join(output), aliases, applied_operators


def _is_zero_arg_call(sql: str, open_paren: int) -> bool:
    """Return whether a function's opening parenthesis is followed by `)` only."""
    index = open_paren + 1
    while index < len(sql) and sql[index].isspace():
        index += 1
    return index < len(sql) and sql[index] == ")"


def _operator_patterns(
    operator_mappings: dict[str, str],
) -> list[tuple[str, str, re.Pattern[str]]]:
    operator_characters = r"!<>=~^&|+*/%\-"
    patterns = []
    for source, target in sorted(
        operator_mappings.items(), key=lambda item: len(item[0]), reverse=True
    ):
        normalized_source = source.strip()
        if not normalized_source:
            continue
        parts = re.split(r"\s+", normalized_source)
        expression = r"\s+".join(re.escape(part) for part in parts)
        if normalized_source[0].isalnum() or normalized_source[0] == "_":
            expression = rf"(?<![A-Za-z0-9_$]){expression}"
        else:
            expression = rf"(?<![{operator_characters}]){expression}"
        if normalized_source[-1].isalnum() or normalized_source[-1] == "_":
            expression += r"(?![A-Za-z0-9_$])"
        else:
            expression += rf"(?![{operator_characters}])"
        patterns.append(
            (normalized_source, target, re.compile(expression, re.IGNORECASE))
        )
    return patterns


def _next_call_paren(sql: str, index: int) -> int:
    while index < len(sql):
        if sql[index].isspace():
            index += 1
        elif sql.startswith("--", index):
            newline = sql.find("\n", index + 2)
            if newline < 0:
                return len(sql)
            index = newline + 1
        elif sql.startswith("/*", index):
            index = _block_comment_end(sql, index)
        else:
            break
    return index


def _ensure_generic_statement_is_dml(sql: str) -> None:
    """Keep unmapped IR nodes from emitting SQLGlot's pass-through commands."""
    try:
        import sqlglot
        from sqlglot import exp

        expressions = [item for item in sqlglot.parse(sql, read="tsql") if item is not None]
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not parse the T-SQL statement: {exc}"
        ) from exc

    if len(expressions) != 1 or not isinstance(expressions[0], (exp.DDL, exp.DML)):
        raise SQLFragmentTranslationError(
            "SQLGlot did not identify this as a translatable DDL or DML statement."
        )
    if expressions[0].args.get("returning"):
        raise SQLFragmentTranslationError(
            "A statement with RETURNING needs explicit procedure-level handling."
        )


def _ensure_no_unhandled_returning(postgres_sql: str) -> None:
    """PL/pgSQL needs an INTO target for DML that returns rows."""
    try:
        import sqlglot

        expression = sqlglot.parse_one(postgres_sql, read="postgres")
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not check the translated DML statement: {exc}"
        ) from exc
    if expression and expression.args.get("returning"):
        raise SQLFragmentTranslationError(
            "A statement with RETURNING needs explicit procedure-level handling."
        )


def _quoted_end(sql: str, start: int, closing: str) -> int:
    """Return the position after a quoted string or identifier."""
    index = start + 1
    while index < len(sql):
        if sql[index] == closing:
            if index + 1 < len(sql) and sql[index + 1] == closing:
                index += 2
                continue
            return index + 1
        index += 1
    return len(sql)


def _block_comment_end(sql: str, start: int) -> int:
    """Consume a possibly nested T-SQL block comment."""
    depth = 1
    index = start + 2
    while index < len(sql) and depth:
        if sql.startswith("/*", index):
            depth += 1
            index += 2
        elif sql.startswith("*/", index):
            depth -= 1
            index += 2
        else:
            index += 1
    return index


def _next_value_for_sequence_name(node, exp) -> str:
    target = node.this
    if isinstance(target, exp.Column):
        parts = [
            part
            for part in (target.catalog, target.db, target.table, target.name)
            if part
        ]
        if parts:
            return ".".join(parts)
    return re.sub(r'[\[\]"]', "", target.sql(dialect="tsql"))


def _rewrite_tsql_next_value_for(
    expression,
    sqlglot,
    sequence_value_config: dict[str, Any] | None,
):
    """Rewrite T-SQL NEXT VALUE FOR (with optional OVER (ORDER BY ...)) to PostgreSQL nextval()."""
    exp = sqlglot.exp
    if expression is None:
        return expression

    def collect_scope_nodes(node, target_type, *, stop_at_nvf: bool = False):
        if node is None or not isinstance(node, exp.Expression):
            return []
        if stop_at_nvf and isinstance(node, exp.NextValueFor):
            return []
        found = []
        if isinstance(node, target_type):
            found.append(node)
        for key, value in node.args.items():
            if isinstance(value, exp.Expression):
                if isinstance(value, exp.Select):
                    continue
                found.extend(collect_scope_nodes(value, target_type, stop_at_nvf=stop_at_nvf))
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, exp.Expression):
                        if isinstance(item, exp.Select):
                            continue
                        found.extend(
                            collect_scope_nodes(item, target_type, stop_at_nvf=stop_at_nvf)
                        )
        return found

    def collect_scope_columns(node):
        return collect_scope_nodes(node, exp.Column, stop_at_nvf=True)

    def rewrite_scope_columns(node, col_map: dict[tuple[str, str], str], sub_alias: str):
        if node is None or not isinstance(node, exp.Expression):
            return node
        if isinstance(node, (exp.Select, exp.NextValueFor)):
            return node.copy()
        if isinstance(node, exp.Column):
            key = (str(node.table or "").casefold(), str(node.name or "").casefold())
            mapped_col = col_map.get(key) or col_map.get(("", str(node.name or "").casefold()))
            if mapped_col:
                return exp.Column(
                    this=exp.to_identifier(mapped_col),
                    table=exp.to_identifier(sub_alias),
                )
            return node.copy()
        cloned = node.copy()
        for arg_key, arg_val in list(cloned.args.items()):
            if isinstance(arg_val, exp.Expression):
                cloned.set(arg_key, rewrite_scope_columns(arg_val, col_map, sub_alias))
            elif isinstance(arg_val, list):
                cloned.set(
                    arg_key,
                    [
                        rewrite_scope_columns(item, col_map, sub_alias)
                        if isinstance(item, exp.Expression)
                        else item
                        for item in arg_val
                    ],
                )
        return cloned

    def rewrite_select(select_node: exp.Select) -> exp.Select:
        local_nvfs = []
        for expr_item in select_node.expressions:
            local_nvfs.extend(collect_scope_nodes(expr_item, exp.NextValueFor))
        ordered_nvfs = [nvf for nvf in local_nvfs if nvf.args.get("order") is not None]
        if ordered_nvfs and select_node.args.get("from_") is not None:
            order_sigs = {
                nvf.args["order"].sql(dialect="tsql").casefold()
                for nvf in ordered_nvfs
            }
            if len(order_sigs) > 1:
                raise SQLFragmentTranslationError(
                    "Multiple NEXT VALUE FOR ... OVER (ORDER BY ...) clauses with different "
                    "orderings in a single SELECT cannot be translated cleanly to PostgreSQL."
                )
            nvf_order = ordered_nvfs[0].args["order"]
            used_names = {
                str(ident.name).casefold()
                for ident in select_node.find_all(exp.Identifier)
                if ident.name
            }
            sub_alias = "_seq_ordered"
            suffix = 2
            while sub_alias.casefold() in used_names:
                sub_alias = f"_seq_ordered_{suffix}"
                suffix += 1

            joins = list(select_node.args.get("joins") or [])
            where_clause = select_node.args.get("where")
            group_clause = select_node.args.get("group")
            having_clause = select_node.args.get("having")
            distinct_clause = select_node.args.get("distinct")
            outer_order = select_node.args.get("order")
            outer_limit = select_node.args.get("limit")
            simple_single_source = (
                not joins
                and group_clause is None
                and having_clause is None
                and distinct_clause is None
                and outer_order is None
            )

            has_star = any(isinstance(item, exp.Star) for item in select_node.expressions)
            sub_expressions = []
            col_map: dict[tuple[str, str], str] = {}
            used_sub_cols: set[str] = set()

            if has_star:
                sub_expressions = [exp.Star()]
            else:
                needed_cols = []
                for expr_item in select_node.expressions:
                    needed_cols.extend(collect_scope_columns(expr_item))
                needed_cols.extend(collect_scope_columns(nvf_order))
                if simple_single_source and where_clause is not None:
                    needed_cols.extend(collect_scope_columns(where_clause))
                if outer_order is not None:
                    needed_cols.extend(collect_scope_columns(outer_order))

                for col in needed_cols:
                    tbl = str(col.table or "")
                    name = str(col.name or "")
                    if not name:
                        continue
                    key = (tbl.casefold(), name.casefold())
                    if key in col_map:
                        continue
                    if name.casefold() not in used_sub_cols:
                        used_sub_cols.add(name.casefold())
                        col_map[key] = name
                        sub_expressions.append(col.copy())
                    else:
                        candidate = (
                            f"{tbl}_{name}" if tbl else f"col_{len(used_sub_cols) + 1}"
                        )
                        idx = 2
                        while candidate.casefold() in used_sub_cols:
                            candidate = f"{candidate}_{idx}"
                            idx += 1
                        used_sub_cols.add(candidate.casefold())
                        col_map[key] = candidate
                        sub_expressions.append(
                            exp.Alias(
                                this=col.copy(),
                                alias=exp.to_identifier(candidate),
                            )
                        )

            sub_select = exp.Select(
                expressions=sub_expressions or [exp.Star()],
                from_=select_node.args["from_"].copy(),
                order=nvf_order.copy(),
            )
            if not simple_single_source:
                if joins:
                    sub_select.set("joins", [j.copy() for j in joins])
                    select_node.set("joins", None)
                if where_clause is not None:
                    sub_select.set("where", where_clause.copy())
                    select_node.set("where", None)
                if group_clause is not None:
                    sub_select.set("group", group_clause.copy())
                    select_node.set("group", None)
                if having_clause is not None:
                    sub_select.set("having", having_clause.copy())
                    select_node.set("having", None)
                if distinct_clause is not None:
                    sub_select.set("distinct", distinct_clause.copy())
                    select_node.set("distinct", None)
            elif where_clause is not None and col_map:
                select_node.set(
                    "where",
                    rewrite_scope_columns(where_clause, col_map, sub_alias),
                )
            if outer_limit is not None:
                sub_select.set("limit", outer_limit.copy())
                select_node.set("limit", None)
            if outer_order is not None and col_map:
                select_node.set(
                    "order",
                    rewrite_scope_columns(outer_order, col_map, sub_alias),
                )

            if col_map:
                select_node.set(
                    "expressions",
                    [
                        rewrite_scope_columns(item, col_map, sub_alias)
                        for item in select_node.expressions
                    ],
                )
            select_node.set(
                "from_",
                exp.From(
                    this=exp.Subquery(
                        this=sub_select,
                        alias=exp.TableAlias(this=exp.to_identifier(sub_alias)),
                    )
                ),
            )
        return select_node

    def visit_select(node):
        if isinstance(node, exp.Select):
            return rewrite_select(node)
        return node

    expression = expression.transform(visit_select)

    def replace_nvf(node):
        if not isinstance(node, exp.NextValueFor):
            return node
        source_name = _next_value_for_sequence_name(node, exp)
        try:
            nextval_sql = resolve_sequence_nextval_sql(
                source_name, sequence_value_config
            )
        except ValueError as exc:
            raise SQLFragmentTranslationError(str(exc)) from exc
        return sqlglot.parse_one(nextval_sql, read="postgres")

    return expression.transform(replace_nvf)
