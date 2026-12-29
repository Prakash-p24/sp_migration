"""Transpile PostgreSQL SQL statements and expressions to MSSQL T-SQL using SQLGlot."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter
from src.converters.postgres_to_mssql.function_handlers import (
    FunctionHandlerError,
    apply_postgres_function_handler,
)
from src.converters.postgres_to_mssql.json_handler import (
    rewrite_postgres_json_expressions,
    rewrite_postgres_json_table_functions,
)
from src.converters.postgres_to_mssql.query_handlers import (
    QueryHandlerError,
    apply_postgres_query_handlers,
    rewrite_configured_constructor_components,
    rewrite_redundant_same_type_casts,
    simplify_tsql_redundant_casts,
)


class SQLFragmentTranslationError(ValueError):
    """Raised when SQLGlot cannot safely translate a PostgreSQL fragment to T-SQL."""

    def __init__(self, message: str, *, code: str = "POSTGRES_SQL_TRANSLATION_FAILED"):
        super().__init__(message)
        self.code = code


_IDENTIFIER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def _configured_function_result_types(
    handler_options: dict[str, dict[str, Any]] | None,
) -> dict[str, str]:
    """Read target function return types declared in database handler options."""
    result: dict[str, str] = {}

    def visit(value):
        if isinstance(value, dict):
            function_types = value.get("result_functions")
            if isinstance(function_types, dict):
                result.update(
                    {
                        str(function_name).strip().upper().removesuffix("()"): str(result_type)
                        for function_name, result_type in function_types.items()
                        if function_name and result_type
                    }
                )
            function_name = value.get("result_function")
            result_type = value.get("result_type")
            if isinstance(function_name, str) and isinstance(result_type, str):
                result[function_name.strip().upper().removesuffix("()")] = result_type
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(handler_options or {})
    return result


def _configured_variable_types(
    variable_types: dict[str, str] | None,
    variable_names: dict[str, str] | None,
) -> dict[str, str]:
    result = dict(variable_types or {})
    normalized = {str(name).casefold(): data_type for name, data_type in result.items()}
    for source_name, target_name in (variable_names or {}).items():
        data_type = normalized.get(str(source_name).casefold())
        if data_type:
            result[str(target_name)] = data_type
    return result


def transpile_postgres_statement_to_tsql(
    sql: str,
    statement_kind: str | None = None,
    *,
    variable_names: dict[str, str] | None = None,
    variable_types: dict[str, str] | None = None,
    function_handlers: dict[str, str] | None = None,
    datatype_converter: PostgreSQLDataTypeConverter | None = None,
    datatype_mappings: dict[str, str] | None = None,
    function_handler_options: dict[str, dict[str, Any]] | None = None,
    function_mappings: dict[str, str] | None = None,
    operator_mappings: dict[str, str] | None = None,
    temp_table_names: set[str] | None = None,
    time_zone_rules: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Translate a complete PostgreSQL SQL statement into MSSQL T-SQL."""
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate PostgreSQL SQL fragments."
        ) from exc

    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        return ""
    cleaned = _normalize_bytea_hex_casts(cleaned)
    cleaned = _normalize_bytea_decode_calls(cleaned)

    handlers = {
        name.strip().upper().removesuffix("()"): value
        for name, value in (function_handlers or {}).items()
        if value
    }
    direct_mappings = {
        name.strip().upper().removesuffix("()"): target
        for name, target in (function_mappings or {}).items()
        if target and name.strip().upper().removesuffix("()") not in handlers
    }
    all_marked = {**handlers, **{name: "" for name in direct_mappings}}
    zero_arg_names = {
        name
        for name, target in direct_mappings.items()
        if not re.fullmatch(r"\s*[A-Za-z_][\w$]*\s*(?:\(\s*\))?\s*", target)
    }

    sql_with_markers, function_aliases, _ = _map_sql_tokens(
        cleaned,
        all_marked,
        zero_arg_functions=zero_arg_names,
    )

    converter = datatype_converter or PostgreSQLDataTypeConverter(datatype_mappings)
    try:
        expressions = sqlglot.parse(sql_with_markers, read="postgres")
        if len(expressions) != 1 or expressions[0] is None:
            raise SQLFragmentTranslationError("Expected exactly one PostgreSQL SQL statement.")
        expression = expressions[0]
        if statement_kind is None and not isinstance(expression, (exp.DDL, exp.DML)):
            raise SQLFragmentTranslationError(
                "SQLGlot did not identify this as a translatable DDL or DML statement."
            )

        expression = _replace_variable_references(expression, variable_names or {}, exp)
        expression = rewrite_postgres_json_expressions(expression, sqlglot)
        expression = rewrite_postgres_json_table_functions(expression, sqlglot, converter)
        expression = apply_postgres_query_handlers(
            expression,
            sqlglot,
            converter,
            temp_table_names=temp_table_names,
            function_handler_options=function_handler_options,
            function_aliases=function_aliases,
            time_zone_rules=time_zone_rules,
        )
        expression = _apply_current_timestamp_mapping(
            expression, direct_mappings, exp
        )
        expression = _normalize_postgres_fetch_with_ties(expression, exp)

        matched_handlers: set[str] = set()
        handler_variable_types = _configured_variable_types(variable_types, variable_names)
        handler_result_types = _configured_function_result_types(function_handler_options)
        expression = expression.transform(
            lambda node: _apply_handler_node(
                node,
                handlers,
                function_aliases,
                sqlglot,
                matched_handlers,
                function_handler_options,
                converter,
                handler_variable_types,
                handler_result_types,
                function_aliases,
            )
        )
        expression = rewrite_configured_constructor_components(
            expression, sqlglot, function_handler_options
        )
        expression = _apply_direct_function_mappings(
            expression, function_aliases, direct_mappings, sqlglot
        )
        expression = rewrite_redundant_same_type_casts(
            expression,
            sqlglot,
            function_result_types=_configured_function_result_types(
                function_handler_options
            ),
            variable_types=_configured_variable_types(variable_types, variable_names),
        )
        rendered = _generate_tsql_preserving_source_aliases(
            expression, sqlglot, ErrorLevel
        )
        rendered = _restore_direct_function_mappings(
            rendered, function_aliases, direct_mappings
        )
        rendered = _postprocess_tsql_statement(rendered)
        rendered = _restore_current_timestamp_mapping(rendered, direct_mappings)
        # Let SQLGlot parse PostgreSQL operators in their native form first.
        # Apply database-configured target spellings only to its T-SQL output.
        if operator_mappings:
            rendered, _ = rewrite_postgres_operators(rendered, operator_mappings)
    except SQLFragmentTranslationError:
        raise
    except (FunctionHandlerError, QueryHandlerError) as exc:
        raise SQLFragmentTranslationError(
            str(exc),
            code=getattr(exc, "code", None) or "POSTGRES_SQL_TRANSLATION_FAILED",
        ) from exc
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not translate the PostgreSQL statement: {exc}"
        ) from exc

    return rendered.strip().rstrip(";").strip()


