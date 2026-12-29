"""Specialized PL/pgSQL statement handlers for MSSQL T-SQL conversion."""

from __future__ import annotations

import re
from typing import Callable

import sqlglot
from sqlglot import exp

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter
from src.converters.postgres_to_mssql.dynamic_sql import split_sql_commas
from src.converters.postgres_to_mssql.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    transpile_postgres_statement_to_tsql,
)
from src.ir.procedure import VariableDeclaration


def convert_get_diagnostics(
    source_sql: str,
    variable_names: dict[str, str],
    mapping_rules: dict[str, dict[str, dict]] | None = None,
) -> tuple[str | None, list[dict[str, str]]]:
    """Convert PL/pgSQL `GET [CURRENT | STACKED] DIAGNOSTICS var = item` to T-SQL."""
    cleaned = " ".join(source_sql.strip().rstrip(";").split())
    match = re.fullmatch(
        r"(?is)GET\s+(?:(?:CURRENT|STACKED)\s+)?DIAGNOSTICS\s+(?P<items>.+)",
        cleaned,
    )
    if not match:
        return None, []

    assignments: list[str] = []
    warnings: list[dict[str, str]] = []
    for part in split_sql_commas(match.group("items")):
        assign_match = re.fullmatch(
            r'(?is)(?P<var>(?:"(?:""|[^"])+"|[\w$]+))\s*(?::=|=)\s*(?P<item>[A-Za-z_][A-Za-z0-9_]*)',
            part.strip(),
        )
        if not assign_match:
            return None, []
        var_raw = assign_match.group("var").strip().strip('"')
        diag_item = assign_match.group("item").upper()
        target_var = variable_names.get(var_raw.casefold(), "@" + var_raw.lstrip("@"))
        rule = (mapping_rules or {}).get("ERROR_HANDLING", {}).get(diag_item, {})
        metadata = rule.get("metadata", {}) if isinstance(rule, dict) else {}
        configured_expr = (
            metadata.get("tsql_expression")
            if isinstance(metadata, dict)
            else None
        )
        tsql_expr = configured_expr or (
            rule.get("target") if isinstance(rule, dict) else None
        )
        if tsql_expr is None:
            warnings.append({
                "code": "POSTGRES_DIAGNOSTICS_REQUIRES_REVIEW",
                "message": f"PostgreSQL diagnostics item {diag_item!r} has no configured MSSQL mapping.",
            })
            return None, warnings
        if isinstance(metadata, dict) and metadata.get("requires_review"):
            warnings.append({
                "code": "POSTGRES_DIAGNOSTICS_SEMANTIC_DIFFERENCE",
                "message": str(
                    metadata.get("semantic_difference")
                    or f"PostgreSQL diagnostics item {diag_item!r} differs from the configured MSSQL expression."
                ),
            })
        assignments.append(f"SET {target_var} = {tsql_expr}")

    return ";\n".join(assignments), warnings


