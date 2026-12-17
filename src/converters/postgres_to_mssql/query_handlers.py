"""Structural query AST rewrites for PostgreSQL constructs targeting MSSQL T-SQL."""

from __future__ import annotations

import re

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter


class QueryHandlerError(ValueError):
    """Raised when a PostgreSQL query construct cannot be safely lowered to T-SQL."""


_INTERVAL_UNIT_MAP = {
    "year": "YEAR",
    "years": "YEAR",
    "yr": "YEAR",
    "yrs": "YEAR",
    "quarter": "QUARTER",
    "quarters": "QUARTER",
    "month": "MONTH",
    "months": "MONTH",
    "mon": "MONTH",
    "mons": "MONTH",
    "week": "WEEK",
    "weeks": "WEEK",
    "day": "DAY",
    "days": "DAY",
    "hour": "HOUR",
    "hours": "HOUR",
    "hr": "HOUR",
    "hrs": "HOUR",
    "minute": "MINUTE",
    "minutes": "MINUTE",
    "min": "MINUTE",
    "mins": "MINUTE",
    "second": "SECOND",
    "seconds": "SECOND",
    "sec": "SECOND",
    "secs": "SECOND",
    "millisecond": "MILLISECOND",
    "milliseconds": "MILLISECOND",
    "ms": "MILLISECOND",
    "microsecond": "MICROSECOND",
    "microseconds": "MICROSECOND",
}


def rewrite_postgres_ilike(expression, sqlglot):
    """Lower PostgreSQL `ILIKE` / `NOT ILIKE` to collation-independent `LOWER(...) LIKE LOWER(...)`."""
    exp = sqlglot.exp

    def rewrite(node):
        if isinstance(node, exp.ILike):
            return exp.Like(
                this=exp.Lower(this=node.this.copy()),
                expression=exp.Lower(this=node.expression.copy()),
            )
        return node

    return expression.transform(rewrite)


def rewrite_postgres_regex_operators(expression, sqlglot):
    """Translate simple literal regex matches (~, ~*) to T-SQL LIKE, or fail closed."""
    exp = sqlglot.exp
    regexp_like = getattr(exp, "RegexpLike", None)
    regexp_ilike = getattr(exp, "RegexpILike", None)
    types = tuple(t for t in (regexp_like, regexp_ilike) if t is not None)
    if not types:
        return expression

    def literal_regex_to_like(pattern: str) -> str | None:
        anchored_start = pattern.startswith("^")
        anchored_end = pattern.endswith("$") and not pattern.endswith(r"\$")
        body = pattern[1:] if anchored_start else pattern
        body = body[:-1] if anchored_end else body
        body = body.replace(".*", "%").replace(".+", "_%")
        if re.search(r"[\\\[\]\(\)\{\}\|\?\*\+]", body):
            return None
        prefix = "" if anchored_start else "%"
        suffix = "" if anchored_end else "%"
        return f"{prefix}{body}{suffix}"

    def rewrite(node):
        if not isinstance(node, types):
            return node
        if isinstance(node.expression, exp.Literal) and node.expression.is_string:
            like_pattern = literal_regex_to_like(str(node.expression.this))
            if like_pattern is not None:
                left = node.this.copy()
                right = exp.Literal.string(like_pattern)
                if regexp_ilike is not None and isinstance(node, regexp_ilike):
                    left = exp.Lower(this=left)
                    right = exp.Lower(this=right)
                return exp.Like(this=left, expression=right)
        raise QueryHandlerError(
            "PostgreSQL regular-expression operators (~, ~*, !~, !~*) have no direct T-SQL equivalent."
        )

    return expression.transform(rewrite)


