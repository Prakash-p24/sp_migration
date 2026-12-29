"""Structural query AST rewrites for PostgreSQL constructs targeting MSSQL T-SQL."""

from __future__ import annotations

import re

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter


class QueryHandlerError(ValueError):
    """Raised when a PostgreSQL query construct cannot be safely lowered to T-SQL."""


def simplify_tsql_redundant_casts(sql: str) -> str:
    """Remove only casts that are provably redundant in rendered T-SQL."""
    nested_cast_pattern = re.compile(
        r"\bCAST\s*\(\s*(?P<inner>CAST\s*\((?P<value>[^()]*)\s+AS\s+"
        r"(?P<inner_type>[A-Za-z][A-Za-z0-9_]*(?:\s*\([^()]*\))?)\s*\))"
        r"\s+AS\s+(?P<outer_type>[A-Za-z][A-Za-z0-9_]*(?:\s*\([^()]*\))?)\s*\)",
        re.IGNORECASE,
    )

    def remove_same_type_cast(match: re.Match[str]) -> str:
        aliases = {"INTEGER": "INT", "DEC": "DECIMAL"}
        inner_type = re.sub(r"\s+", "", match.group("inner_type")).upper()
        outer_type = re.sub(r"\s+", "", match.group("outer_type")).upper()
        inner_type = aliases.get(inner_type, inner_type)
        outer_type = aliases.get(outer_type, outer_type)
        return match.group("inner") if inner_type == outer_type else match.group(0)

    previous = None
    while previous != sql:
        previous = sql
        sql = nested_cast_pattern.sub(remove_same_type_cast, sql)

    # Keep an explicit DATE cast, but remove a DATETIME2 cast wrapped around it.
    sql = re.sub(
        r"\bCAST\s*\(\s*(CAST\s*\([^()]*\s+AS\s+DATE\s*\))\s+AS\s+DATETIME2\s*\)",
        r"\1",
        sql,
        flags=re.IGNORECASE,
    )
    identifier = r"(?:\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_$]*)(?:\.(?:\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_$]*))*"
    return re.sub(
        rf"(\bDATEDIFF\s*\(\s*[A-Za-z_][A-Za-z0-9_]*\s*,\s*)"
        rf"CAST\s*\(\s*({identifier})\s+AS\s+DATETIME2\s*\)"
        rf"\s*,\s*CAST\s*\(\s*({identifier})\s+AS\s+DATETIME2\s*\)",
        r"\1\2, \3",
        sql,
        flags=re.IGNORECASE,
    )


def rewrite_configured_expression_patterns(expression, sqlglot, rules):
    """Replace PostgreSQL AST patterns using database-configured T-SQL templates."""
    if not isinstance(rules, list) or not rules:
        return expression

    exp = sqlglot.exp

    def unwrap(node):
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    def match(pattern, candidate, bindings: dict[str, object]) -> bool:
        pattern = unwrap(pattern)
        candidate = unwrap(candidate)
        if isinstance(pattern, exp.Column) and not pattern.table and pattern.name.startswith("__"):
            name = pattern.name
            previous = bindings.get(name)
            if previous is None:
                bindings[name] = candidate.copy()
                return True
            return previous.sql(dialect="postgres") == candidate.sql(dialect="postgres")
        if isinstance(pattern, exp.Expression):
            if type(pattern) is not type(candidate):
                return False
            for key, pattern_value in pattern.args.items():
                candidate_value = candidate.args.get(key)
                if isinstance(pattern_value, exp.Expression):
                    if not isinstance(candidate_value, exp.Expression):
                        return False
                    if not match(pattern_value, candidate_value, bindings):
                        return False
                elif isinstance(pattern_value, list):
                    if not isinstance(candidate_value, list) or len(pattern_value) != len(candidate_value):
                        return False
                    for pattern_item, candidate_item in zip(pattern_value, candidate_value):
                        if isinstance(pattern_item, exp.Expression):
                            if not isinstance(candidate_item, exp.Expression):
                                return False
                            if not match(pattern_item, candidate_item, bindings):
                                return False
                        elif pattern_item != candidate_item:
                            return False
                elif pattern_value != candidate_value:
                    if (
                        key == "this"
                        and isinstance(pattern, (exp.Anonymous, exp.Identifier, exp.Var))
                        and isinstance(pattern_value, str)
                        and isinstance(candidate_value, str)
                        and pattern_value.casefold() == candidate_value.casefold()
                    ):
                        continue
                    return False
            return True
        return pattern == candidate

    parsed_rules = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise QueryHandlerError("Configured expression rewrite rules must be objects.")
        source_pattern = rule.get("postgres_pattern")
        target_template = rule.get("mssql_template")
        if not isinstance(source_pattern, str) or not source_pattern.strip():
            raise QueryHandlerError("Configured expression rewrite requires postgres_pattern.")
        if not isinstance(target_template, str) or not target_template.strip():
            raise QueryHandlerError("Configured expression rewrite requires mssql_template.")
        try:
            parsed_rules.append(
                (
                    sqlglot.parse_one(source_pattern, read="postgres"),
                    sqlglot.parse_one(target_template, read="tsql"),
                )
            )
        except Exception as exc:
            raise QueryHandlerError(f"Invalid configured expression rewrite rule: {exc}") from exc

    def rewrite(node):
        for source_pattern, target_template in parsed_rules:
            bindings: dict[str, object] = {}
            if match(source_pattern, node, bindings):
                return target_template.transform(
                    lambda item: bindings[item.name].copy()
                    if isinstance(item, exp.Column) and item.name in bindings
                    else item,
                    copy=True,
                )
        return node

    return expression.transform(rewrite)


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


