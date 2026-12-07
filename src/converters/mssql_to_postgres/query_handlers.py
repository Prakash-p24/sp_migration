"""Structural query rewrites for SQL Server constructs parsed by SQLGlot."""

from __future__ import annotations


class QueryHandlerError(ValueError):
    """A structural SQL handler cannot safely lower a query construct."""


def apply_mssql_query_handlers(expression, sqlglot, handler_names=None):
    """Dispatch relational PIVOT/UNPIVOT nodes to registered structural handlers."""
    exp = sqlglot.exp
    handlers = {
        "PIVOT": "pivot_handler",
        "UNPIVOT": "unpivot_handler",
    }
    handlers.update(
        {
            str(construct).strip().upper(): str(handler).strip()
            for construct, handler in (handler_names or {}).items()
            if handler
        }
    )

    def rewrite(node):
        if not isinstance(node, (exp.Table, exp.Subquery)):
            return node
        pivots = node.args.get("pivots") or []
        if not pivots:
            return node

        relation = node.copy()
        relation.set("pivots", None)
        for pivot in pivots:
            construct = "UNPIVOT" if pivot.args.get("unpivot") else "PIVOT"
            handler_name = handlers.get(construct)
            handler = _QUERY_HANDLER_REGISTRY.get(handler_name.casefold()) if handler_name else None
            if handler is None:
                raise QueryHandlerError(
                    f"No structural query handler is registered for {construct} "
                    f"(configured handler: {handler_name or 'none'})."
                )
            relation = handler(relation, pivot, exp)
        return relation

    return expression.transform(rewrite)


def _pivot_handler(source_relation, pivot, exp):
    if pivot.args.get("unpivot"):
        _fail("pivot_handler received an UNPIVOT node.")
    fields = pivot.args.get("fields") or []
    aggregates = pivot.args.get("expressions") or []
    if len(fields) != 1 or not isinstance(fields[0], exp.In):
        _fail("expected one PIVOT key with a static IN (...) list.")
    values = fields[0].expressions or []
    if not values or any(isinstance(value, exp.PivotAny) for value in values):
        _fail("dynamic PIVOT values cannot define fixed PostgreSQL output columns.")
    if fields[0].args.get("field"):
        _fail("the PIVOT IN list must be statically enumerated.")
    if len(aggregates) != 1:
        _fail("SQL Server PIVOT must contain exactly one aggregate expression.")

    aggregate = aggregates[0]
    if isinstance(aggregate, exp.Alias):
        aggregate = aggregate.this
    if not isinstance(aggregate, exp.AggFunc) or aggregate.this is None:
        _fail("the PIVOT expression is not a supported aggregate function.")

    source_alias_id = _relation_alias_identifier(source_relation, exp)
    projections = _derived_select_projections(source_relation, exp, "PIVOT")
    pivot_key = fields[0].this
    if not isinstance(pivot_key, exp.Column):
        _fail("the PIVOT key must be a projected column reference.")
    key_name = pivot_key.name.casefold()
    aggregate_columns = {
        column.name.casefold()
        for column in aggregate.find_all(exp.Column)
        if not column.is_star
    }
    group_outputs = [
        item
        for item in projections
        if item[0] not in aggregate_columns and item[0] != key_name
    ]

    key_ref = pivot_key.copy()
    if not key_ref.table and source_alias_id is not None:
        key_ref.set("table", source_alias_id.copy())

    group_refs = []
    select_items = []
    for _, output_identifier in group_outputs:
        source_column = exp.Column(
            this=output_identifier.copy(),
            table=source_alias_id.copy() if source_alias_id is not None else None,
        )
        group_refs.append(source_column.copy())
        select_items.append(source_column)

    for value in values:
        raw_value = value.this if isinstance(value, exp.PivotAlias) else value
        explicit_alias = value.args.get("alias") if isinstance(value, exp.PivotAlias) else None
        if isinstance(raw_value, exp.Column):
            category_value = exp.Literal.string(raw_value.name)
            label = raw_value.name
            quote_label = bool(raw_value.this.args.get("quoted"))
        elif isinstance(raw_value, exp.Literal):
            category_value = raw_value.copy()
            label = raw_value.this
            quote_label = raw_value.is_string
        else:
            _fail("PIVOT values must be literals or bracketed category identifiers.")

        if explicit_alias is not None:
            label = getattr(explicit_alias, "name", "") or str(
                getattr(explicit_alias, "this", explicit_alias)
            )
            quote_label = bool(getattr(explicit_alias, "args", {}).get("quoted"))

        predicate = exp.EQ(this=key_ref.copy(), expression=category_value)
        aggregate_case = exp.Case(
            ifs=[exp.If(this=predicate, true=aggregate.this.copy())]
        )
        conditional_aggregate = aggregate.copy()
        conditional_aggregate.set("this", aggregate_case)
        if isinstance(aggregate, exp.Count) and isinstance(aggregate.this, exp.Star):
            conditional_aggregate = aggregate.copy()
            conditional_aggregate.set(
                "this",
                exp.Case(
                    ifs=[
                        exp.If(this=predicate.copy(), true=exp.Literal.number(1))
                    ]
                ),
            )

        select_items.append(
            exp.Alias(
                this=conditional_aggregate,
                alias=exp.to_identifier(label, quoted=quote_label),
            )
        )

    select = exp.Select(expressions=select_items).from_(source_relation.copy())
    if group_refs:
        select.set("group", exp.Group(expressions=group_refs))
    result_alias = pivot.args.get("alias") or source_relation.args.get("alias")
    if result_alias is None:
        _fail("the PIVOT result must have an alias for outer references.")
    return exp.Subquery(this=select, alias=result_alias.copy())