def convert_raise_statement(
    source_sql: str,
    attributes: dict,
    *,
    variable_names: dict[str, str],
    translate_expression: Callable[[str], str],
    inside_exception_handler: bool = False,
    output_target: str | None = None,
    output_options: dict | None = None,
) -> tuple[str | None, list[dict[str, str]], bool]:
    """Convert PL/pgSQL `RAISE` statements into T-SQL `THROW` / `PRINT`.

    Returns ``(mssql_sql, warnings, is_blocking_failure)``.
    """
    cleaned = source_sql.strip().rstrip(";").strip()
    if re.fullmatch(r"(?is)RAISE", cleaned):
        if inside_exception_handler:
            return "THROW", [], False
        return (
            None,
            [{
                "code": "POSTGRES_RAISE_REQUIRES_REVIEW",
                "message": "Bare PostgreSQL RAISE outside an EXCEPTION handler cannot be emitted as T-SQL THROW.",
            }],
            True,
        )

    level_match = re.match(
        r"(?is)^RAISE(?:\s+(DEBUG|LOG|INFO|NOTICE|WARNING|EXCEPTION))?\s*(.*)$",
        cleaned,
    )
    if not level_match:
        return (
            None,
            [{
                "code": "POSTGRES_RAISE_REQUIRES_REVIEW",
                "message": f"Could not parse PostgreSQL RAISE statement {source_sql!r}.",
            }],
            True,
        )

    level = (level_match.group(1) or str(attributes.get("raise_level") or "EXCEPTION")).upper()
    rest = level_match.group(2).strip()

    # Split optional `USING option = expr, ...` outside quotes/parens.
    using_options: dict[str, str] = {}
    main_part = rest
    using_pos = _find_top_level_keyword(rest, "USING")
    if using_pos is not None:
        main_part = rest[:using_pos].strip()
        using_str = rest[using_pos + len("USING"):].strip()
        for opt in split_sql_commas(using_str):
            opt_match = re.fullmatch(r"(?is)([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", opt.strip())
            if opt_match:
                using_options[opt_match.group(1).upper()] = opt_match.group(2).strip()

    if level == "EXCEPTION":
        # Check for SQLSTATE / condition name before format string: `RAISE EXCEPTION SQLSTATE '45000'` or `RAISE division_by_zero`
        message_expr = _format_raise_message(main_part, using_options.get("MESSAGE"), translate_expression)
        if message_expr is None:
            if inside_exception_handler:
                return "THROW", [], False
            message_expr = "N'PostgreSQL exception raised'"
        errcode_raw = using_options.get("ERRCODE")
        error_num = "50000"
        if errcode_raw:
            digits = re.sub(r"\D", "", errcode_raw)
            if digits and int(digits) >= 50000:
                error_num = str(int(digits))
        if re.fullmatch(r"N?'(?:''|[^'])*'", message_expr):
            return f"THROW {error_num}, {message_expr}, 1;", [], False
        return (
            f"DECLARE @__err_msg NVARCHAR(2048) = LEFT(CAST({message_expr} AS NVARCHAR(MAX)), 2048);\n"
            f"THROW {error_num}, @__err_msg, 1;",
            [],
            False,
        )

    # Non-exception RAISE levels use the configured database output mapping.
    options = output_options if isinstance(output_options, dict) else {}
    argument_template = options.get("argument_template")
    literal_template = options.get("literal_template")
    escaped_percent_literal = options.get("escaped_percent_literal")
    concat_function = options.get("concat_function")
    warning_options = options.get("semantic_warning")
    if (
        not output_target
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", output_target) is None
        or not isinstance(argument_template, str)
        or argument_template.count("{value}") != 1
        or not isinstance(literal_template, str)
        or literal_template.count("{value}") != 1
        or not isinstance(escaped_percent_literal, str)
        or not isinstance(concat_function, str)
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", concat_function) is None
        or not isinstance(warning_options, dict)
        or not isinstance(warning_options.get("code"), str)
        or not isinstance(warning_options.get("message_template"), str)
    ):
        return (
            None,
            [{
                "code": "POSTGRES_RAISE_REQUIRES_REVIEW",
                "message": "The configured PostgreSQL RAISE output mapping is missing valid handler options.",
            }],
            True,
        )
    message_expr = _format_raise_message(
        main_part,
        using_options.get("MESSAGE"),
        translate_expression,
        argument_template=argument_template,
        literal_template=literal_template,
        escaped_percent_literal=escaped_percent_literal,
        concat_function=concat_function,
    )
    if message_expr is None:
        return (
            None,
            [{
                "code": "POSTGRES_RAISE_REQUIRES_REVIEW",
                "message": "PostgreSQL RAISE formatting options could not be mapped to T-SQL PRINT.",
            }],
            True,
        )
    warnings = [{
        "code": warning_options["code"],
        "message": warning_options["message_template"].format(
            level=level, target=output_target
        ),
    }]
    return f"{output_target} {message_expr}", warnings, False