def rewrite_postgres_regex_operators(expression, sqlglot, function_handler_options=None):
    """Translate PostgreSQL regex operators through configured target capabilities."""
    exp = sqlglot.exp
    regexp_like = getattr(exp, "RegexpLike", None)
    regexp_ilike = getattr(exp, "RegexpILike", None)
    types = tuple(t for t in (regexp_like, regexp_ilike) if t is not None)
    if not types:
        return expression

    options = (function_handler_options or {}).get("REGEXP_INSTR", {})
    target_function = options.get("target_function")

    def rewrite(node):
        if not isinstance(node, types):
            return node
        if not isinstance(node.expression, exp.Literal) or not node.expression.is_string:
            raise QueryHandlerError(
                "PostgreSQL regex operators require a literal pattern for the configured T-SQL target."
            )
        if not isinstance(target_function, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_$]*", target_function.strip()
        ):
            raise QueryHandlerError(
                "PostgreSQL regex operators require a configured target_function in REGEXP_INSTR metadata."
            )

        from src.converters.postgres_to_mssql.function_handlers import (
            FunctionHandlerError,
            _regex_to_patindex,
        )

        case_insensitive = regexp_ilike is not None and isinstance(node, regexp_ilike)
        try:
            pattern = _regex_to_patindex(
                str(node.expression.this), options, case_insensitive=case_insensitive
            )
        except FunctionHandlerError as exc:
            raise QueryHandlerError(
                f"PostgreSQL regex operator cannot be translated by configured {target_function}: {exc}"
            ) from exc

        value = node.this.copy()
        pattern_node = exp.Literal.string(pattern)
        if case_insensitive:
            value = exp.Lower(this=value)
        return exp.GT(
            this=exp.Anonymous(
                this=target_function.strip(), expressions=[pattern_node, value]
            ),
            expression=exp.Literal.number(0),
        )

    return expression.transform(rewrite)


def rewrite_postgres_extract_and_datetime(
    expression,
    sqlglot,
    function_handler_options: dict[str, dict] | None = None,
    function_aliases: dict[str, str] | None = None,
):
    """Lower EXTRACT, CURRENT_DATE/TIME, and INTERVAL arithmetic to T-SQL."""
    exp = sqlglot.exp
    date_part_options = (function_handler_options or {}).get("DATE_PART", {})
    datepart_map = date_part_options.get("unit_map", {})
    interval_unit_map = date_part_options.get("interval_unit_map", {})
    special_unit_map = date_part_options.get("special_unit_map", {})
    month_end_rule = date_part_options.get("month_end_rewrite", {})
    expression = rewrite_configured_expression_patterns(
        expression,
        sqlglot,
        date_part_options.get("expression_patterns", []),
    )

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
                tokens = re.findall(r"([+-]?\s*\d+)\s+([A-Za-z]+)", str(value_node.this))
                if tokens:
                    result = []
                    for num, unit in tokens:
                        tsql_unit = interval_unit_map.get(unit.lower())
                        if tsql_unit is None:
                            raise QueryHandlerError(
                                f"No configured T-SQL interval mapping exists for unit {unit!r}."
                            )
                        result.append((tsql_unit, exp.Literal.number(int(num.replace(" ", "")))))
                    return result
                return None
            tsql_unit = interval_unit_map.get(unit_raw)
            if tsql_unit is None or value_node is None:
                if value_node is not None:
                    raise QueryHandlerError(
                        f"No configured T-SQL interval mapping exists for unit {unit_raw!r}."
                    )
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

    def configured_date_trunc(node, configured_name: str) -> bool:
        if not isinstance(node, exp.Anonymous):
            return False
        marker_name = str(node.this or "").upper()
        source_name = (function_aliases or {}).get(marker_name, marker_name)
        return source_name.strip().upper() == configured_name.strip().upper()

    def interval_adjustments(node, sign=1):
        """Collect constant interval adjustments around a configured truncation."""
        node = unwrap_paren(node)
        if isinstance(node, exp.Add):
            left = interval_adjustments(node.this, sign)
            right = interval_adjustments(node.expression, sign)
            if left is None or right is None:
                return None
            return left + right
        if isinstance(node, exp.Sub):
            left = interval_adjustments(node.this, sign)
            right = interval_adjustments(node.expression, -sign)
            if left is None or right is None:
                return None
            return left + right
        parts = extract_interval_parts(node)
        if parts is not None:
            adjustments = []
            for unit, amount in parts:
                amount = unwrap_paren(amount)
                amount_sign = 1
                if isinstance(amount, exp.Neg):
                    amount_sign = -1
                    amount = unwrap_paren(amount.this)
                if not isinstance(amount, exp.Literal) or amount.is_string:
                    return None
                try:
                    adjustments.append((unit.upper(), sign * amount_sign * int(amount.this)))
                except (TypeError, ValueError):
                    return None
            return adjustments
        if configured_date_trunc(node, str(month_end_rule.get("truncate_function", ""))):
            return []
        return None

    def find_truncation(node):
        node = unwrap_paren(node)
        if configured_date_trunc(node, str(month_end_rule.get("truncate_function", ""))):
            args = node.expressions
            if len(args) == 2:
                return node, args[1]
            return None
        if isinstance(node, (exp.Add, exp.Sub)):
            left = find_truncation(node.this)
            return left or find_truncation(node.expression)
        return None

    def remove_zero_interval_offsets(node):
        """Drop arithmetic identity terms such as date + (0 * INTERVAL ...)."""
        def simplify(item):
            if isinstance(item, exp.Mul):
                left, right = unwrap_paren(item.this), unwrap_paren(item.expression)
                if isinstance(left, exp.Literal) and not left.is_string and str(left.this) == "0":
                    if extract_interval_parts(right) is not None:
                        return exp.Literal.number(0)
                if isinstance(right, exp.Literal) and not right.is_string and str(right.this) == "0":
                    if extract_interval_parts(left) is not None:
                        return exp.Literal.number(0)
            if isinstance(item, exp.Add):
                right = unwrap_paren(item.expression)
                left = unwrap_paren(item.this)
                if isinstance(right, exp.Literal) and not right.is_string and str(right.this) == "0":
                    return item.this
                if isinstance(left, exp.Literal) and not left.is_string and str(left.this) == "0":
                    return item.expression
            return item
        simplified = node.transform(simplify, copy=True)
        return simplified.transform(simplify, copy=True)

    def rewrite_configured_month_end(root):
        if not isinstance(month_end_rule, dict) or month_end_rule.get("is_active") is not True:
            return root
        configured_unit = str(month_end_rule.get("truncate_unit", "")).lower()
        expected_adjustments = month_end_rule.get("interval_adjustments")
        target_name = str(month_end_rule.get("target_function", "")).strip()
        if not configured_unit or not isinstance(expected_adjustments, dict) or not target_name:
            return root
        expected = {str(unit).upper(): int(amount) for unit, amount in expected_adjustments.items()}

        for candidate in list(root.walk(bfs=True)):
            if not isinstance(candidate, (exp.Add, exp.Sub)):
                continue
            truncation = find_truncation(candidate)
            adjustments = interval_adjustments(candidate)
            if truncation is None or adjustments is None:
                continue
            trunc_node, date_node = truncation
            arguments = trunc_node.expressions
            if len(arguments) != 2:
                continue
            unit_arg = arguments[0]
            unit_value = str(getattr(unit_arg, "this", unit_arg) or "").strip("'\"").lower()
            totals: dict[str, int] = {}
            for unit, amount in adjustments:
                totals[unit] = totals.get(unit, 0) + amount
            actual = {unit: amount for unit, amount in totals.items() if amount}
            expected_active = {unit: amount for unit, amount in expected.items() if amount}
            if unit_value != configured_unit or actual != expected_active:
                continue
            replacement = exp.Anonymous(
                this=target_name,
                expressions=[remove_zero_interval_offsets(date_node)],
            )
            if candidate is root:
                root = replacement
            else:
                candidate.replace(replacement)
        return root

    expression = rewrite_configured_month_end(expression)

    def rewrite(node):
        if isinstance(node, exp.Extract):
            field = str(getattr(node.this, "this", node.this) or "").strip().lower()
            dt = node.expression.copy()
            special_template = special_unit_map.get(field)
            if special_template:
                # A special unit can provide templates for different AST shapes.
                # EXTRACT(EPOCH FROM timestamp) and EXTRACT(EPOCH FROM timestamp
                # difference) have different meanings, so use configured
                # templates instead of treating both inputs as timestamps.
                template_value = special_template
                interval_expression = unwrap_paren(dt)
                if isinstance(special_template, dict):
                    template_value = special_template.get("value")
                    if isinstance(interval_expression, exp.Sub):
                        template_value = special_template.get("subtraction", template_value)
                if not isinstance(template_value, str) or not template_value.strip():
                    raise QueryHandlerError(
                        f"EXTRACT field {field!r} has no usable configured T-SQL template."
                    )

                template = sqlglot.parse_one(template_value, read="tsql")
                substitutions = {"__dt": dt}
                if isinstance(interval_expression, exp.Sub):
                    substitutions.update(
                        {
                            "__start": interval_expression.expression,
                            "__end": interval_expression.this,
                        }
                    )
                return template.transform(
                    lambda child: substitutions[child.name].copy()
                    if isinstance(child, exp.Column) and child.name in substitutions
                    else child,
                    copy=True,
                )
            tsql_unit = datepart_map.get(field)
            if tsql_unit:
                return exp.Anonymous(
                    this="DATEPART",
                    expressions=[exp.Var(this=tsql_unit), dt],
                )
            raise QueryHandlerError(
                f"No configured T-SQL mapping exists for EXTRACT field {field!r}."
            )

        if isinstance(node, exp.CurrentDate):
            return sqlglot.parse_one("CAST(GETDATE() AS DATE)", read="tsql")
        if isinstance(node, exp.CurrentTime):
            return sqlglot.parse_one("CAST(GETDATE() AS TIME)", read="tsql")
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