def _generate_tsql_preserving_source_aliases(
    expression, sqlglot, error_level, **generator_options
):
    """Render T-SQL without adding aliases absent from the source AST."""
    from sqlglot.dialects.tsql import TSQL

    base_delete_sql = TSQL.Generator.delete_sql

    def delete_sql(generator, node):
        if not node.meta.get("pg_joined_delete"):
            return base_delete_sql(generator, node)

        target = node.this
        target_name = target.alias or target.name
        target_sql = generator.sql(sqlglot.exp.to_identifier(target_name))
        from_clause = node.args.get("from_")
        if from_clause is None:
            raise SQLFragmentTranslationError(
                "Joined DELETE rewrite has no T-SQL FROM clause."
            )
        parts = [f"DELETE {target_sql}", generator.sql(from_clause)]
        where = node.args.get("where")
        if where is not None:
            parts.append(generator.sql(where))
        return "\n".join(part for part in parts if part)

    transforms = dict(TSQL.Generator.TRANSFORMS)
    transforms.pop(sqlglot.exp.Subquery, None)
    transforms.pop(sqlglot.exp.CTE, None)
    generator = type(
        "TSQLGeneratorPreservingSourceAliases",
        (TSQL.Generator,),
        {"TRANSFORMS": transforms, "delete_sql": delete_sql},
    )
    return generator(
        pretty=True,
        unsupported_level=error_level.RAISE,
        **generator_options,
    ).generate(expression)


