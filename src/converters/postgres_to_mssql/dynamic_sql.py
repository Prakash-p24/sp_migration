"""Convert PL/pgSQL dynamic SQL (EXECUTE ... INTO ... USING ...) to T-SQL sp_executesql."""

from __future__ import annotations

import re
from typing import Callable

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter
from src.converters.postgres_to_mssql.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    transpile_postgres_statement_to_tsql,
)


def split_sql_commas(value: str) -> list[str]:
    """Split a SQL list on commas outside string literals and nested parentheses."""
    parts: list[str] = []
    start = 0
    depth = 0
    index = 0
    quote: str | None = None
    while index < len(value):
        char = value[index]
        if quote:
            if char == quote:
                if index + 1 < len(value) and value[index + 1] == quote:
                    index += 2
                    continue
                quote = None
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(value[start:index].strip())
            start = index + 1
        index += 1
    tail = value[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def decode_pg_string_literal(value: str) -> str | None:
    """Decode a PostgreSQL single-quoted or dollar-quoted string literal."""
    text = value.strip()
    single = re.fullmatch(r"E?'((?:''|[^'])*)'", text, re.IGNORECASE | re.DOTALL)
    if single:
        return single.group(1).replace("''", "'")
    dollar = re.fullmatch(r"\$([A-Za-z_0-9]*)\$([\s\S]*)\$\1\$", text)
    if dollar:
        return dollar.group(2)
    return None


def bind_pg_positional_parameters(sql: str, param_count: int) -> str:
    """Replace PostgreSQL `$1, $2, ...` dynamic bind markers with `@p1, @p2, ...` outside literals."""
    if param_count <= 0:
        return sql
    result: list[str] = []
    index = 0
    size = len(sql)
    while index < size:
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            end = size if end < 0 else end
            result.append(sql[index:end])
            index = end
            continue
        if sql.startswith("/*", index):
            depth = 1
            start = index
            index += 2
            while index < size and depth:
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
        if sql[index] in {"'", '"'}:
            quote = sql[index]
            start = index
            index += 1
            while index < size:
                if sql[index] == quote:
                    if index + 1 < size and sql[index + 1] == quote:
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            result.append(sql[start:index])
            continue
        if sql[index] == "$":
            match = re.match(r"\$(\d+)\b", sql[index:])
            if match:
                pos = int(match.group(1))
                if 1 <= pos <= param_count:
                    result.append(f"@p{pos}")
                    index += match.end()
                    continue
        result.append(sql[index])
        index += 1
    return "".join(result)


def parse_pg_execute_statement(source_sql: str) -> dict | None:
    """Parse `EXECUTE [IMMEDIATE] <expr> [INTO [STRICT] <targets>] [USING <args>]`."""
    text = source_sql.strip().rstrip(";").strip()
    if not re.match(r"(?is)^EXECUTE\b", text):
        return None
    body = re.sub(r"(?is)^EXECUTE\s+(?:IMMEDIATE\s+)?", "", text).strip()

    # Scan top-level keywords INTO and USING outside strings and parentheses.
    tokens = _scan_top_level_clauses(body, {"INTO", "USING"})
    query_expr = tokens["head"].strip()
    into_clause = tokens.get("INTO")
    using_clause = tokens.get("USING")

    strict = False
    into_targets: list[str] = []
    if into_clause is not None:
        into_text = into_clause.strip()
        if re.match(r"(?is)^STRICT\b", into_text):
            strict = True
            into_text = re.sub(r"(?is)^STRICT\s+", "", into_text).strip()
        into_targets = [item.strip() for item in split_sql_commas(into_text) if item.strip()]

    using_args: list[str] = []
    if using_clause is not None:
        using_args = [item.strip() for item in split_sql_commas(using_clause) if item.strip()]

    return {
        "query_expr": query_expr,
        "into_targets": into_targets,
        "strict": strict,
        "using_args": using_args,
    }


def _scan_top_level_clauses(text: str, keywords: set[str]) -> dict[str, str]:
    clauses: dict[str, str] = {}
    current_key = "head"
    start = 0
    index = 0
    size = len(text)
    depth = 0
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
                word = match.group(0).upper()
                prev_ok = index == 0 or not (text[index - 1].isalnum() or text[index - 1] == "_")
                if prev_ok and word in keywords:
                    clauses[current_key] = text[start:index].strip()
                    current_key = word
                    start = index + match.end()
                    index = start
                    continue
                index += match.end()
                continue
        index += 1
    clauses[current_key] = text[start:].strip()
    return clauses


def convert_pg_execute_to_tsql(
    source_sql: str,
    *,
    variable_names: dict[str, str],
    variable_types: dict[str, str],
    datatype_converter: PostgreSQLDataTypeConverter,
    translate_expression: Callable[[str], str],
    function_handlers: dict[str, str] | None = None,
    function_mappings: dict[str, str] | None = None,
    function_handler_options: dict[str, dict] | None = None,
    operator_mappings: dict[str, str] | None = None,
    temp_table_names: set[str] | None = None,
) -> tuple[str | None, list[str]]:
    """Convert a PL/pgSQL `EXECUTE` statement into T-SQL `EXEC sp_executesql` / `EXEC(...)`.

    Returns ``(mssql_sql, warnings)``. If ``mssql_sql`` is None, callers should flag
    for manual review.
    """
    parsed = parse_pg_execute_statement(source_sql)
    if parsed is None:
        return None, ["Could not parse PL/pgSQL EXECUTE statement."]

    warnings: list[str] = []
    query_expr = parsed["query_expr"]
    into_targets = parsed["into_targets"]
    using_args = parsed["using_args"]
    strict = parsed["strict"]

    if not query_expr:
        return None, ["PL/pgSQL EXECUTE statement has no SQL expression."]

    # Infer T-SQL types for USING parameters.
    using_tsql_exprs: list[str] = []
    param_defs: list[str] = []
    param_bindings: list[str] = []
    for idx, arg in enumerate(using_args, start=1):
        tsql_arg = translate_expression(arg)
        using_tsql_exprs.append(tsql_arg)
        arg_key = arg.strip().strip('"').casefold()
        inferred_type = variable_types.get(arg_key, "NVARCHAR(MAX)")
        if inferred_type == "NVARCHAR":
            inferred_type = "NVARCHAR(MAX)"
        param_defs.append(f"@p{idx} {inferred_type}")
        param_bindings.append(f"@p{idx} = {tsql_arg}")

    # Resolve INTO targets as T-SQL variables.
    tsql_into_vars: list[str] = []
    out_defs: list[str] = []
    out_bindings: list[str] = []
    for idx, target in enumerate(into_targets, start=1):
        clean = target.strip().strip('"')
        var_name = variable_names.get(clean.casefold(), "@" + clean.lstrip("@"))
        tsql_into_vars.append(var_name)
        var_type = variable_types.get(clean.casefold(), "NVARCHAR(MAX)")
        out_defs.append(f"@__out_{idx} {var_type} OUTPUT")
        out_bindings.append(f"@__out_{idx} = {var_name} OUTPUT")

    literal_query = decode_pg_string_literal(query_expr)
    if literal_query is not None:
        bound_query = bind_pg_positional_parameters(literal_query, len(using_args))
        # Translate the static SQL string if possible (keeping @p1..@pn markers).
        dyn_var_map = {**variable_names}
        for idx in range(1, len(using_args) + 1):
            dyn_var_map[f"p{idx}"] = f"@p{idx}"
        try:
            # Protect @p1..@pn during postgres SQLGlot parsing by substituting temporary identifiers.
            marker_map: dict[str, str] = {}
            protected_sql = bound_query
            for idx in range(1, len(using_args) + 1):
                marker = f"__pg_dyn_p{idx}__"
                marker_map[marker] = f"@p{idx}"
                protected_sql = re.sub(rf"@p{idx}\b", marker, protected_sql)
            transpiled = transpile_postgres_statement_to_tsql(
                protected_sql,
                "select" if protected_sql.lstrip().upper().startswith(("SELECT", "WITH")) else None,
                variable_names={marker: val for marker, val in marker_map.items()},
                function_handlers=function_handlers,
                datatype_converter=datatype_converter,
                function_handler_options=function_handler_options,
                function_mappings=function_mappings,
                operator_mappings=operator_mappings,
                temp_table_names=temp_table_names,
            )
            if tsql_into_vars:
                transpiled = _inject_into_assignments(transpiled, len(tsql_into_vars))
            query_tsql_expr = "N'" + transpiled.replace("'", "''") + "'"
        except SQLFragmentTranslationError:
            warnings.append(
                "Dynamic SQL string literal could not be fully transpiled; $1..$n placeholders were mapped to @p1..@pn."
            )
            if tsql_into_vars:
                bound_query = _inject_into_assignments(bound_query, len(tsql_into_vars))
            query_tsql_expr = "N'" + bound_query.replace("'", "''") + "'"
    else:
        query_tsql_expr = translate_expression(query_expr)
        if using_args:
            # Rewrite $1..$n in the dynamic SQL variable at runtime if needed via REPLACE chain.
            for idx in range(len(using_args), 0, -1):
                query_tsql_expr = f"REPLACE({query_tsql_expr}, '${idx}', '@p{idx}')"
        if tsql_into_vars:
            warnings.append(
                "EXECUTE ... INTO with a non-literal dynamic SQL expression requires verifying that the dynamic query assigns the OUTPUT variables."
            )

    if not param_defs and not out_defs:
        if literal_query is not None or re.fullmatch(r"@[A-Za-z_][\w$]*", query_tsql_expr):
            stmt = f"EXEC sp_executesql {query_tsql_expr}"
        else:
            stmt = f"EXEC({query_tsql_expr})"
    else:
        all_defs = ", ".join([*param_defs, *out_defs])
        all_bindings = ", ".join([*param_bindings, *out_bindings])
        if literal_query is not None or re.fullmatch(r"@[A-Za-z_][\w$]*", query_tsql_expr):
            stmt = f"EXEC sp_executesql {query_tsql_expr}, N'{all_defs}', {all_bindings}"
        else:
            stmt = (
                f"DECLARE @__dyn_sql NVARCHAR(MAX) = {query_tsql_expr};\n"
                f"EXEC sp_executesql @__dyn_sql, N'{all_defs}', {all_bindings}"
            )

    if strict:
        stmt += ";\nIF @@ROWCOUNT <> 1 THROW 50000, 'EXECUTE INTO STRICT expected exactly one row.', 1"

    return stmt, warnings


def _inject_into_assignments(select_sql: str, count: int) -> str:
    """Rewrite `SELECT expr1, expr2 FROM ...` into `SELECT @__out_1 = expr1, @__out_2 = expr2 FROM ...`."""
    import sqlglot
    from sqlglot import exp

    try:
        ast = sqlglot.parse_one(select_sql, read="tsql")
    except Exception:
        return select_sql
    if not isinstance(ast, exp.Select) or len(ast.expressions) != count:
        return select_sql
    assigned = []
    for idx, proj in enumerate(ast.expressions, start=1):
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        assigned.append(f"@__out_{idx} = {inner.sql(dialect='tsql')}")
    copied = ast.copy()
    copied.set(
        "expressions",
        [sqlglot.parse_one(f"SELECT {', '.join(assigned)}", read="tsql").expressions][0],
    )
    return copied.sql(dialect="tsql")