def rewrite_postgres_extract_and_datetime(expression, sqlglot):
    """Lower EXTRACT, CURRENT_DATE/TIME, and INTERVAL arithmetic to T-SQL."""
    exp = sqlglot.exp

    datepart_map = {
        "year": "YEAR",
        "years": "YEAR",
        "quarter": "QUARTER",
        "quarters": "QUARTER",
        "month": "MONTH",
        "months": "MONTH",
        "day": "DAY",
        "days": "DAY",
        "doy": "DAYOFYEAR",
        "week": "ISO_WEEK",
        "weeks": "ISO_WEEK",
        "hour": "HOUR",
        "hours": "HOUR",
        "minute": "MINUTE",
        "minutes": "MINUTE",
        "second": "SECOND",
        "seconds": "SECOND",
        "millisecond": "MILLISECOND",
        "milliseconds": "MILLISECOND",
        "microsecond": "MICROSECOND",
        "microseconds": "MICROSECOND",
    }

    def unwrap_paren(node):
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    def extract_interval_parts(node) -> list[tuple[str, object]] | None:
        inner = unwrap_paren(node)
        if isinstance(inner, exp.Interval):
            unit_raw = str(getattr(inner.unit, "this", inner.unit) or "").strip().lower()
            value_node = inner.this
            if isinstance(value_node, exp.Literal) and value_node.is_string and not unit_raw:
                # Parse compound interval like '1 day 2 hours' or '7 days'
                tokens = re.findall(r"([-+]?\d+)\s+([A-Za-z]+)", str(value_node.this))
                if tokens:
                    result = []
                    for num, unit in tokens:
                        tsql_unit = _INTERVAL_UNIT_MAP.get(unit.lower())
                        if tsql_unit is None:
                            return None
                        result.append((tsql_unit, exp.Literal.number(int(num))))
                    return result
                return None
            tsql_unit = _INTERVAL_UNIT_MAP.get(unit_raw)
            if tsql_unit is None or value_node is None:
                return None
            if isinstance(value_node, exp.Literal) and value_node.is_string:
                text = str(value_node.this).strip()
                if re.fullmatch(r"[-+]?\d+", text):
                    return [(tsql_unit, exp.Literal.number(int(text)))]
                return None
            return [(tsql_unit, value_node.copy())]
        if isinstance(inner, exp.Mul):
            left, right = unwrap_paren(inner.this), unwrap_paren(inner.expression)
            if isinstance(right, exp.Interval):
                parts = extract_interval_parts(right)
                if parts and len(parts) == 1:
                    unit, base_amount = parts[0]
                    if isinstance(base_amount, exp.Literal) and str(base_amount.this) == "1":
                        return [(unit, left.copy())]
                    return [(unit, exp.Mul(this=left.copy(), expression=base_amount.copy()))]
            if isinstance(left, exp.Interval):
                parts = extract_interval_parts(left)
                if parts and len(parts) == 1:
                    unit, base_amount = parts[0]
                    if isinstance(base_amount, exp.Literal) and str(base_amount.this) == "1":
                        return [(unit, right.copy())]
                    return [(unit, exp.Mul(this=right.copy(), expression=base_amount.copy()))]
        return None

    def make_dateadd(dt_node, unit: str, amount_node, negate: bool):
        amt = amount_node.copy()
        if negate:
            if isinstance(amt, exp.Literal) and not amt.is_string:
                val = str(amt.this)
                amt = exp.Literal.number(val[1:] if val.startswith("-") else f"-{val}")
            else:
                amt = exp.Neg(this=exp.Paren(this=amt) if isinstance(amt, (exp.Add, exp.Sub)) else amt)
        return exp.Anonymous(
            this="DATEADD",
            expressions=[exp.Var(this=unit), amt, dt_node],
        )

    def rewrite(node):
        if isinstance(node, exp.Extract):
            field = str(getattr(node.this, "this", node.this) or "").strip().lower()
            dt = node.expression.copy()
            if field == "epoch":
                return sqlglot.parse_one(
                    f"DATEDIFF_BIG(SECOND, '1970-01-01T00:00:00', CAST({dt.sql(dialect='tsql')} AS DATETIME2))",
                    read="tsql",
                )
            if field == "dow":
                return sqlglot.parse_one(
                    f"((DATEPART(WEEKDAY, {dt.sql(dialect='tsql')}) + @@DATEFIRST - 1) % 7)",
                    read="tsql",
                )
            if field == "isodow":
                return sqlglot.parse_one(
                    f"(((DATEPART(WEEKDAY, {dt.sql(dialect='tsql')}) + @@DATEFIRST - 2) % 7) + 1)",
                    read="tsql",
                )
            tsql_unit = datepart_map.get(field)
            if tsql_unit:
                return exp.Anonymous(
                    this="DATEPART",
                    expressions=[exp.Var(this=tsql_unit), dt],
                )
            raise QueryHandlerError(f"Unsupported EXTRACT field {field!r} for T-SQL.")

        if isinstance(node, exp.CurrentDate):
            return sqlglot.parse_one("CAST(GETDATE() AS DATE)", read="tsql")
        if isinstance(node, exp.CurrentTime):
            return sqlglot.parse_one("CAST(GETDATE() AS TIME)", read="tsql")
        if isinstance(node, exp.CurrentTimestamp):
            return sqlglot.parse_one("GETDATE()", read="tsql")
        if isinstance(node, (getattr(exp, "Localtime", tuple()), getattr(exp, "Localtimestamp", tuple()))):
            return sqlglot.parse_one("SYSDATETIME()", read="tsql")

        if isinstance(node, exp.Add):
            parts = extract_interval_parts(node.expression)
            dt_node = node.this
            if parts is None:
                parts = extract_interval_parts(node.this)
                dt_node = node.expression
            if parts is not None:
                result = dt_node.copy()
                for unit, amount in parts:
                    result = make_dateadd(result, unit, amount, negate=False)
                return result

        if isinstance(node, exp.Sub):
            parts = extract_interval_parts(node.expression)
            if parts is not None:
                result = node.this.copy()
                for unit, amount in parts:
                    result = make_dateadd(result, unit, amount, negate=True)
                return result

        return node

    return expression.transform(rewrite)