def transpile_postgres_expression_to_tsql(
    expression_sql: str,
    *,
    variable_names: dict[str, str] | None = None,
    variable_types: dict[str, str] | None = None,
    function_handlers: dict[str, str] | None = None,
    datatype_converter: PostgreSQLDataTypeConverter | None = None,
    datatype_mappings: dict[str, str] | None = None,
    function_handler_options: dict[str, dict[str, Any]] | None = None,
    function_mappings: dict[str, str] | None = None,
    operator_mappings: dict[str, str] | None = None,
    boolean_value_context: bool = False,
    time_zone_rules: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Translate a standalone PostgreSQL expression or predicate into T-SQL."""
    source = str(expression_sql or "").strip()
    if not source:
        return source
    source = _normalize_bytea_hex_casts(source)
    source = _normalize_bytea_decode_calls(source)
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate PostgreSQL expressions."
        ) from exc

    handlers = {
        name.strip().upper().removesuffix("()"): value
        for name, value in (function_handlers or {}).items()
        if value
    }
    direct_mappings = {
        name.strip().upper().removesuffix("()"): target
        for name, target in (function_mappings or {}).items()
        if target and name.strip().upper().removesuffix("()") not in handlers
    }
    all_marked = {**handlers, **{name: "" for name in direct_mappings}}
    zero_arg_names = {
        name
        for name, target in direct_mappings.items()
        if not re.fullmatch(r"\s*[A-Za-z_][\w$]*\s*(?:\(\s*\))?\s*", target)
    }

    sql_with_markers, function_aliases, _ = _map_sql_tokens(
        f"SELECT {source}",
        all_marked,
        zero_arg_functions=zero_arg_names,
    )
    converter = datatype_converter or PostgreSQLDataTypeConverter(datatype_mappings)
    try:
        parsed = sqlglot.parse_one(sql_with_markers, read="postgres")
        if not isinstance(parsed, exp.Select) or len(parsed.expressions) != 1:
            raise SQLFragmentTranslationError("Expected one PostgreSQL expression.")
        expr = parsed.expressions[0]
        expr = _replace_variable_references(expr, variable_names or {}, exp)
        expr = rewrite_postgres_json_expressions(expr, sqlglot)
        expr = apply_postgres_query_handlers(
            expr,
            sqlglot,
            converter,
            function_handler_options=function_handler_options,
            function_aliases=function_aliases,
            time_zone_rules=time_zone_rules,
        )
        matched_handlers: set[str] = set()
        handler_variable_types = _configured_variable_types(variable_types, variable_names)
        handler_result_types = _configured_function_result_types(function_handler_options)
        expr = expr.transform(
            lambda node: _apply_handler_node(
                node,
                handlers,
                function_aliases,
                sqlglot,
                matched_handlers,
                function_handler_options,
                converter,
                handler_variable_types,
                handler_result_types,
                function_aliases,
            )
        )
        expr = rewrite_configured_constructor_components(
            expr, sqlglot, function_handler_options
        )
        expr = _apply_direct_function_mappings(
            expr, function_aliases, direct_mappings, sqlglot
        )
        expr = rewrite_redundant_same_type_casts(
            expr,
            sqlglot,
            function_result_types=_configured_function_result_types(
                function_handler_options
            ),
            variable_types=_configured_variable_types(variable_types, variable_names),
        )
        if boolean_value_context and _is_predicate_expression(expr, exp):
            expr = exp.Case(
                ifs=[exp.If(this=expr.copy(), true=exp.Literal.number(1))],
                default=exp.Literal.number(0),
            )
        rendered = expr.sql(dialect="tsql", unsupported_level=ErrorLevel.RAISE)
        rendered = _restore_direct_function_mappings(
            rendered, function_aliases, direct_mappings
        )
        rendered = _postprocess_tsql_statement(rendered)
        if operator_mappings:
            rendered, _ = rewrite_postgres_operators(rendered, operator_mappings)
        return rendered
    except SQLFragmentTranslationError:
        raise
    except (FunctionHandlerError, QueryHandlerError) as exc:
        raise SQLFragmentTranslationError(
            str(exc),
            code=getattr(exc, "code", None) or "POSTGRES_SQL_TRANSLATION_FAILED",
        ) from exc
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"Could not translate PostgreSQL expression {expression_sql!r}: {exc}"
        ) from exc


def _is_predicate_expression(node, exp) -> bool:
    predicate_types = (
        exp.EQ,
        exp.NEQ,
        exp.GT,
        exp.GTE,
        exp.LT,
        exp.LTE,
        exp.And,
        exp.Or,
        exp.Not,
        exp.Is,
        exp.Like,
        exp.ILike,
        exp.In,
        exp.Between,
        exp.Exists,
    )
    if isinstance(node, exp.Paren):
        return _is_predicate_expression(node.this, exp)
    return isinstance(node, predicate_types)


def _postprocess_tsql_statement(rendered: str) -> str:
    """Clean up minor SQLGlot T-SQL rendering quirks."""
    # SQLGlot emits `FETCH FIRST n ROWS ONLY`; SQL Server allows both,
    # `FETCH NEXT n ROWS ONLY` is canonical T-SQL.
    rendered = re.sub(
        r"\bFETCH\s+FIRST\b",
        "FETCH NEXT",
        rendered,
        flags=re.IGNORECASE,
    )
    return simplify_tsql_redundant_casts(rendered)


def _normalize_bytea_hex_casts(sql: str) -> str:
    """Normalize X'hex' literals cast to BYTEA into PostgreSQL bytea input syntax."""
    pattern = re.compile(
        r"(?is)\bCAST\s*\(\s*[xX]\s*'([0-9a-fA-F]*)'\s+AS\s+BYTEA\s*\)"
    )

    def replace(match: re.Match[str]) -> str:
        return "CAST('\\x" + match.group(1) + "' AS BYTEA)"

    return pattern.sub(replace, sql)


def _normalize_bytea_decode_calls(sql: str) -> str:
    """Convert PostgreSQL decode(hex_text, 'hex') calls to T-SQL binary literals."""
    pattern = re.compile(
        r"(?is)\bDECODE\s*\(\s*'((?:[0-9a-fA-F]{2})*)'\s*,\s*'hex'\s*\)"
    )
    return pattern.sub(lambda match: "0x" + match.group(1), sql)


def _normalize_postgres_fetch_with_ties(expression, exp):
    """Render PostgreSQL FETCH ... WITH TIES as SQL Server TOP ... WITH TIES."""
    for fetch in list(expression.find_all(exp.Fetch)):
        options = fetch.args.get("limit_options")
        if not options or not options.args.get("with_ties"):
            continue
        query = fetch.parent
        if query is None or not isinstance(query, exp.Query):
            raise SQLFragmentTranslationError(
                "FETCH WITH TIES could not be attached to its query expression."
            )
        if not query.args.get("order"):
            raise SQLFragmentTranslationError(
                "FETCH WITH TIES requires ORDER BY to preserve tied rows."
            )
        count = fetch.args.get("count")
        if count is None:
            raise SQLFragmentTranslationError("FETCH WITH TIES requires a row count.")
        # SQLGlot's T-SQL generator renders a Limit with ties as TOP WITH TIES.
        # `rows=False` prevents the PostgreSQL FETCH keyword ROWS from leaking
        # into the SQL Server TOP clause.
        query.set(
            "limit",
            exp.Limit(
                expression=count.copy(),
                limit_options=exp.LimitOptions(with_ties=True),
            ),
        )
        query.set("offset", None)
    return expression


def _apply_current_timestamp_mapping(expression, mappings, exp):
    """Apply the database mapping to CURRENT_TIMESTAMP AST nodes."""
    if not mappings.get("CURRENT_TIMESTAMP"):
        return expression
    # SQLGlot's T-SQL generator rewrites its CurrentTimestamp node to GETDATE()
    # regardless of the parsed target. Use a temporary function token and
    # restore the database-configured expression after rendering.
    replacement = exp.Anonymous(this="__codex_current_timestamp_mapping")
    return expression.transform(
        lambda node: replacement.copy() if isinstance(node, exp.CurrentTimestamp) else node
    )


def _restore_current_timestamp_mapping(rendered: str, mappings: dict[str, str]) -> str:
    target = mappings.get("CURRENT_TIMESTAMP")
    if not target:
        return rendered
    return re.sub(
        r"\b__codex_current_timestamp_mapping\s*\(\s*\)",
        lambda _: target,
        rendered,
        flags=re.IGNORECASE,
    )


def _apply_handler_node(
    node,
    handlers: dict[str, str],
    aliases: dict[str, str],
    sqlglot,
    matched_handlers: set[str],
    handler_options: dict[str, dict[str, Any]] | None,
    datatype_converter: PostgreSQLDataTypeConverter,
    variable_types: dict[str, str] | None = None,
    function_result_types: dict[str, str] | None = None,
    function_aliases: dict[str, str] | None = None,
):
    return apply_postgres_function_handler(
        node,
        handlers,
        aliases,
        sqlglot,
        matched_handlers,
        handler_options,
        datatype_converter,
        variable_types,
        function_result_types,
        function_aliases,
    )


def _apply_direct_function_mappings(
    expression,
    aliases: dict[str, str],
    direct_mappings: dict[str, str],
    sqlglot,
):
    if not aliases and not direct_mappings:
        return expression
    exp = sqlglot.exp
    normalized = {
        str(k).strip().upper().removesuffix("()"): str(v).strip()
        for k, v in direct_mappings.items()
        if v
    }

    def replace(node):
        if isinstance(node, exp.Anonymous):
            source_name = aliases.get(str(node.this).upper())
            if source_name is None:
                return node
        elif isinstance(node, exp.Func):
            # SQLGlot parses built-ins such as COUNT as specialized nodes, so
            # token markers may not survive parsing in every SQLGlot version.
            source_name = str(node.sql_name() or "").strip().upper().removesuffix("()")
            if source_name not in normalized:
                return node
            alias = next(
                (key for key, value in aliases.items() if value.upper() == source_name),
                None,
            )
            if alias is None:
                alias = f"__sp_migration_pg_fn_mapped_{len(aliases)}"
                aliases[alias.upper()] = source_name
            arguments = []
            this_arg = node.args.get("this")
            if this_arg is not None:
                arguments.append(this_arg.copy())
            arguments.extend(
                item.copy()
                for item in node.args.get("expressions", []) or []
                if item is not None
            )
            return exp.Anonymous(this=alias, expressions=arguments)
        else:
            return node
        target = normalized.get(source_name)
        if not target:
            return exp.Anonymous(this=source_name, expressions=[e.copy() for e in node.expressions])
        fn_match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_$]*)\s*(?:\(\s*\))?", target)
        if fn_match:
            # Keep the marker through SQLGlot generation. Some target dialect
            # generators canonicalize function AST nodes (for example COUNT
            # to COUNT_BIG), overriding an explicit database mapping.
            return node
        if not node.expressions:
            try:
                parsed = sqlglot.parse_one(f"SELECT {target}", read="tsql")
                if isinstance(parsed, exp.Select) and len(parsed.expressions) == 1:
                    return parsed.expressions[0]
            except Exception:
                pass
        return exp.Anonymous(this=source_name, expressions=[e.copy() for e in node.expressions])

    return expression.transform(replace)


def _restore_direct_function_mappings(
    rendered: str,
    aliases: dict[str, str],
    direct_mappings: dict[str, str],
) -> str:
    """Restore mapped function names after SQLGlot has rendered other syntax."""
    normalized = {
        str(source).strip().upper().removesuffix("()"): str(target).strip()
        for source, target in direct_mappings.items()
        if target
    }
    for alias, source_name in aliases.items():
        target = normalized.get(source_name.strip().upper().removesuffix("()"))
        if not target:
            continue
        match = re.fullmatch(
            r"([A-Za-z_][A-Za-z0-9_$]*)\s*(?:\(\s*\))?", target
        )
        if not match:
            continue
        rendered = re.sub(
            rf"(?<![A-Za-z0-9_$]){re.escape(alias)}(?![A-Za-z0-9_$])",
            match.group(1),
            rendered,
            flags=re.IGNORECASE,
        )
    return rendered


def _replace_variable_references(expression, variable_names: dict[str, str], exp):
    """Replace declared PL/pgSQL variable references with T-SQL `@var` parameters."""
    if not variable_names:
        return expression
    exact_vars = {
        key.strip().strip('"'): value
        for key, value in variable_names.items()
        if key and value
    }
    normalized_vars = {
        key.strip().strip('"').casefold(): value
        for key, value in variable_names.items()
        if key and value
    }
    column_counts = {}
    for column in expression.find_all(exp.Column):
        key = column.name.casefold()
        column_counts[key] = column_counts.get(key, 0) + 1

    def is_non_variable_column(node) -> bool:
        parent = node.parent
        # Target column of UPDATE SET col = ...
        if isinstance(parent, exp.EQ) and node is parent.this and isinstance(parent.parent, exp.Update):
            return True
        # Target column list of INSERT INTO tbl (col1, col2)
        if isinstance(parent, exp.Schema):
            return True
        # ColumnDef in CREATE TABLE / JSON_TO_RECORDSET
        if isinstance(parent, exp.ColumnDef):
            return True
        # DatePart / Extract unit identifier
        if isinstance(parent, exp.Extract) and node is parent.this:
            return True
        return False

    def replace(node):
        if isinstance(node, exp.Column) and not node.table and not is_non_variable_column(node):
            target = exact_vars.get(node.name)
            if target is None and column_counts.get(node.name.casefold()) == 1:
                target = normalized_vars.get(node.name.casefold())
            if target:
                return exp.Parameter(this=exp.Var(this=target.lstrip("@")))
        # SQLGlot represents some row-count positions (notably FETCH NEXT n
        # ROWS ONLY) as Var rather than Column. They still refer to PL/pgSQL
        # variables and need the same parameter rewrite.
        if isinstance(node, exp.Var):
            target = normalized_vars.get(str(node.this).strip().strip('"').casefold())
            if target:
                return exp.Parameter(this=exp.Var(this=target.lstrip("@")))
        return node

    return expression.transform(replace, copy=True)


def extract_postgres_data_types(sql: str) -> set[str]:
    """Collect PostgreSQL data type spellings from embedded SQL statements."""
    try:
        import sqlglot
        from sqlglot.errors import ErrorLevel
    except ImportError:
        return set()

    expressions = sqlglot.parse(sql, read="postgres", error_level=ErrorLevel.IGNORE)
    return {
        spelling
        for expression in expressions
        if expression is not None
        for data_type in expression.find_all(sqlglot.exp.DataType)
        for spelling in {
            data_type.sql(dialect="postgres"),
            data_type.sql(),
        }
        if spelling
    }


def find_mapped_function_calls(sql: str, function_names: Iterable[str]) -> set[str]:
    """Find mapped function names used in PostgreSQL SQL text."""
    _, aliases, _ = _map_sql_tokens(sql, {name: "" for name in function_names})
    return set(aliases.values())


def rewrite_postgres_operators(
    sql: str,
    operator_mappings: dict[str, str] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Rewrite configured operator tokens outside literals, identifiers, and comments."""
    rewritten_sql, _, applied = _map_sql_tokens(
        sql,
        {},
        operator_mappings=operator_mappings,
    )
    return rewritten_sql, applied


def _map_sql_tokens(
    sql: str,
    function_handlers: dict[str, str],
    operator_mappings: dict[str, str] | None = None,
    zero_arg_functions: set[str] | None = None,
) -> tuple[str, dict[str, str], list[dict[str, str]]]:
    """Safely mark mapped PostgreSQL function calls and rewrite operators outside literals."""
    names = {
        name.strip().upper().removesuffix("()")
        for name in function_handlers
        if name.strip()
    }
    zero_arg_names = {
        name.strip().upper().removesuffix("()")
        for name in (zero_arg_functions or set())
    }
    operator_patterns = _operator_patterns(operator_mappings or {})

    output: list[str] = []
    aliases: dict[str, str] = {}
    applied_operators: list[dict[str, str]] = []
    marker_prefix = "__sp_migration_pg_fn_"
    while marker_prefix.casefold() in sql.casefold():
        marker_prefix = f"_{marker_prefix}"

    index = 0
    size = len(sql)
    while index < size:
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            end = size if end < 0 else end
            output.append(sql[index:end])
            index = end
            continue
        if sql.startswith("/*", index):
            end = _block_comment_end(sql, index)
            output.append(sql[index:end])
            index = end
            continue

        char = sql[index]
        if char == "'":
            escape_string = index > 0 and sql[index - 1] in "eE" and (
                index == 1 or not (sql[index - 2].isalnum() or sql[index - 2] in "_$")
            )
            end = _quoted_end(sql, index, "'", escape=escape_string)
            output.append(sql[index:end])
            index = end
            continue
        if char == '"':
            end = _quoted_end(sql, index, '"')
            output.append(sql[index:end])
            index = end
            continue
        if char == "$":
            delimiter = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|)\$", sql[index:])
            if delimiter:
                marker = delimiter.group(0)
                close = sql.find(marker, index + len(marker))
                end = size if close < 0 else close + len(marker)
                output.append(sql[index:end])
                index = end
                continue

        # SQL Server local/global temp-table names begin with #. They are
        # identifiers in generated T-SQL, not PostgreSQL's # XOR operator.
        if char == "#" and (index == 0 or not (sql[index - 1].isalnum() or sql[index - 1] in "_$")):
            temp_identifier = re.match(r"#{1,2}[A-Za-z_][A-Za-z0-9_$]*", sql[index:])
            if temp_identifier:
                output.append(temp_identifier.group(0))
                index += len(temp_identifier.group(0))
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

        match = _IDENTIFIER_NAME.match(sql, index)
        if match:
            source_name = match.group(0).upper()
            # Do not mark schema-qualified table/function dots as bare built-ins if preceded by `.`
            preceded_by_dot = index > 0 and sql[index - 1] == "."
            next_index = _next_call_paren(sql, match.end())
            if (
                not preceded_by_dot
                and source_name in names
                and next_index < size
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
    index = open_paren + 1
    while index < len(sql) and sql[index].isspace():
        index += 1
    return index < len(sql) and sql[index] == ")"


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


def _quoted_end(sql: str, start: int, quote: str, *, escape: bool = False) -> int:
    index = start + 1
    while index < len(sql):
        if sql[index] == quote:
            if index + 1 < len(sql) and sql[index + 1] == quote:
                index += 2
                continue
            return index + 1
        if escape and sql[index] == "\\":
            index += 2
            continue
        index += 1
    return len(sql)


def _block_comment_end(sql: str, start: int) -> int:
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