def rewrite_boolean_case_comparisons(expression, sqlglot):
    """Collapse CASE 1/0 expressions compared to a Boolean integer into predicates."""
    exp = sqlglot.exp

    def numeric_literal(node, expected: str) -> bool:
        return (
            isinstance(node, exp.Literal)
            and not node.is_string
            and str(node.this) == expected
        )

    def boolean_case(node):
        if not isinstance(node, exp.Case):
            return None
        branches = node.args.get("ifs") or []
        default = node.args.get("default")
        if (
            len(branches) != 1
            or not isinstance(branches[0], exp.If)
            or not numeric_literal(branches[0].args.get("true"), "1")
            or not numeric_literal(default, "0")
        ):
            return None
        return branches[0].this

    def rewrite(node):
        if not isinstance(node, (exp.EQ, exp.NEQ)):
            return node

        for case_node, literal_node in (
            (node.this, node.expression),
            (node.expression, node.this),
        ):
            predicate = boolean_case(case_node)
            if predicate is None or not (
                numeric_literal(literal_node, "0")
                or numeric_literal(literal_node, "1")
            ):
                continue

            equals_true = isinstance(node, exp.EQ) == numeric_literal(
                literal_node, "1"
            )
            return (
                predicate.copy()
                if equals_true
                else exp.Not(this=predicate.copy())
            )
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

    def is_true(node):
        while isinstance(node, exp.Paren):
            node = node.this
        return isinstance(node, exp.Boolean) and bool(node.this)

    def inner_filter_alias(root):
        occupied = {
            (table.alias or table.name).casefold()
            for table in root.find_all(exp.Table)
        }
        occupied.update(
            cte.alias_or_name.casefold() for cte in root.find_all(exp.CTE)
        )
        index = 1
        alias = "__pg_lateral_filter"
        while alias.casefold() in occupied:
            alias = f"__pg_lateral_filter_{index}"
            index += 1
        return alias

    def rewrite(node):
        if not isinstance(node, exp.Join):
            return node
        if not isinstance(node.this, exp.Lateral):
            return node
        side = str(node.args.get("side") or "").upper()
        lateral = node.this
        subquery = lateral.this.copy() if lateral.this is not None else None
        if subquery is None:
            return node
        alias = lateral.args.get("alias")
        if isinstance(alias, exp.TableAlias):
            subquery.set("alias", alias.copy())

        on_condition = node.args.get("on")
        if on_condition is not None and not is_true(on_condition):
            if not isinstance(subquery, exp.Subquery) or not isinstance(
                subquery.this, exp.Query
            ):
                raise QueryHandlerError(
                    "A nontrivial JOIN LATERAL condition can only be preserved "
                    "for a PostgreSQL lateral subquery."
                )

            lateral_alias = alias.name if isinstance(alias, exp.TableAlias) else ""
            filter_alias = inner_filter_alias(expression)
            inner_relation = subquery.copy()
            inner_relation.set(
                "alias", exp.TableAlias(this=exp.to_identifier(filter_alias))
            )
            condition = on_condition.copy()
            if lateral_alias:
                def remap_lateral_alias(column):
                    if (
                        isinstance(column, exp.Column)
                        and (column.table or "").casefold()
                        == lateral_alias.casefold()
                    ):
                        copied = column.copy()
                        copied.set("table", exp.to_identifier(filter_alias))
                        return copied
                    return column

                condition = condition.transform(remap_lateral_alias, copy=True)
            filtered_query = exp.Select(
                expressions=[exp.Star()],
                **{
                    "from_": exp.From(this=inner_relation),
                    "where": exp.Where(this=condition),
                },
            )
            subquery = exp.Subquery(this=filtered_query)
            if isinstance(alias, exp.TableAlias):
                subquery.set("alias", alias.copy())

        apply_relation = exp.Lateral(
            this=subquery,
            cross_apply=side not in {"LEFT", "OUTER"},
        )
        return exp.Join(this=apply_relation)

    return expression.transform(rewrite)