def _unpivot_handler(source_relation, pivot, exp):
    if not pivot.args.get("unpivot"):
        _fail("unpivot_handler received a PIVOT node.")
    fields = pivot.args.get("fields") or []
    output_names = pivot.args.get("expressions") or []
    if len(fields) != 1 or not isinstance(fields[0], exp.In):
        _fail("expected one UNPIVOT key with a static IN (...) list.")
    if len(output_names) != 1:
        _fail("expected one UNPIVOT value column.")
    input_values = fields[0].expressions or []
    if not input_values or any(isinstance(value, exp.PivotAny) for value in input_values):
        _fail("UNPIVOT columns must be statically enumerated.")
    if fields[0].args.get("field"):
        _fail("the UNPIVOT IN list must be statically enumerated.")

    key_identifier = _output_identifier(fields[0].this, exp)
    value_identifier = _output_identifier(output_names[0], exp)
    unpivot_column_names = {
        _output_identifier(value, exp).name.casefold() for value in input_values
    }
    source_alias_id = _relation_alias_identifier(source_relation, exp)
    projections = _derived_select_projections(source_relation, exp, "UNPIVOT")
    passthrough = [
        identifier
        for name, identifier in projections
        if name not in unpivot_column_names
    ]

    value_rows = []
    for input_value in input_values:
        input_identifier = _output_identifier(input_value, exp)
        source_column = exp.Column(
            this=input_identifier.copy(),
            table=source_alias_id.copy() if source_alias_id is not None else None,
        )
        value_rows.append(
            exp.Tuple(
                expressions=[
                    exp.Literal.string(input_identifier.name),
                    source_column,
                ]
            )
        )

    value_alias = pivot.args.get("alias")
    value_alias_id = getattr(value_alias, "this", None)
    if value_alias_id is None:
        _fail("the UNPIVOT result must have an alias for outer references.")
    lateral_alias = exp.TableAlias(
        this=exp.to_identifier(f"{value_alias_id.name}_values"),
        columns=[key_identifier.copy(), value_identifier.copy()],
    )
    lateral_values = exp.Lateral(
        this=exp.Values(expressions=value_rows),
        alias=lateral_alias,
    )

    select_items = [
        exp.Column(
            this=identifier.copy(),
            table=source_alias_id.copy() if source_alias_id is not None else None,
        )
        for identifier in passthrough
    ]
    key_ref = exp.Column(this=key_identifier.copy(), table=lateral_alias.this.copy())
    value_ref = exp.Column(this=value_identifier.copy(), table=lateral_alias.this.copy())
    select_items.extend([key_ref.copy(), value_ref.copy()])
    select = exp.Select(expressions=select_items).from_(source_relation.copy())
    select.set("joins", [exp.Join(this=lateral_values, kind="CROSS")])
    select.set(
        "where",
        exp.Where(
            this=exp.Not(
                this=exp.Is(this=value_ref, expression=exp.Null())
            )
        ),
    )
    return exp.Subquery(this=select, alias=value_alias.copy())


def _derived_select_projections(source_relation, exp, construct):
    source_select = (
        source_relation.this if isinstance(source_relation, exp.Subquery) else None
    )
    if not isinstance(source_select, exp.Select):
        _fail(
            f"implicit grouping/pass-through columns for {construct} require an "
            "explicit derived-table SELECT; a base table needs column metadata."
        )
    projections = source_select.expressions
    if not projections or any(
        isinstance(projection, exp.Star)
        or (isinstance(projection, exp.Column) and projection.is_star)
        for projection in projections
    ):
        _fail(f"the {construct} input SELECT must list columns explicitly (no SELECT *).")

    result = []
    for projection in projections:
        output_name = projection.alias_or_name
        if not output_name:
            _fail(f"each {construct} input expression needs a resolvable output name.")
        identifier = projection.args.get("alias")
        if identifier is None and isinstance(projection, exp.Column):
            identifier = projection.this
        if not isinstance(identifier, exp.Identifier):
            identifier = exp.to_identifier(output_name)
        result.append((output_name.casefold(), identifier))
    return result


def _relation_alias_identifier(relation, exp):
    alias = relation.args.get("alias")
    identifier = getattr(alias, "this", None)
    return identifier if isinstance(identifier, exp.Identifier) else None


def _output_identifier(value, exp):
    if isinstance(value, exp.Column):
        return value.this.copy()
    if isinstance(value, exp.Identifier):
        return value.copy()
    _fail("an UNPIVOT key/value name was not parsed as an identifier.")


def _fail(reason):
    raise QueryHandlerError(f"Cannot safely lower SQL Server PIVOT/UNPIVOT: {reason}")


_QUERY_HANDLER_REGISTRY = {
    "pivot_handler": _pivot_handler,
    "unpivot_handler": _unpivot_handler,
}

REGISTERED_QUERY_HANDLERS = frozenset(_QUERY_HANDLER_REGISTRY)