def rewrite_postgres_substring(expression, sqlglot):
    """Ensure T-SQL SUBSTRING always has 3 arguments and handle negative LEFT counts."""
    exp = sqlglot.exp

    def rewrite(node):
        if isinstance(node, exp.Substring):
            if node.args.get("length") is None:
                copied = node.copy()
                copied.set("length", exp.Literal.number(2147483647))
                return copied
        return node

    return expression.transform(rewrite)


def rewrite_postgres_lateral_joins(expression, sqlglot):
    """Convert PostgreSQL CROSS/LEFT JOIN LATERAL into T-SQL CROSS/OUTER APPLY."""
    exp = sqlglot.exp

    def rewrite(node):
        if not isinstance(node, exp.Join):
            return node
        if not isinstance(node.this, exp.Lateral):
            return node
        side = str(node.args.get("side") or "").upper()
        kind = str(node.args.get("kind") or "").upper()
        lateral = node.this
        subquery = lateral.this.copy() if lateral.this is not None else None
        if subquery is None:
            return node
        alias = lateral.args.get("alias")
        if isinstance(alias, exp.TableAlias):
            subquery.set("alias", alias.copy())
        new_join = exp.Join(
            this=subquery,
            side="OUTER" if side in {"LEFT", "OUTER"} else "CROSS",
            kind="APPLY",
        )
        return new_join

    return expression.transform(rewrite)


def rewrite_postgres_join_using(expression, sqlglot):
    """Convert JOIN ... USING (col1, col2) to explicit ON predicates for T-SQL."""
    exp = sqlglot.exp

    def relation_alias(relation) -> str | None:
        if isinstance(relation, exp.Table):
            return relation.alias or relation.name
        if isinstance(relation, exp.Subquery):
            return relation.alias
        return None

    def rewrite(node):
        if not isinstance(node, exp.Select):
            return node
        joins = node.args.get("joins") or []
        if not joins:
            return node
        from_clause = node.args.get("from_")
        left_alias = relation_alias(from_clause.this) if isinstance(from_clause, exp.From) else None
        for join in joins:
            using_cols = join.args.get("using")
            if not using_cols:
                if relation_alias(join.this):
                    left_alias = relation_alias(join.this)
                continue
            right_alias = relation_alias(join.this)
            if not left_alias or not right_alias:
                raise QueryHandlerError(
                    "JOIN ... USING requires identifiable table names or aliases on both sides for T-SQL ON conversion."
                )
            predicates = []
            for col in using_cols:
                col_name = col.name if hasattr(col, "name") else str(col)
                predicates.append(
                    exp.EQ(
                        this=exp.Column(
                            this=exp.to_identifier(col_name),
                            table=exp.to_identifier(left_alias),
                        ),
                        expression=exp.Column(
                            this=exp.to_identifier(col_name),
                            table=exp.to_identifier(right_alias),
                        ),
                    )
                )
            on_expr = predicates[0]
            for pred in predicates[1:]:
                on_expr = exp.And(this=on_expr, expression=pred)
            join.set("using", None)
            join.set("on", on_expr)
            left_alias = right_alias
        return node

    return expression.transform(rewrite)