def reject_data_modifying_ctes(expression, sqlglot):
    """Fail closed for data-modifying CTEs, which T-SQL cannot define as CTE queries."""
    exp = sqlglot.exp
    dml_types = (exp.Insert, exp.Update, exp.Delete, exp.Merge)
    for cte in expression.find_all(exp.CTE):
        if any(isinstance(node, dml_types) for node in cte.this.walk()):
            raise QueryHandlerError(
                "PostgreSQL data-modifying CTEs cannot be represented as T-SQL CTEs. "
                "Capture DML OUTPUT into a table variable and select from it explicitly."
            )
    return expression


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
            join = exp.Join(this=from_root.copy(), kind="INNER")
            where = expression.args.get("where")
            predicates = []
            if where is not None:
                def split_and(predicate):
                    if isinstance(predicate, exp.And):
                        return split_and(predicate.this) + split_and(predicate.expression)
                    return [predicate]

                source_names = set()
                for relation in [from_root, *[j.this for j in extra_joins if isinstance(j, exp.Join)]]:
                    if isinstance(relation, exp.Table):
                        source_names.add((relation.alias or relation.name).casefold())
                        source_names.add(relation.name.casefold())

                remaining = []
                for predicate in split_and(where.this):
                    referenced_tables = {
                        str(column.table).casefold()
                        for column in predicate.find_all(exp.Column)
                        if column.table
                    }
                    if target_ref_name.casefold() in referenced_tables and referenced_tables & source_names:
                        predicates.append(predicate.copy())
                    else:
                        remaining.append(predicate)

                if predicates:
                    on = predicates[0]
                    for predicate in predicates[1:]:
                        on = exp.And(this=on, expression=predicate)
                    join.set("on", on)
                    if remaining:
                        condition = remaining[0]
                        for predicate in remaining[1:]:
                            condition = exp.And(this=condition, expression=predicate)
                        expression.set("where", exp.Where(this=condition))
                    else:
                        expression.set("where", None)

            if not predicates:
                join.set("kind", "CROSS")
            target_in_from.append("joins", join)
            for j in extra_joins:
                target_in_from.append("joins", j.copy())
            expression.set("from_", exp.From(this=target_in_from))
            expression.set("joins", None)
    elif target_alias:
        expression.set("this", exp.Table(this=exp.to_identifier(target_alias)))
    return expression


def rewrite_postgres_joined_delete(expression, sqlglot):
    """Rewrite PostgreSQL DELETE USING into a T-SQL joined DELETE."""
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
    source_names = set()
    for src in using_list:
        if isinstance(src, exp.Table):
            source_names.add((src.alias or src.name).casefold())
            source_names.add(src.name.casefold())

    where = expression.args.get("where")
    join_predicates = []
    remaining = []
    if where is not None:
        def split_and(predicate):
            if isinstance(predicate, exp.And):
                return split_and(predicate.this) + split_and(predicate.expression)
            return [predicate]

        for predicate in split_and(where.this):
            referenced_tables = {
                str(column.table).casefold()
                for column in predicate.find_all(exp.Column)
                if column.table
            }
            if target_ref_name.casefold() in referenced_tables and referenced_tables & source_names:
                join_predicates.append(predicate.copy())
            else:
                remaining.append(predicate)

    for index, src in enumerate(using_list):
        join = exp.Join(this=src.copy(), kind="INNER" if index == 0 and join_predicates else "CROSS")
        if index == 0 and join_predicates:
            on = join_predicates[0]
            for predicate in join_predicates[1:]:
                on = exp.And(this=on, expression=predicate)
            join.set("on", on)
        target_in_from.append("joins", join)

    if join_predicates:
        if remaining:
            condition = remaining[0]
            for predicate in remaining[1:]:
                condition = exp.And(this=condition, expression=predicate)
            expression.set("where", exp.Where(this=condition))
        else:
            expression.set("where", None)

    expression.meta["pg_joined_delete"] = True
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