def _format_raise_message(
    main_part: str,
    using_message: str | None,
    translate_expression: Callable[[str], str],
    *,
    argument_template: str = "COALESCE(CAST({value} AS NVARCHAR(MAX)), N'<NULL>')",
    literal_template: str = "N'{value}'",
    escaped_percent_literal: str = "'%'",
    concat_function: str = "CONCAT",
) -> str | None:
    if main_part:
        args = split_sql_commas(main_part)
        fmt_raw = args[0]
        fmt_match = re.fullmatch(r"E?'((?:''|[^'])*)'", fmt_raw, re.IGNORECASE | re.DOTALL)
        if fmt_match:
            fmt_body = fmt_match.group(1).replace("''", "'")
            extra_args = args[1:]
            if not extra_args and "%" not in fmt_body:
                return translate_expression(fmt_raw)
            if "%" in fmt_body:
                return _expand_pg_raise_format(
                    fmt_body,
                    extra_args,
                    translate_expression,
                    argument_template=argument_template,
                    literal_template=literal_template,
                    escaped_percent_literal=escaped_percent_literal,
                    concat_function=concat_function,
                )
            if not extra_args:
                return translate_expression(fmt_raw)
        elif len(args) == 1:
            return translate_expression(args[0])
    if using_message:
        return translate_expression(using_message)
    return None


def _expand_pg_raise_format(
    fmt_body: str,
    args: list[str],
    translate_expression: Callable[[str], str],
    *,
    argument_template: str,
    literal_template: str,
    escaped_percent_literal: str,
    concat_function: str,
) -> str:
    tokens = re.split(r"(%%|%)", fmt_body)
    arg_idx = 0
    parts: list[str] = []
    for token in tokens:
        if not token:
            continue
        if token == "%%":
            parts.append(escaped_percent_literal)
        elif token == "%":
            if arg_idx < len(args):
                translated = translate_expression(args[arg_idx])
                arg_idx += 1
                parts.append(argument_template.replace("{value}", translated))
            else:
                parts.append(escaped_percent_literal)
        else:
            parts.append(
                literal_template.replace("{value}", token.replace("'", "''"))
            )
    if not parts:
        return literal_template.replace("{value}", "")
    if len(parts) == 1:
        return parts[0]
    return f"{concat_function}({', '.join(parts)})"


def _find_top_level_keyword(text: str, keyword: str) -> int | None:
    index = 0
    depth = 0
    size = len(text)
    upper_kw = keyword.upper()
    while index < size:
        char = text[index]
        if char in {"'", '"'}:
            index += 1
            while index < size:
                if text[index] == char:
                    if index + 1 < size and text[index + 1] == char:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if depth == 0 and (char.isalpha() or char == "_"):
            match = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[index:])
            if match:
                prev_ok = index == 0 or not (text[index - 1].isalnum() or text[index - 1] == "_")
                if prev_ok and match.group(0).upper() == upper_kw:
                    return index
                index += match.end()
                continue
        index += 1
    return None


