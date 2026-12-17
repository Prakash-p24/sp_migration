"""Rewrite PostgreSQL JSON/JSONB operators and table functions into MSSQL T-SQL."""

from __future__ import annotations

import re

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter


def _parse_pg_brace_path(raw: str) -> str | None:
    text = raw.strip()
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        if not inner:
            return "$"
        parts = [part.strip().strip('"') for part in inner.split(",")]
        segments = []
        for part in parts:
            if part.isdigit():
                segments.append(f"[{part}]")
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
                segments.append(f".{part}")
            else:
                segments.append(f'."{part.replace(chr(34), chr(92) + chr(34))}"')
        return "$" + "".join(segments)
    if text.startswith("$"):
        return text
    return None


def _collect_json_path(node, exp) -> tuple[object, list[str], bool] | None:
    """Flatten chained `->` / `->>` JSON extraction nodes into (root, path_parts, is_scalar)."""
    json_extract = getattr(exp, "JSONExtract", None)
    json_extract_scalar = getattr(exp, "JSONExtractScalar", None)
    if json_extract is None and json_extract_scalar is None:
        return None
    if not isinstance(node, tuple(t for t in (json_extract, json_extract_scalar) if t)):
        return None

    is_scalar = json_extract_scalar is not None and isinstance(node, json_extract_scalar)
    parts: list[str] = []
    current = node
    while isinstance(current, tuple(t for t in (json_extract, json_extract_scalar) if t)):
        path_node = current.expression
        if isinstance(path_node, exp.JSONPath):
            local_parts = []
            for item in path_node.expressions:
                if isinstance(item, exp.JSONPathRoot):
                    continue
                if isinstance(item, exp.JSONPathKey):
                    key = str(item.this)
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                        local_parts.append(f".{key}")
                    else:
                        local_parts.append(f'."{key}"')
                elif isinstance(item, exp.JSONPathSubscript):
                    local_parts.append(f"[{item.this}]")
                else:
                    return None
            parts = local_parts + parts
        elif isinstance(path_node, exp.Literal):
            if path_node.is_string:
                key = str(path_node.this)
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                    parts.insert(0, f".{key}")
                else:
                    parts.insert(0, f'."{key}"')
            else:
                parts.insert(0, f"[{path_node.this}]")
        else:
            return None
        current = current.this
    return current, parts, is_scalar


def rewrite_postgres_json_expressions(expression, sqlglot):
    """Translate PostgreSQL JSON operators (`->`, `->>`, `#>`, `#>>`, `#-`) to T-SQL."""
    exp = sqlglot.exp

    def rewrite(node):
        flattened = _collect_json_path(node, exp)
        if flattened is not None:
            root, parts, is_scalar = flattened
            json_path = "$" + "".join(parts)
            fn_name = "JSON_VALUE" if is_scalar else "JSON_QUERY"
            return exp.Anonymous(
                this=fn_name,
                expressions=[root.copy(), exp.Literal.string(json_path)],
            )

        jsonb_extract = getattr(exp, "JSONBExtract", None)
        jsonb_extract_scalar = getattr(exp, "JSONBExtractScalar", None)
        if jsonb_extract and isinstance(node, jsonb_extract):
            if isinstance(node.expression, exp.Literal) and node.expression.is_string:
                path = _parse_pg_brace_path(str(node.expression.this))
                if path:
                    return exp.Anonymous(
                        this="JSON_QUERY",
                        expressions=[node.this.copy(), exp.Literal.string(path)],
                    )
        if jsonb_extract_scalar and isinstance(node, jsonb_extract_scalar):
            if isinstance(node.expression, exp.Literal) and node.expression.is_string:
                path = _parse_pg_brace_path(str(node.expression.this))
                if path:
                    return exp.Anonymous(
                        this="JSON_VALUE",
                        expressions=[node.this.copy(), exp.Literal.string(path)],
                    )

        jsonb_delete = getattr(exp, "JSONBDeleteAtPath", None)
        if jsonb_delete and isinstance(node, jsonb_delete):
            if isinstance(node.expression, exp.Literal) and node.expression.is_string:
                path = _parse_pg_brace_path(str(node.expression.this))
                if path:
                    return exp.Anonymous(
                        this="JSON_MODIFY",
                        expressions=[node.this.copy(), exp.Literal.string(path), exp.Null()],
                    )
        return node

    return expression.transform(rewrite)


def rewrite_postgres_json_table_functions(
    expression,
    sqlglot,
    datatype_converter: PostgreSQLDataTypeConverter | None = None,
):
    """Rewrite PostgreSQL JSONB_TO_RECORDSET / JSONB_ARRAY_ELEMENTS into T-SQL OPENJSON."""
    exp = sqlglot.exp
    converter = datatype_converter or PostgreSQLDataTypeConverter()

    def rewrite_table(node):
        if not isinstance(node, exp.Table):
            return node
        inner = node.this
        if not isinstance(inner, exp.Anonymous):
            return node
        fn_name = str(inner.this or "").strip().upper()
        if fn_name in {
            "JSONB_TO_RECORDSET",
            "JSON_TO_RECORDSET",
            "JSONB_TO_RECORD",
            "JSON_TO_RECORD",
        }:
            if len(inner.expressions) != 1:
                return node
            alias = node.args.get("alias")
            columns = alias.args.get("columns") if isinstance(alias, exp.TableAlias) else None
            with_defs = []
            for col in columns or []:
                if isinstance(col, exp.ColumnDef):
                    col_name = col.name
                    raw_type = col.kind.sql(dialect="postgres") if col.kind else "TEXT"
                    mapped_type, found = converter.convert_with_status(raw_type)
                    target_type = mapped_type if found else "NVARCHAR(MAX)"
                    with_defs.append(f"[{col_name}] {target_type}")
            alias_sql = f" AS [{alias.name}]" if isinstance(alias, exp.TableAlias) and alias.name else ""
            input_sql = inner.expressions[0].sql(dialect="tsql")
            with_clause = f" WITH ({', '.join(with_defs)})" if with_defs else ""
            return sqlglot.parse_one(
                f"SELECT * FROM OPENJSON({input_sql}){with_clause}{alias_sql}",
                read="tsql",
            ).args["from_"].this

        if fn_name in {
            "JSONB_ARRAY_ELEMENTS",
            "JSON_ARRAY_ELEMENTS",
            "JSONB_ARRAY_ELEMENTS_TEXT",
            "JSON_ARRAY_ELEMENTS_TEXT",
        }:
            if len(inner.expressions) != 1:
                return node
            alias = node.args.get("alias")
            alias_name = alias.name if isinstance(alias, exp.TableAlias) and alias.name else "j"
            input_sql = inner.expressions[0].sql(dialect="tsql")
            return sqlglot.parse_one(
                f"SELECT * FROM OPENJSON({input_sql}) AS [{alias_name}]",
                read="tsql",
            ).args["from_"].this

        return node

    return expression.transform(rewrite_table)