def rewrite_postgres_merge_returning(expression, sqlglot):
    """Rewrite PostgreSQL MERGE RETURNING to T-SQL MERGE OUTPUT."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Merge):
        return expression
    returning = expression.args.get("returning")
    if not isinstance(returning, exp.Returning):
        return expression

    target_alias = expression.this.alias
    output_exprs = []
    for item in returning.expressions:
        inner = item.this if isinstance(item, exp.Alias) else item
        if (
            isinstance(inner, exp.Anonymous)
            and inner.name.casefold() == "merge_action"
        ):
            rewritten = exp.Var(this="$action")
        elif isinstance(inner, exp.Column):
            rewritten = inner.copy()
            if (
                target_alias
                and (inner.table or "").casefold() == target_alias.casefold()
            ):
                rewritten.set(
                    "table", exp.to_identifier("INSERTED")
                )
            else:
                return expression
        else:
            return expression

        if isinstance(item, exp.Alias):
            rewritten = exp.alias_(rewritten, item.alias)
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
                copied.set("this", exp.to_identifier("#" + node.name, quoted=False))
                return copied
            if (
                node.name.startswith("#")
                and node.name[1:].casefold() in normalized
                and node.this.args.get("quoted")
            ):
                copied = node.copy()
                copied.set("this", exp.to_identifier(node.name, quoted=False))
                return copied
        if isinstance(node, exp.Column) and node.table and node.table.casefold() in normalized:
            if not node.table.startswith("#"):
                copied = node.copy()
                copied.set("table", exp.to_identifier("#" + node.table, quoted=False))
                return copied
        if (
            isinstance(node, exp.Column)
            and node.table.startswith("#")
            and node.table[1:].casefold() in normalized
            and node.args.get("table") is not None
            and node.args["table"].args.get("quoted")
        ):
            copied = node.copy()
            copied.set("table", exp.to_identifier(node.table, quoted=False))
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
        if node.meta.get("pg_mssql_mapped"):
            return node
        source_type = node.sql(dialect="postgres")
        target_type, found = datatype_converter.convert_with_status(source_type)
        if not found:
            return node
        mapped_type = exp.DataType.build(target_type, dialect="tsql")
        # SQLGlot canonicalizes some SQL Server spellings (for example INT to
        # INTEGER and DECIMAL to NUMERIC). Preserve the exact database-selected
        # target spelling while retaining parsed length/precision arguments.
        type_name = mapped_type.args.get("kind")
        if not type_name:
            type_token = mapped_type.args.get("this")
            type_name = getattr(type_token, "value", type_token)
        if type_name:
            mapped_type.set("this", exp.DataType.Type.USERDEFINED)
            mapped_type.set("kind", str(type_name))
        return mapped_type

    return expression.transform(rewrite)


def rewrite_redundant_same_type_casts(
    expression,
    sqlglot,
    *,
    function_result_types: dict[str, str] | None = None,
    variable_types: dict[str, str] | None = None,
):
    """Remove casts only when expression type metadata proves them redundant."""
    exp = sqlglot.exp
    function_result_types = {
        str(name).strip().upper().removesuffix("()"):
        str(data_type).strip().upper()
        for name, data_type in (function_result_types or {}).items()
        if name and data_type
    }
    variable_result_types = {
        str(name).strip().lstrip("@").strip('"').casefold():
        str(data_type).strip().upper()
        for name, data_type in (variable_types or {}).items()
        if name and data_type
    }

    def normalized_type(node) -> str | None:
        target = node.args.get("to") if isinstance(node, exp.Cast) else node
        if target is None:
            return None
        data_type = str(target.sql(dialect="tsql")).strip().upper()
        aliases = {"INTEGER": "INT", "INT4": "INT", "DEC": "DECIMAL"}
        return aliases.get(data_type, data_type)

    def inferred_type(node) -> str | None:
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.Cast):
            return normalized_type(node)
        if isinstance(node, exp.Column):
            return variable_result_types.get(node.name.strip().lstrip("@").strip('"').casefold())
        if isinstance(node, exp.Parameter):
            name = node.sql(dialect="tsql").strip().lstrip("@").strip('"')
            return variable_result_types.get(name.strip().lstrip("@").strip('"').casefold())
        if isinstance(node, exp.Func):
            name = (
                str(node.this).strip()
                if isinstance(node, exp.Anonymous)
                else str(node.sql_name() or "").strip()
            )
            return function_result_types.get(name.upper().removesuffix("()"))
        return None

    def cast_type_name(node) -> str | None:
        if not isinstance(node, exp.Cast):
            return None
        target = node.args.get("to")
        type_value = getattr(target, "this", None)
        name = getattr(type_value, "name", None) or str(type_value or "")
        return name.upper().removeprefix("TYPE.")

    def is_datediff(node) -> bool:
        if not isinstance(node, exp.Func):
            return False
        function_name = str(node.sql_name() or "").upper()
        if function_name == "DATEDIFF":
            return True
        return isinstance(node, exp.Anonymous) and str(node.this).upper() == "DATEDIFF"

    def rewrite(node):
        if is_datediff(node):
            # SQL Server DATEDIFF accepts DATE directly; SQLGlot may add a
            # DATETIME2 wrapper while rendering its arguments. Preserve the
            # inner DATE cast, which carries the source query's day semantics.
            for key, value in list(node.args.items()):
                if (
                    isinstance(value, exp.Cast)
                    and cast_type_name(value) == "DATETIME2"
                    and isinstance(value.this, exp.Cast)
                    and cast_type_name(value.this) == "DATE"
                ):
                    node.set(key, value.this.copy())
            return node

        if not isinstance(node, exp.Cast):
            return node
        source_type = inferred_type(node.this)
        target_type = normalized_type(node)
        if source_type and target_type:
            source_type = source_type.upper()
            aliases = {"INTEGER": "INT", "INT4": "INT", "DEC": "DECIMAL"}
            source_type = aliases.get(source_type, source_type)
            if source_type == target_type:
                return node.this
        if (
            isinstance(node.this, exp.Cast)
            and node.args.get("to") == node.this.args.get("to")
        ):
            return node.this
        return node

    current = expression
    while True:
        previous_sql = current.sql(dialect="tsql")
        current = current.transform(rewrite, copy=True)
        if current.sql(dialect="tsql") == previous_sql:
            break
    return current


def rewrite_configured_constructor_components(expression, sqlglot, handler_options):
    """Use database-configured scalar functions for constructor components."""
    exp = sqlglot.exp
    date_part_options = (handler_options or {}).get("DATE_PART", {})
    rules = date_part_options.get("constructor_component_rewrites", [])
    result_functions = date_part_options.get("result_functions", {})
    if not isinstance(rules, list) or not rules:
        return expression

    def function_name(node):
        if isinstance(node, exp.Anonymous):
            return str(node.this or "").strip().upper().removesuffix("()")
        if isinstance(node, exp.Func):
            return str(node.sql_name() or "").strip().upper().removesuffix("()")
        return ""

    def part_call(node):
        if isinstance(node, exp.Extract):
            field = str(getattr(node.this, "this", node.this) or "").strip().upper()
            return field, node.expression
        if function_name(node) == "DATEPART" and node.expressions and len(node.expressions) == 2:
            field = str(getattr(node.expressions[0], "this", node.expressions[0]) or "").strip().upper()
            return field, node.expressions[1]
        return None

    def is_redundant_part_cast(node):
        if not isinstance(node, exp.Cast):
            return False
        details = part_call(node.this)
        if details is None or not isinstance(result_functions, dict):
            return False
        part_node = node.this
        function = "EXTRACT" if isinstance(part_node, exp.Extract) else "DATEPART"
        result_type = result_functions.get(function)
        if not isinstance(result_type, str):
            return False
        cast_type = str(node.args.get("to").sql(dialect="tsql")).strip().upper()
        aliases = {"INTEGER": "INT", "INT4": "INT"}
        return aliases.get(cast_type, cast_type) == aliases.get(
            result_type.strip().upper(), result_type.strip().upper()
        )

    def rewrite(node):
        if not isinstance(node, exp.Func):
            return node
        for rule in rules:
            if not isinstance(rule, dict) or function_name(node) != str(
                rule.get("constructor", "")
            ).strip().upper():
                continue
            positions = rule.get("component_positions")
            function_map = rule.get("function_map")
            if not isinstance(positions, dict) or not isinstance(function_map, dict):
                continue
            args = list(node.expressions or [])
            for raw_position, required_part in positions.items():
                try:
                    position = int(raw_position)
                except (TypeError, ValueError):
                    continue
                if position < 0 or position >= len(args):
                    continue
                component = args[position]
                while is_redundant_part_cast(component):
                    component = component.this
                details = part_call(component)
                if details is None:
                    continue
                actual_part, date_expression = details
                target_function = function_map.get(actual_part)
                if actual_part != str(required_part).strip().upper() or not target_function:
                    continue
                args[position] = exp.Anonymous(
                    this=str(target_function),
                    expressions=[date_expression.copy()],
                )
            rewritten = node.copy()
            rewritten.set("expressions", args)
            return rewritten
        return node

    return expression.transform(rewrite, copy=True)



def rewrite_postgres_at_time_zone(
    expression, sqlglot, rules
):
    """Apply database-configured PostgreSQL AT TIME ZONE transformations."""
    if not rules:
        return expression
    exp = sqlglot.exp
    configured = []
    for rule in rules.values():
        metadata = rule.get("metadata", {}) if isinstance(rule, dict) else {}
        if isinstance(metadata, dict) and isinstance(metadata.get("transformations"), list):
            configured.extend(metadata["transformations"])
    if not configured:
        return expression

    def lower(node):
        if type(node).__name__ not in {"AtTimeZone", "AtTimezone"}:
            return node
        zone = node.args.get("zone")
        if zone is None:
            raise QueryHandlerError("AT TIME ZONE has no parsed zone operand.")
        zone_kind = (
            "INTERVAL"
            if any(type(child).__name__ == "Interval" for child in zone.walk())
            else "NAMED_ZONE"
        )
        transformations = [
            item for item in configured
            if isinstance(item, dict)
            and str(item.get("zone_expression_type", "")).upper() == zone_kind
        ]
        if not transformations:
            raise QueryHandlerError(
                f"AT TIME ZONE zone expression type {zone_kind} has no active database transformation rule."
            )
        target_function = next(
            (item.get("target_function") for item in transformations if item.get("target_function")),
            None,
        )
        if str(target_function or "").upper() == "TODATETIMEOFFSET":
            offset = _configured_interval_offset_minutes(zone, transformations, exp)
            if offset is None:
                raise QueryHandlerError(
                    "The configured fixed-offset rule cannot normalize this interval expression to SQL Server offset minutes."
                )
            template = next(
                (item.get("mssql_template") for item in transformations
                 if item.get("target_function") == target_function and item.get("mssql_template")),
                None,
            )
            if not template:
                raise QueryHandlerError(
                    "The configured fixed-offset rule has no MSSQL expression template."
                )
            target = sqlglot.parse_one(template, read="tsql")
            bindings = {
                "__VALUE": node.this.copy(),
                "__OFFSET_MINUTES": offset,
            }
            return target.transform(
                lambda child: bindings.get(child.name.upper(), child)
                if isinstance(child, exp.Column) else child,
                copy=True,
            )
        return node

    return expression.transform(lower)


def _configured_interval_offset_minutes(zone, transformations, exp):
    """Build an offset-minute expression using units declared by the mapping row."""
    interval = next(
        (child for child in zone.walk() if type(child).__name__ == "Interval"), None
    )
    if interval is None:
        return None
    rule = next(
        (item for item in transformations
         if str(item.get("target_function", "")).upper() == "TODATETIMEOFFSET"),
        {},
    )
    multipliers = {
        str(unit).upper(): value
        for unit, value in rule.get("interval_unit_multipliers", {}).items()
    }
    raw_unit = interval.args.get("unit")
    unit_name = str(getattr(raw_unit, "this", raw_unit) or "").strip("'\" ").upper()
    raw_value = interval.args.get("this")
    literal_value = str(getattr(raw_value, "this", raw_value) or "").strip("'\" ")
    embedded = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s+([A-Za-z_]+)\s*", literal_value)
    if embedded:
        unit_name = unit_name or embedded.group(2).upper()
        quantity = float(embedded.group(1))
    else:
        try:
            quantity = float(literal_value)
        except (TypeError, ValueError):
            return None
    multiplier = multipliers.get(unit_name)
    if multiplier is None:
        return None
    scale = quantity * float(multiplier)
    interval_nodes = list(interval.walk())
    multiply = next(
        (child for child in zone.walk()
         if type(child).__name__ in {"Mul", "Multiply"}
         and any(desc is interval for desc in child.walk())),
        None,
    )
    scalar = None
    if multiply is not None:
        left, right = multiply.args.get("this"), multiply.args.get("expression")
        scalar = right if any(desc in interval_nodes for desc in left.walk()) else left
    if scalar is None:
        return exp.Literal.number(str(int(scale)) if scale.is_integer() else str(scale))
    scalar = scalar.copy()
    if scale == 1:
        return scalar
    factor = str(int(scale)) if scale.is_integer() else str(scale)
    return exp.Mul(this=scalar, expression=exp.Literal.number(factor))


def rewrite_postgres_safe_cast_cases(
    expression,
    sqlglot,
    datatype_converter: PostgreSQLDataTypeConverter,
    function_handler_options: dict[str, dict] | None = None,
    function_aliases: dict[str, str] | None = None,
):
    """Simplify configured `CASE WHEN <validator>(expr, type) THEN CAST(expr AS type) ELSE NULL END`."""
    if not isinstance(function_handler_options, dict) or not function_handler_options:
        return expression
    exp = sqlglot.exp

    active_rules = []
    for fn_name, opts in function_handler_options.items():
        if not isinstance(opts, dict):
            continue
        rule = opts.get("safe_cast_case_rewrite")
        if not isinstance(rule, dict) or not rule.get("is_active"):
            continue
        target_template = rule.get("target_template")
        if (
            not isinstance(target_template, str)
            or "{type}" not in target_template
            or "{value}" not in target_template
        ):
            raise QueryHandlerError(
                f"{fn_name} safe_cast_case_rewrite requires target_template containing {{type}} and {{value}}."
            )
        type_indexes = opts.get("type_argument_indexes") or [1]
        try:
            type_index = int(type_indexes[0])
        except (TypeError, ValueError, IndexError) as exc:
            raise QueryHandlerError(
                f"{fn_name} safe_cast_case_rewrite requires a valid type_argument_indexes entry."
            ) from exc
        active_rules.append({
            "function_name": str(fn_name).strip().upper().removesuffix("()"),
            "type_index": type_index,
            "target_template": target_template,
            "unwrap_text_types": {
                str(item).strip().upper()
                for item in rule.get("unwrap_text_types", [])
                if item
            },
            "require_else_null": bool(rule.get("require_else_null", True)),
            "regex_validation_styles": rule.get("regex_validation_styles", []),
            "style_target_template": rule.get("style_target_template"),
            "json_types": {
                str(item).strip().upper()
                for item in opts.get("json_types", ["JSON", "JSONB"])
                if item
            },
        })

    if not active_rules:
        return expression

    aliases = {
        str(marker).upper(): str(source).strip().upper().removesuffix("()")
        for marker, source in (function_aliases or {}).items()
    }
    type_aliases = {"INTEGER": "INT", "INT4": "INT", "DEC": "DECIMAL"}

    def unwrap_parens(node):
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    def unwrap_condition(node):
        node = unwrap_parens(node)
        if isinstance(node, (exp.Is, exp.EQ)):
            for fn_side, bool_side in (
                (node.this, node.expression),
                (node.expression, node.this),
            ):
                b = unwrap_parens(bool_side)
                if isinstance(b, exp.Boolean) and bool(b.this):
                    return unwrap_parens(fn_side)
        return node

    def split_and(node):
        node = unwrap_parens(node)
        if isinstance(node, exp.And):
            return split_and(node.this) + split_and(node.expression)
        return [node]

    def unwrap_text_cast(node, text_types: set[str]):
        current = unwrap_parens(node)
        while isinstance(current, exp.Cast) and text_types:
            to_node = current.args.get("to")
            base = (
                re.split(r"\s*\(", to_node.sql(dialect="postgres").strip().upper(), maxsplit=1)[0].strip()
                if to_node is not None
                else ""
            )
            if base in text_types:
                current = unwrap_parens(current.this)
                continue
            break
        return current

    def canonical_type(value: str) -> str:
        norm = re.sub(r"\s+", " ", str(value).strip().upper())
        return type_aliases.get(norm, norm)

    def rewrite(node):
        if not isinstance(node, exp.Case) or node.this is not None:
            return node
        ifs = node.args.get("ifs") or []
        if len(ifs) != 1 or not isinstance(ifs[0], exp.If):
            return node

        condition_parts = split_and(ifs[0].this)
        if not 1 <= len(condition_parts) <= 2:
            return node
        cond_call = None
        regex_guard = None
        for condition_part in condition_parts:
            candidate = unwrap_condition(condition_part)
            if isinstance(candidate, exp.Anonymous):
                candidate_name = aliases.get(
                    str(candidate.this).upper(),
                    str(candidate.this).strip().upper().removesuffix("()"),
                )
                if any(item["function_name"] == candidate_name for item in active_rules):
                    if cond_call is not None:
                        return node
                    cond_call = candidate
                    continue
            regexp_like = getattr(exp, "RegexpLike", None)
            regexp_ilike = getattr(exp, "RegexpILike", None)
            if (regexp_like and isinstance(candidate, regexp_like)) or (
                regexp_ilike and isinstance(candidate, regexp_ilike)
            ):
                regex_guard = candidate
                continue
            return node
        if cond_call is None or (len(condition_parts) == 2) != (regex_guard is not None):
            return node

        if not isinstance(cond_call, exp.Anonymous):
            return node
        called_name = aliases.get(
            str(cond_call.this).upper(),
            str(cond_call.this).strip().upper().removesuffix("()"),
        )
        rule = next(
            (item for item in active_rules if item["function_name"] == called_name),
            None,
        )
        if rule is None:
            return node

        if rule["require_else_null"]:
            default_node = unwrap_parens(node.args.get("default"))
            if default_node is not None and not isinstance(default_node, exp.Null):
                return node

        args = list(cond_call.expressions or [])
        type_index = rule["type_index"]
        if len(args) != 2 or type_index not in {0, 1}:
            return node
        type_arg = unwrap_parens(args[type_index])
        value_arg = args[1 - type_index]
        if not isinstance(type_arg, exp.Literal) or not type_arg.is_string:
            return node

        raw_val_type = str(type_arg.this).strip().upper()
        if raw_val_type in rule["json_types"]:
            return node

        then_node = unwrap_parens(ifs[0].args.get("true"))
        if not isinstance(then_node, exp.Cast):
            return node
        then_type_node = then_node.args.get("to")
        if then_type_node is None:
            return node

        raw_then_type = then_type_node.sql(dialect="postgres")
        mapped_val_type, val_found = datatype_converter.convert_with_status(raw_val_type)
        mapped_then_type, then_found = datatype_converter.convert_with_status(raw_then_type)
        if not val_found or not then_found:
            return node
        if canonical_type(mapped_val_type) != canonical_type(mapped_then_type):
            val_has_args = "(" in mapped_val_type
            val_base = canonical_type(mapped_val_type.split("(", 1)[0])
            then_base = canonical_type(mapped_then_type.split("(", 1)[0])
            if val_has_args or val_base != then_base:
                return node

        unwrapped_val = unwrap_text_cast(value_arg, rule["unwrap_text_types"])
        unwrapped_then = unwrap_text_cast(then_node.this, rule["unwrap_text_types"])
        if unwrapped_val.sql(dialect="postgres") != unwrapped_then.sql(dialect="postgres"):
            return node

        template = rule["target_template"]
        if regex_guard is not None:
            if (
                not isinstance(regex_guard.expression, exp.Literal)
                or not regex_guard.expression.is_string
            ):
                return node
            if unwrap_text_cast(regex_guard.this, rule["unwrap_text_types"]).sql(
                dialect="postgres"
            ) != unwrapped_val.sql(dialect="postgres"):
                return node
            pattern_text = str(regex_guard.expression.this)
            style_rule = next(
                (
                    item
                    for item in rule["regex_validation_styles"]
                    if isinstance(item, dict)
                    and str(item.get("type", "")).strip().upper() == raw_val_type
                    and item.get("pattern") == pattern_text
                ),
                None,
            )
            if style_rule is None or not isinstance(style_rule.get("style"), int):
                return node
            style_template = rule["style_target_template"]
            if not isinstance(style_template, str) or "{style}" not in style_template:
                raise QueryHandlerError(
                    f"{rule['function_name']} style_target_template must contain {{style}}."
                )
            template = style_template
            style = style_rule["style"]
        else:
            style = None
        template_sql = template.format(
            type=mapped_then_type, value="__val", style=style
        )
        parsed = sqlglot.parse_one(template_sql, read="tsql")
        base_type_name = mapped_then_type.split("(", 1)[0].strip()
        for dt_node in parsed.find_all(exp.DataType):
            dt_node.set("this", exp.DataType.Type.USERDEFINED)
            dt_node.set("kind", base_type_name)
            dt_node.meta["pg_mssql_mapped"] = True
        return parsed.transform(
            lambda item: unwrapped_then.copy()
            if isinstance(item, exp.Column) and item.name == "__val"
            else item,
            copy=True,
        )

    return expression.transform(rewrite)


def apply_postgres_query_handlers(
    expression,
    sqlglot,
    datatype_converter: PostgreSQLDataTypeConverter,
    temp_table_names: set[str] | None = None,
    function_handler_options: dict[str, dict] | None = None,
    function_aliases: dict[str, str] | None = None,
    time_zone_rules: dict[str, dict] | None = None,
):
    """Run all structural PostgreSQL-to-MSSQL query AST rewrites in safe order."""
    expression = rewrite_postgres_on_conflict(expression, sqlglot)
    expression = rewrite_postgres_joined_update(expression, sqlglot)
    expression = rewrite_postgres_joined_delete(expression, sqlglot)
    expression = rewrite_postgres_merge_returning(expression, sqlglot)
    expression = rewrite_postgres_returning(expression, sqlglot)
    expression = rewrite_postgres_lateral_joins(expression, sqlglot)
    expression = rewrite_postgres_join_using(expression, sqlglot)
    expression = rewrite_postgres_ilike(expression, sqlglot)
    # Collapse configured validation + cast CASE expressions while the source
    # regex guard is still represented as a regex AST node.
    expression = rewrite_postgres_safe_cast_cases(
        expression,
        sqlglot,
        datatype_converter,
        function_handler_options,
        function_aliases,
    )
    expression = rewrite_postgres_regex_operators(
        expression, sqlglot, function_handler_options
    )
    expression = rewrite_postgres_at_time_zone(
        expression, sqlglot, time_zone_rules
    )
    expression = rewrite_postgres_extract_and_datetime(
        expression, sqlglot, function_handler_options, function_aliases
    )
    expression = rewrite_boolean_case_comparisons(expression, sqlglot)
    expression = rewrite_postgres_substring(expression, sqlglot)
    expression = rewrite_postgres_null_ordering(expression, sqlglot)
    if temp_table_names:
        expression = rewrite_postgres_temp_tables(expression, sqlglot, temp_table_names)
    expression = rewrite_postgres_datatype_nodes(expression, sqlglot, datatype_converter)
    expression = reject_data_modifying_ctes(expression, sqlglot)
    return expression