def convert_select_into_statement(
    source_sql: str,
    *,
    variable_names: dict[str, str],
    function_handlers: dict[str, str],
    datatype_converter: PostgreSQLDataTypeConverter,
    function_handler_options: dict[str, dict],
    function_mappings: dict[str, str],
    operator_mappings: dict[str, str],
    temp_table_names: set[str],
    strict_row_count_options: dict | None = None,
) -> tuple[str | None, str | None]:
    """Handle PL/pgSQL `SELECT ... INTO [STRICT] vars...` and `SELECT ... INTO TEMP TABLE`.

    Returns ``(mssql_sql, created_temp_table_name)``.
    """
    cleaned = source_sql.strip().rstrip(";").strip()
    # First detect `SELECT ... INTO [TEMP|TEMPORARY] [TABLE] tbl ...`
    temp_into = re.search(
        r"(?is)\bINTO\s+(?:(?P<temp>TEMP(?:ORARY)?)\s+)?(?:TABLE\s+)?(?P<table>(?:\"[^\"]+\"|[A-Za-z_][\w$]*)(?:\s*\.\s*(?:\"[^\"]+\"|[A-Za-z_][\w$]*))?)\s+(?=FROM\b|WHERE\b|GROUP\b|HAVING\b|ORDER\b|LIMIT\b|$)",
        cleaned,
    )
    if temp_into and (temp_into.group("temp") or re.search(r"(?is)\bINTO\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", cleaned)):
        table_raw = temp_into.group("table").strip().strip('"')
        is_temp = bool(temp_into.group("temp"))
        if is_temp:
            temp_table_names.add(table_raw)
            replacement_sql = (
                cleaned[:temp_into.start()]
                + f"INTO #{table_raw} "
                + cleaned[temp_into.end():]
            )
            created_name = table_raw
        else:
            replacement_sql = (
                cleaned[:temp_into.start()]
                + f"INTO {table_raw} "
                + cleaned[temp_into.end():]
            )
            created_name = None
        tsql = transpile_postgres_statement_to_tsql(
            replacement_sql,
            "select",
            variable_names=variable_names,
            function_handlers=function_handlers,
            datatype_converter=datatype_converter,
            function_handler_options=function_handler_options,
            function_mappings=function_mappings,
            operator_mappings=operator_mappings,
            temp_table_names=temp_table_names,
        )
        return tsql, created_name

    # Detect PL/pgSQL `SELECT ... INTO [STRICT] var1, var2 ... FROM ...`
    into_pos = _find_top_level_keyword(cleaned, "INTO")
    if into_pos is None:
        return None, None

    after_into = cleaned[into_pos + 4:].lstrip()
    strict = False
    if re.match(r"(?is)^STRICT\b", after_into):
        strict = True
        after_into = re.sub(r"(?is)^STRICT\s+", "", after_into)

    # Find end of target list (before FROM, WHERE, GROUP, HAVING, ORDER, LIMIT, UNION, INTERSECT, EXCEPT, or end).
    end_kw_pos = None
    for kw in ("FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "FETCH", "UNION", "INTERSECT", "EXCEPT"):
        pos = _find_top_level_keyword(after_into, kw)
        if pos is not None and (end_kw_pos is None or pos < end_kw_pos):
            end_kw_pos = pos

    if end_kw_pos is not None:
        targets_str = after_into[:end_kw_pos].strip()
        tail_sql = " " + after_into[end_kw_pos:].strip()
    else:
        targets_str = after_into.strip()
        tail_sql = ""

    targets = [t.strip().strip('"') for t in split_sql_commas(targets_str) if t.strip()]
    if not targets:
        return None, None

    # Only treat as variable INTO if targets match declared variables (or no TABLE/TEMP keyword).
    if not all(
        t.casefold() in variable_names or re.fullmatch(r"[A-Za-z_][\w$]*", t)
        for t in targets
    ):
        return None, None

    # Reconstruct clean SELECT without INTO so SQLGlot parses and transpiles projections + clauses.
    clean_select = cleaned[:into_pos].rstrip() + tail_sql
    tsql_select = transpile_postgres_statement_to_tsql(
        clean_select,
        "select",
        variable_names=variable_names,
        function_handlers=function_handlers,
        datatype_converter=datatype_converter,
        function_handler_options=function_handler_options,
        function_mappings=function_mappings,
        operator_mappings=operator_mappings,
        temp_table_names=temp_table_names,
    )
    ast = sqlglot.parse_one(tsql_select, read="tsql")
    if not isinstance(ast, exp.Select) or len(ast.expressions) != len(targets):
        raise SQLFragmentTranslationError(
            "SELECT INTO target variable count does not match SELECT projection count."
        )

    assignments = []
    for proj, target in zip(ast.expressions, targets):
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        tsql_var = variable_names.get(target.casefold(), "@" + target.lstrip("@"))
        assignments.append(f"{tsql_var} = {inner.sql(dialect='tsql')}")

    # Replace SELECT list with @var = expr assignments.
    from_index = re.search(r"\bSELECT\b(?:\s+TOP\s*\(?[^)]+\)?)?", tsql_select, re.IGNORECASE)
    if not from_index:
        return None, None
    # Rebuild cleanly via string replacement of projection list on AST.
    ast.set(
        "expressions",
        [
            exp.EQ(
                this=exp.Parameter(this=exp.Var(this=variable_names.get(t.casefold(), "@" + t.lstrip("@")).lstrip("@"))),
                expression=proj.this.copy() if isinstance(proj, exp.Alias) else proj.copy(),
            )
            for proj, t in zip(ast.expressions, targets)
        ],
    )
    rendered = ast.sql(dialect="tsql")
    if strict:
        options = (
            strict_row_count_options
            if isinstance(strict_row_count_options, dict)
            else {}
        )
        template = options.get("strict_row_count_template")
        row_count_expression = options.get("row_count_expression")
        expected_count = options.get("expected_count")
        error_number = options.get("error_number")
        state = options.get("state")
        message = options.get("message")
        if (
            not isinstance(template, str)
            or not isinstance(row_count_expression, str)
            or re.fullmatch(r"@@[A-Za-z_][A-Za-z0-9_]*", row_count_expression) is None
            or not isinstance(expected_count, int)
            or isinstance(expected_count, bool)
            or not isinstance(error_number, int)
            or isinstance(error_number, bool)
            or not isinstance(state, int)
            or isinstance(state, bool)
            or not isinstance(message, str)
        ):
            raise SQLFragmentTranslationError(
                "SELECT INTO STRICT has no valid database row-count handler options."
            )
        try:
            rendered += template.format(
                row_count_expression=row_count_expression,
                expected_count=expected_count,
                error_number=error_number,
                message=message.replace("'", "''"),
                state=state,
            )
        except (KeyError, ValueError, IndexError) as exc:
            raise SQLFragmentTranslationError(
                "SELECT INTO STRICT row-count template is invalid."
            ) from exc
    return rendered, None


def convert_dml_returning_into(
    source_sql: str,
    statement_kind: str,
    *,
    variable_names: dict[str, str],
    variable_types: dict[str, str],
    generated_declarations: list[VariableDeclaration],
    temp_counter: list[int],
    function_handlers: dict[str, str],
    datatype_converter: PostgreSQLDataTypeConverter,
    function_handler_options: dict[str, dict],
    function_mappings: dict[str, str],
    operator_mappings: dict[str, str],
    temp_table_names: set[str],
) -> str | None:
    """Convert `INSERT/UPDATE/DELETE ... RETURNING cols INTO [STRICT] vars` into T-SQL OUTPUT INTO @table."""
    cleaned = source_sql.strip().rstrip(";").strip()
    ret_pos = _find_top_level_keyword(cleaned, "RETURNING")
    if ret_pos is None:
        return None

    after_ret = cleaned[ret_pos + len("RETURNING"):].strip()
    into_pos = _find_top_level_keyword(after_ret, "INTO")
    if into_pos is None:
        return None

    ret_cols_str = after_ret[:into_pos].strip()
    into_str = after_ret[into_pos + 4:].strip()
    strict = False
    if re.match(r"(?is)^STRICT\b", into_str):
        strict = True
        into_str = re.sub(r"(?is)^STRICT\s+", "", into_str).strip()

    ret_exprs = [item.strip() for item in split_sql_commas(ret_cols_str) if item.strip()]
    targets = [item.strip().strip('"') for item in split_sql_commas(into_str) if item.strip()]
    if not ret_exprs or len(ret_exprs) != len(targets):
        raise SQLFragmentTranslationError(
            "RETURNING expression count must match INTO variable count."
        )

    # Transpile the DML with RETURNING (without INTO) first so query_handlers converts RETURNING -> OUTPUT INSERTED/DELETED.
    dml_without_into = cleaned[:ret_pos].rstrip() + " RETURNING " + ret_cols_str
    tsql_dml = transpile_postgres_statement_to_tsql(
        dml_without_into,
        statement_kind,
        variable_names=variable_names,
        function_handlers=function_handlers,
        datatype_converter=datatype_converter,
        function_handler_options=function_handler_options,
        function_mappings=function_mappings,
        operator_mappings=operator_mappings,
        temp_table_names=temp_table_names,
    )

    temp_counter[0] += 1
    table_var_name = f"__ret_out_{temp_counter[0]}"
    columns_meta = []
    select_assignments = []
    for idx, target in enumerate(targets, start=1):
        col_name = f"col_{idx}"
        tsql_type = variable_types.get(target.casefold(), "NVARCHAR(MAX)")
        columns_meta.append({"name": col_name, "target_data_type": tsql_type})
        tsql_var = variable_names.get(target.casefold(), "@" + target.lstrip("@"))
        select_assignments.append(f"{tsql_var} = [{col_name}]")

    generated_declarations.append(
        VariableDeclaration(
            name=table_var_name,
            data_type="TABLE",
            metadata={
                "declaration_kind": "TABLE_VARIABLE",
                "generated_by": "postgres_to_mssql_converter",
                "columns": columns_meta,
            },
        )
    )

    # Insert `INTO @__ret_out_N` right after `OUTPUT ...` in the generated T-SQL DML.
    ast = sqlglot.parse_one(tsql_dml, read="tsql")
    returning_node = ast.args.get("returning")
    if isinstance(returning_node, exp.Returning):
        output_list_sql = ", ".join(item.sql(dialect="tsql") for item in returning_node.expressions)
        # Rebuild OUTPUT clause with INTO @table_var
        tsql_with_into = re.sub(
            r"(?is)\bOUTPUT\s+" + re.escape(output_list_sql),
            f"OUTPUT {output_list_sql} INTO @{table_var_name}",
            tsql_dml,
            count=1,
        )
    else:
        tsql_with_into = tsql_dml

    followup = f"SELECT TOP 1 {', '.join(select_assignments)} FROM @{table_var_name}"
    result = f"{tsql_with_into};\n{followup}"
    if strict:
        result += ";\nIF @@ROWCOUNT <> 1 THROW 50000, 'RETURNING INTO STRICT expected exactly one row.', 1"
    return result


def convert_temp_table_or_ddl(
    source_sql: str,
    *,
    datatype_converter: PostgreSQLDataTypeConverter,
    temp_table_names: set[str],
    variable_names: dict[str, str],
    function_handlers: dict[str, str],
    function_handler_options: dict[str, dict],
    function_mappings: dict[str, str],
    operator_mappings: dict[str, str],
    temp_table_lifecycle: dict[str, str] | None = None,
) -> tuple[str | None, list[dict[str, str]]]:
    """Convert PostgreSQL CREATE TEMP TABLE, DROP TABLE, and TRUNCATE TABLE statements."""
    cleaned = source_sql.strip().rstrip(";").strip()
    warnings: list[dict[str, str]] = []

    # CREATE [TEMP|TEMPORARY] TABLE [IF NOT EXISTS] name AS SELECT ...
    ctas_match = re.fullmatch(
        r'(?is)CREATE\s+(?:(?P<temp>TEMP(?:ORARY)?)\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
        r'(?P<name>(?:"(?:""|[^"])+"|[\w$]+)(?:\s*\.\s*(?:"(?:""|[^"])+"|[\w$]+))?)'
        r'(?:\s+ON\s+COMMIT\s+(?P<on_commit>PRESERVE\s+ROWS|DELETE\s+ROWS|DROP))?\s+AS\s+(?P<query>[\s\S]+)',
        cleaned,
    )
    if ctas_match:
        raw_name = ctas_match.group("name").strip().strip('"')
        is_temp = bool(ctas_match.group("temp"))
        if is_temp:
            temp_table_names.add(raw_name)
            if temp_table_lifecycle is not None:
                temp_table_lifecycle[raw_name] = " ".join(
                    (ctas_match.group("on_commit") or "").upper().split()
                )
        target_name = f"#{raw_name}" if is_temp else raw_name
        query_tsql = transpile_postgres_statement_to_tsql(
            ctas_match.group("query"),
            "select",
            variable_names=variable_names,
            function_handlers=function_handlers,
            datatype_converter=datatype_converter,
            function_handler_options=function_handler_options,
            function_mappings=function_mappings,
            operator_mappings=operator_mappings,
            temp_table_names=temp_table_names,
        )
        # Inject INTO #target before FROM in top-level SELECT.
        ast = sqlglot.parse_one(query_tsql, read="tsql")
        if isinstance(ast, exp.Select):
            ast.set("into", exp.Into(this=exp.Table(this=exp.to_identifier(target_name))))
            return ast.sql(dialect="tsql"), warnings
        return f"SELECT * INTO {target_name} FROM ({query_tsql}) AS __ctas", warnings

    # CREATE [TEMP|TEMPORARY] TABLE [IF NOT EXISTS] name (cols...) [ON COMMIT ...]
    create_match = re.fullmatch(
        r'(?is)CREATE\s+(?:(?P<temp>TEMP(?:ORARY)?)\s+)?TABLE\s+(?P<if_not>IF\s+NOT\s+EXISTS\s+)?'
        r'(?P<name>(?:"(?:""|[^"])+"|[\w$]+)(?:\s*\.\s*(?:"(?:""|[^"])+"|[\w$]+))?)'
        r'\s*\((?P<cols>[\s\S]+)\)(?:\s+ON\s+COMMIT\s+(?P<on_commit>PRESERVE\s+ROWS|DELETE\s+ROWS|DROP))?',
        cleaned,
    )
    if create_match:
        raw_name = create_match.group("name").strip().strip('"')
        is_temp = bool(create_match.group("temp"))
        name_parts = [part.strip().strip('"') for part in raw_name.split(".")]
        if is_temp and len(name_parts) > 1 and name_parts[0].casefold() == "pg_temp":
            raw_name = name_parts[-1]
        if is_temp:
            temp_table_names.add(raw_name)
            if temp_table_lifecycle is not None:
                temp_table_lifecycle[raw_name] = " ".join(
                    (create_match.group("on_commit") or "").upper().split()
                )
        target_name = f"#{raw_name}" if is_temp else raw_name
        # Parse the intermediate statement as PostgreSQL. An unquoted # name
        # is tokenized as an operator there, so quote it for parsing. The
        # temp-table AST rewrite removes that quoting for the T-SQL output.
        escaped_target_name = target_name.replace('"', '""')
        parse_target_name = f'"{escaped_target_name}"' if is_temp else target_name
        target_sql = (
            f"CREATE TABLE {parse_target_name} ({create_match.group('cols')})"
            if is_temp
            else f"CREATE TABLE {raw_name} ({create_match.group('cols')})"
        )
        tsql = transpile_postgres_statement_to_tsql(
            target_sql,
            "ddl",
            variable_names=variable_names,
            function_handlers=function_handlers,
            datatype_converter=datatype_converter,
            function_handler_options=function_handler_options,
            function_mappings=function_mappings,
            operator_mappings=operator_mappings,
            temp_table_names=temp_table_names,
        )
        # Convert SERIAL / BIGSERIAL / SMALLSERIAL inside column defs to INT/BIGINT/SMALLINT IDENTITY(1,1)
        tsql = re.sub(r"(?i)\bBIGSERIAL\b", "BIGINT IDENTITY(1,1)", tsql)
        tsql = re.sub(r"(?i)\bSMALLSERIAL\b", "SMALLINT IDENTITY(1,1)", tsql)
        tsql = re.sub(r"(?i)\bSERIAL\b", "INT IDENTITY(1,1)", tsql)
        if create_match.group("if_not"):
            object_ref = f"tempdb..#{raw_name}" if is_temp else raw_name
            tsql = f"IF OBJECT_ID('{object_ref}', 'U') IS NULL\n{tsql}"
        return tsql, warnings

    # DROP TABLE [IF EXISTS] name [CASCADE|RESTRICT]
    drop_match = re.fullmatch(
        r'(?is)DROP\s+TABLE\s+(?P<if_exists>IF\s+EXISTS\s+)?'
        r'(?P<name>(?:"(?:""|[^"])+"|[\w$]+)(?:\s*\.\s*(?:"(?:""|[^"])+"|[\w$]+))?)'
        r'(?:\s+(?P<cascade>CASCADE|RESTRICT))?',
        cleaned,
    )
    if drop_match:
        raw_name = drop_match.group("name").strip().strip('"')
        name_parts = [part.strip().strip('"') for part in raw_name.split(".")]
        bare_name = name_parts[-1]
        is_pg_temp = len(name_parts) > 1 and name_parts[0].casefold() == "pg_temp"
        known_temp_names = {name.casefold() for name in temp_table_names}
        if is_pg_temp:
            temp_table_names.add(bare_name)
        is_temp = raw_name.casefold() in known_temp_names or (
            is_pg_temp or bare_name.casefold() in known_temp_names
        )
        target = f"#{bare_name}" if is_temp else ".".join(
            f"[{p.strip().strip('\"')}]" for p in raw_name.split(".")
        )
        if drop_match.group("cascade"):
            warnings.append({
                "code": "POSTGRES_DDL_CASCADE_OMITTED",
                "message": "MSSQL DROP TABLE does not support CASCADE; dependent foreign keys must be dropped explicitly.",
            })
        if_exists = "IF EXISTS " if drop_match.group("if_exists") else ""
        return f"DROP TABLE {if_exists}{target}", warnings

    # TRUNCATE [TABLE] name [RESTART IDENTITY | CONTINUE IDENTITY] [CASCADE | RESTRICT]
    trunc_match = re.fullmatch(
        r'(?is)TRUNCATE\s+(?:TABLE\s+)?'
        r'(?P<name>(?:"(?:""|[^"])+"|[\w$]+)(?:\s*\.\s*(?:"(?:""|[^"])+"|[\w$]+))?)'
        r'(?P<opts>(?:\s+(?:RESTART\s+IDENTITY|CONTINUE\s+IDENTITY|CASCADE|RESTRICT))*)',
        cleaned,
    )
    if trunc_match:
        raw_name = trunc_match.group("name").strip().strip('"')
        name_parts = [part.strip().strip('"') for part in raw_name.split(".")]
        bare_name = name_parts[-1]
        is_pg_temp = len(name_parts) > 1 and name_parts[0].casefold() == "pg_temp"
        known_temp_names = {name.casefold() for name in temp_table_names}
        if is_pg_temp:
            temp_table_names.add(bare_name)
        is_temp = raw_name.casefold() in known_temp_names or (
            is_pg_temp or bare_name.casefold() in known_temp_names
        )
        target = f"#{bare_name}" if is_temp else ".".join(
            f"[{p.strip().strip('\"')}]" for p in raw_name.split(".")
        )
        opts = (trunc_match.group("opts") or "").upper()
        if "CASCADE" in opts:
            warnings.append({
                "code": "POSTGRES_TRUNCATE_CASCADE_OMITTED",
                "message": "MSSQL TRUNCATE TABLE does not support CASCADE.",
            })
        result = f"TRUNCATE TABLE {target}"
        if "RESTART" in opts and not is_temp:
            result += f";\nDBCC CHECKIDENT ('{raw_name}', RESEED, 0)"
        return result, warnings

    return None, warnings