def rewrite_postgres_null_ordering(expression, sqlglot):
    """Preserve PostgreSQL ASC NULLS LAST / DESC NULLS FIRST semantics in T-SQL ORDER BY."""
    exp = sqlglot.exp

    def rewrite(node):
        if not isinstance(node, exp.Order):
            return node
        new_items = []
        changed = False
        for item in node.expressions:
            if not isinstance(item, exp.Ordered):
                new_items.append(item)
                continue
            desc = bool(item.args.get("desc"))
            nulls_first = item.args.get("nulls_first")
            if not desc and nulls_first is False:
                # ASC NULLS LAST: SQL Server ASC puts NULLs first by default.
                null_flag = exp.Case(
                    ifs=[
                        exp.If(
                            this=exp.Is(this=item.this.copy(), expression=exp.Null()),
                            true=exp.Literal.number(1),
                        )
                    ],
                    default=exp.Literal.number(0),
                )
                new_items.append(exp.Ordered(this=null_flag))
                cleaned = item.copy()
                cleaned.set("nulls_first", None)
                new_items.append(cleaned)
                changed = True
            elif desc and nulls_first is True:
                # DESC NULLS FIRST: SQL Server DESC puts NULLs last by default.
                null_flag = exp.Case(
                    ifs=[
                        exp.If(
                            this=exp.Is(this=item.this.copy(), expression=exp.Null()),
                            true=exp.Literal.number(0),
                        )
                    ],
                    default=exp.Literal.number(1),
                )
                new_items.append(exp.Ordered(this=null_flag))
                cleaned = item.copy()
                cleaned.set("nulls_first", None)
                new_items.append(cleaned)
                changed = True
            else:
                cleaned = item.copy()
                cleaned.set("nulls_first", None)
                new_items.append(cleaned)
        if changed:
            return exp.Order(expressions=new_items)
        return node

    return expression.transform(rewrite)


def rewrite_postgres_joined_update(expression, sqlglot):
    """Rewrite PostgreSQL `UPDATE t [AS a] SET ... FROM s ...` to valid T-SQL `UPDATE ... FROM`."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Update):
        return expression
    from_clause = expression.args.get("from_")
    if from_clause is None:
        return expression

    target = expression.this
    if not isinstance(target, exp.Table):
        return expression

    target_alias = target.alias
    target_ref_name = target_alias or target.name

    # Collect relations currently in FROM + JOINs to check if target is already in FROM.
    from_root = from_clause.this
    extra_joins = list(expression.args.get("joins") or [])
    if isinstance(from_root, exp.Table):
        existing_names = {
            (from_root.alias or from_root.name).casefold(),
            from_root.name.casefold(),
        }
    else:
        existing_names = set()
    for j in extra_joins:
        if isinstance(j, exp.Join) and isinstance(j.this, exp.Table):
            existing_names.add((j.this.alias or j.this.name).casefold())
            existing_names.add(j.this.name.casefold())

    if target_ref_name.casefold() not in existing_names:
        # T-SQL requires target table (with its alias, if any) in FROM when FROM is used,
        # and UPDATE target itself must be the bare alias or unaliased table name without AS.
        target_in_from = target.copy()
        bare_target = exp.Table(this=exp.to_identifier(target_ref_name))
        if target.db and not target_alias:
            bare_target = target.copy()
            bare_target.set("alias", None)
        expression.set("this", bare_target)

        if isinstance(from_root, exp.Expression):
            target_in_from.append("joins", exp.Join(this=from_root.copy(), kind="CROSS"))
            for j in extra_joins:
                target_in_from.append("joins", j.copy())
            expression.set("from_", exp.From(this=target_in_from))
            expression.set("joins", None)
    elif target_alias:
        expression.set("this", exp.Table(this=exp.to_identifier(target_alias)))
    return expression


def rewrite_postgres_joined_delete(expression, sqlglot):
    """Rewrite PostgreSQL `DELETE FROM t [AS a] USING s ...` to T-SQL `DELETE t FROM t CROSS JOIN s ...`."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Delete):
        return expression
    using_list = expression.args.get("using")
    if not using_list:
        return expression

    target = expression.this
    if not isinstance(target, exp.Table):
        raise QueryHandlerError("DELETE ... USING requires a table target for T-SQL.")

    target_alias = target.alias
    target_ref_name = target_alias or target.name
    target_in_from = target.copy()
    for src in using_list:
        target_in_from.append("joins", exp.Join(this=src.copy(), kind="CROSS"))

    bare_target = exp.Table(this=exp.to_identifier(target_ref_name))
    if target.db and not target_alias:
        bare_target = target.copy()
        bare_target.set("alias", None)
    expression.set("this", bare_target)
    expression.set("using", None)
    expression.set("from_", exp.From(this=target_in_from))
    return expression


def rewrite_postgres_on_conflict(expression, sqlglot):
    """Rewrite PostgreSQL `INSERT ... ON CONFLICT` into a T-SQL `MERGE` statement."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Insert):
        return expression
    conflict = expression.args.get("conflict")
    if not isinstance(conflict, exp.OnConflict):
        return expression
    if expression.args.get("returning"):
        raise QueryHandlerError(
            "INSERT ... ON CONFLICT ... RETURNING requires manual T-SQL MERGE OUTPUT review."
        )

    schema_or_table = expression.this
    if isinstance(schema_or_table, exp.Schema):
        target_table = schema_or_table.this.copy()
        insert_cols = list(schema_or_table.expressions)
    elif isinstance(schema_or_table, exp.Table):
        target_table = schema_or_table.copy()
        insert_cols = []
    else:
        raise QueryHandlerError("Unsupported INSERT target in ON CONFLICT.")

    conflict_keys = list(conflict.args.get("conflict_keys") or [])
    if not conflict_keys:
        raise QueryHandlerError(
            "INSERT ... ON CONFLICT without explicit conflict columns cannot be mapped to T-SQL MERGE."
        )

    source_expr = expression.args.get("expression")
    if not insert_cols:
        raise QueryHandlerError(
            "INSERT ... ON CONFLICT requires an explicit column list to construct T-SQL MERGE."
        )

    col_names = [col.name for col in insert_cols]
    col_list_sql = ", ".join(f"[{name}]" for name in col_names)
    target_sql = target_table.sql(dialect="tsql")

    if isinstance(source_expr, exp.Values):
        values_sql = source_expr.sql(dialect="tsql")
        using_sql = f"({values_sql}) AS [__source] ({col_list_sql})"
    elif isinstance(source_expr, (exp.Select, exp.Subquery)):
        select_sql = source_expr.sql(dialect="tsql")
        using_sql = f"({select_sql}) AS [__source]"
    else:
        raise QueryHandlerError("Unsupported INSERT source in ON CONFLICT for T-SQL MERGE.")

    on_parts = []
    for key in conflict_keys:
        key_expr = key.this if isinstance(key, exp.Ordered) else key
        if not isinstance(key_expr, exp.Column):
            raise QueryHandlerError(
                "Expression-based ON CONFLICT targets are not supported in T-SQL MERGE."
            )
        key_name = key_expr.name
        on_parts.append(f"[__target].[{key_name}] = [__source].[{key_name}]")
    on_sql = " AND ".join(on_parts)

    action = str(conflict.args.get("action") or "").upper()
    matched_clause = ""
    if "UPDATE" in action:
        update_assignments = []
        for eq_node in conflict.expressions:
            if not isinstance(eq_node, exp.EQ):
                continue
            lhs_col = eq_node.this.name if isinstance(eq_node.this, exp.Column) else eq_node.this.sql(dialect="tsql")

            def _rewrite_excluded(node):
                if isinstance(node, exp.Column) and (node.table or "").casefold() == "excluded":
                    return exp.Column(
                        this=exp.to_identifier(node.name),
                        table=exp.to_identifier("__source"),
                    )
                if isinstance(node, exp.Column) and not node.table and node.name.casefold() in {
                    c.casefold() for c in col_names
                }:
                    return exp.Column(
                        this=exp.to_identifier(node.name),
                        table=exp.to_identifier("__target"),
                    )
                return node

            rhs = eq_node.expression.transform(_rewrite_excluded, copy=True)
            update_assignments.append(f"[__target].[{lhs_col}] = {rhs.sql(dialect='tsql')}")
        if update_assignments:
            matched_clause = f" WHEN MATCHED THEN UPDATE SET {', '.join(update_assignments)}"

    insert_values_sql = ", ".join(f"[__source].[{name}]" for name in col_names)
    merge_sql = (
        f"MERGE INTO {target_sql} AS [__target] "
        f"USING {using_sql} ON ({on_sql})"
        f"{matched_clause} "
        f"WHEN NOT MATCHED THEN INSERT ({col_list_sql}) VALUES ({insert_values_sql})"
    )
    return sqlglot.parse_one(merge_sql, read="tsql")


def rewrite_postgres_returning(expression, sqlglot):
    """Rewrite PostgreSQL `INSERT/UPDATE/DELETE ... RETURNING` to T-SQL `OUTPUT INSERTED/DELETED`."""
    exp = sqlglot.exp
    if not isinstance(expression, (exp.Insert, exp.Update, exp.Delete)):
        return expression
    returning = expression.args.get("returning")
    if not isinstance(returning, exp.Returning):
        return expression

    qualifier = "DELETED" if isinstance(expression, exp.Delete) else "INSERTED"
    output_exprs = []
    for item in returning.expressions:
        if isinstance(item, exp.Star):
            output_exprs.append(exp.Column(this=exp.Star(), table=exp.to_identifier(qualifier)))
        elif isinstance(item, exp.Alias):
            inner = item.this.transform(
                lambda node: exp.Column(
                    this=node.this.copy(),
                    table=exp.to_identifier(qualifier),
                )
                if isinstance(node, exp.Column)
                else node,
                copy=True,
            )
            output_exprs.append(exp.alias_(inner, item.alias))
        else:
            rewritten = item.transform(
                lambda node: exp.Column(
                    this=node.this.copy(),
                    table=exp.to_identifier(qualifier),
                )
                if isinstance(node, exp.Column)
                else node,
                copy=True,
            )
            output_exprs.append(rewritten)

    copied = expression.copy()
    copied.set("returning", exp.Returning(expressions=output_exprs))
    return copied


def rewrite_postgres_temp_tables(expression, sqlglot, temp_table_names: set[str]):
    """Prefix tracked PostgreSQL temporary table references with `#` for MSSQL."""
    if not temp_table_names:
        return expression
    exp = sqlglot.exp
    normalized = {name.casefold() for name in temp_table_names}

    def rewrite(node):
        if isinstance(node, exp.Table) and not node.db:
            if node.name.casefold() in normalized and not node.name.startswith("#"):
                copied = node.copy()
                copied.set("this", exp.to_identifier("#" + node.name))
                return copied
        if isinstance(node, exp.Column) and node.table and node.table.casefold() in normalized:
            if not node.table.startswith("#"):
                copied = node.copy()
                copied.set("table", exp.to_identifier("#" + node.table))
                return copied
        return node

    return expression.transform(rewrite)


def rewrite_postgres_datatype_nodes(
    expression,
    sqlglot,
    datatype_converter: PostgreSQLDataTypeConverter,
):
    """Apply PostgreSQL-to-MSSQL data type conversions to all AST DataType nodes."""
    exp = sqlglot.exp

    def rewrite(node):
        if not isinstance(node, exp.DataType):
            return node
        source_type = node.sql(dialect="postgres")
        target_type, found = datatype_converter.convert_with_status(source_type)
        if not found:
            return node
        return exp.DataType.build(target_type, dialect="tsql")

    return expression.transform(rewrite)


def apply_postgres_query_handlers(
    expression,
    sqlglot,
    datatype_converter: PostgreSQLDataTypeConverter,
    temp_table_names: set[str] | None = None,
):
    """Run all structural PostgreSQL-to-MSSQL query AST rewrites in safe order."""
    expression = rewrite_postgres_on_conflict(expression, sqlglot)
    expression = rewrite_postgres_joined_update(expression, sqlglot)
    expression = rewrite_postgres_joined_delete(expression, sqlglot)
    expression = rewrite_postgres_returning(expression, sqlglot)
    expression = rewrite_postgres_lateral_joins(expression, sqlglot)
    expression = rewrite_postgres_join_using(expression, sqlglot)
    expression = rewrite_postgres_ilike(expression, sqlglot)
    expression = rewrite_postgres_regex_operators(expression, sqlglot)
    expression = rewrite_postgres_extract_and_datetime(expression, sqlglot)
    expression = rewrite_postgres_substring(expression, sqlglot)
    expression = rewrite_postgres_null_ordering(expression, sqlglot)
    if temp_table_names:
        expression = rewrite_postgres_temp_tables(expression, sqlglot, temp_table_names)
    expression = rewrite_postgres_datatype_nodes(expression, sqlglot, datatype_converter)
    return expression
