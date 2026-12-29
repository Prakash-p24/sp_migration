"""Structural query rewrites for SQL Server constructs parsed by SQLGlot."""

from __future__ import annotations

import re

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter


class QueryHandlerError(ValueError):
    """A structural SQL handler cannot safely lower a query construct."""


def _extract_joined_sources(expression, source_key, exp):
    """Read the joined source tree and its table relations from a DML AST."""
    join_nodes = list(expression.args.get("joins") or [])
    from_node = expression.args.get(source_key)
    if isinstance(from_node, exp.From):
        join_nodes.extend(from_node.args.get("joins") or [])
        root = from_node.this
    elif isinstance(from_node, list):
        root = from_node[0] if from_node else None
        join_nodes.extend(from_node[1:])
    else:
        root = from_node

    # Some DML ASTs wrap a relation in From even when it appears in a list
    # field such as Delete.using.
    if isinstance(root, exp.From):
        join_nodes.extend(root.args.get("joins") or [])
        root = root.this

    if isinstance(root, exp.Table):
        join_nodes.extend(root.args.get("joins") or [])
    sources = [root]
    sources.extend(
        join.this if isinstance(join, exp.Join) else join
        for join in join_nodes
    )
    joins = [join for join in join_nodes if isinstance(join, exp.Join)]
    return from_node, root, sources, joins, join_nodes


def _matching_dml_target(target, sources, exp):
    """Match a DML target name/alias to one table source, rejecting ambiguity."""
    if not isinstance(target, exp.Table):
        return None
    target_name = target.name.casefold()
    target_alias = target.alias.casefold() if target.alias else ""
    matches = []
    for source in sources:
        if not isinstance(source, exp.Table):
            continue
        source_alias = source.alias.casefold() if source.alias else ""
        if target_alias and target_alias == source_alias:
            matches.append(source)
        elif target_name and target_name in {source.name.casefold(), source_alias}:
            matches.append(source)
        elif target_alias and target_alias == source.name.casefold():
            matches.append(source)
    return matches[0] if len(matches) == 1 else None


def rewrite_mssql_joined_update(expression, sqlglot):
    """Lower SQL Server UPDATE ... FROM ... JOIN while retaining join semantics."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Update):
        return expression

    _, root, sources, joins, _ = _extract_joined_sources(expression, "from_", exp)
    if not joins:
        return expression
    if any(not isinstance(source, exp.Table) for source in sources):
        raise QueryHandlerError(
            "Cannot safely translate joined UPDATE with non-table FROM sources."
        )

    target_source = _matching_dml_target(expression.this, sources, exp)
    if target_source is None:
        raise QueryHandlerError(
            "Cannot identify the target table in the SQL Server joined UPDATE."
        )

    where = expression.args.get("where")
    on_conditions = [join.args.get("on") for join in joins if join.args.get("on")]

    # INNER JOINs can use PostgreSQL's direct UPDATE ... FROM form. RIGHT
    # JOINs are equivalent for UPDATE targets on the left: right-only rows have
    # no target row to update. Keep the real target and move join predicates to
    # WHERE, avoiding a duplicate target scan and physical-row identity checks.
    if all(
        str(join.args.get("side") or "").upper() in {"", "INNER", "RIGHT"}
        and str(join.args.get("kind") or "").upper() != "CROSS"
        for join in joins
    ):
        from_sources = [source.copy() for source in sources if source is not target_source]
        if from_sources:
            for source in from_sources:
                source.set("joins", None)
            for source in from_sources[1:]:
                from_sources[0].append(
                    "joins", exp.Join(this=source, kind="CROSS")
                )

            update_target = target_source.copy()
            update_target.set("joins", None)
            expression.set("this", update_target)
            expression.set("from_", exp.From(this=from_sources[0]))

            combined_where = where.this.copy() if where is not None else None
            for condition in on_conditions:
                combined_where = (
                    condition.copy()
                    if combined_where is None
                    else exp.And(
                        this=exp.Paren(this=combined_where),
                        expression=condition.copy(),
                    )
                )
            expression.set(
                "where",
                exp.Where(this=combined_where)
                if combined_where is not None
                else None,
            )
            expression.set("joins", None)
            return expression

    # Keep a second target-table reference in FROM so PostgreSQL can evaluate
    # every outer-join shape. Match it back to the actual update target using
    # physical row identity; this avoids guessing a key or changing join rows.
    update_target = target_source.copy()
    # SQLGlot can attach the T-SQL FROM/JOIN tree to the source table node.
    # The PostgreSQL UPDATE target must be a bare relation; keep the joins on
    # the separate FROM reference below.
    update_target.set("joins", None)
    source_old_alias = target_source.alias or target_source.name
    source_alias = _unique_table_alias(
        "__mssql_update_source",
        [source.alias or source.name for source in sources],
        exp,
    )
    target_source.set(
        "alias",
        exp.TableAlias(this=exp.Identifier(this=source_alias)),
    )
    expression.set("this", update_target)

    source_qualifiers = {
        source_old_alias.casefold(),
        target_source.name.casefold(),
    }
    for join in joins:
        on_condition = join.args.get("on")
        if on_condition is not None:
            join.set(
                "on",
                _replace_column_qualifier(
                    on_condition, source_qualifiers, source_alias, exp
                ),
            )

    for assignment in expression.expressions:
        target_column = assignment.this
        if isinstance(target_column, exp.Column):
            target_column.set("table", None)

    row_alias = update_target.alias or update_target.name
    row_match = exp.And(
        this=exp.EQ(
            this=exp.Column(
                this=exp.Identifier(this="tableoid"),
                table=exp.Identifier(this=row_alias),
            ),
            expression=exp.Column(
                this=exp.Identifier(this="tableoid"),
                table=exp.Identifier(this=source_alias),
            ),
        ),
        expression=exp.EQ(
            this=exp.Column(
                this=exp.Identifier(this="ctid"),
                table=exp.Identifier(this=row_alias),
            ),
            expression=exp.Column(
                this=exp.Identifier(this="ctid"),
                table=exp.Identifier(this=source_alias),
            ),
        ),
    )
    combined_where = row_match
    if where is not None:
        combined_where = exp.And(
            this=exp.Paren(this=where.this.copy()), expression=row_match
        )
    expression.set("where", exp.Where(this=combined_where))
    return expression


def _unique_table_alias(base, existing, exp):
    names = {name.casefold() for name in existing}
    alias = base
    suffix = 1
    while alias.casefold() in names:
        alias = f"{base}_{suffix}"
        suffix += 1
    return alias


def _replace_column_qualifier(expression, old_qualifiers, new_qualifier, exp):
    def replace(node):
        if (
            isinstance(node, exp.Column)
            and (node.table or "").casefold() in old_qualifiers
        ):
            node.set("table", exp.Identifier(this=new_qualifier))
        return node

    return expression.transform(replace)


def rewrite_mssql_joined_delete(expression, sqlglot):
    """Lower SQL Server DELETE ... FROM ... JOIN into PostgreSQL DELETE syntax."""
    exp = sqlglot.exp
    if not isinstance(expression, exp.Delete):
        return expression

    # SQLGlot may store T-SQL's joined source tree in ``this`` (with the
    # target in ``tables``), or in ``using``/``from_`` depending on the shape.
    # Prefer whichever field actually contains the JOIN nodes.
    candidates = [
        _extract_joined_sources(expression, key, exp)
        for key in ("using", "from_", "this")
        if expression.args.get(key) is not None
        and expression.args.get(key) is not False
    ]
    selected = next(
        (candidate for candidate in candidates if candidate[4]),
        candidates[0] if candidates else (None, None, [], [], []),
    )
    from_node, root, sources, joins, join_nodes = selected
    if not join_nodes:
        if from_node is not None and not isinstance(root, exp.Table):
            raise QueryHandlerError(
                "SQLGlot produced an unsupported FROM shape for a joined DELETE."
            )
        return expression
    if any(not isinstance(source, exp.Table) for source in sources):
        raise QueryHandlerError(
            "Cannot safely translate joined DELETE with non-table FROM sources."
        )

    target = expression.this
    target_source = _matching_dml_target(target, sources, exp)
    if target_source is None:
        raise QueryHandlerError(
            "Cannot identify the target table in the SQL Server joined DELETE."
        )

    where = expression.args.get("where")
    left_joins = [
        join
        for join in joins
        if str(join.args.get("side") or "").upper() == "LEFT"
    ]
    if left_joins:
        if len(left_joins) != 1 or len(joins) != 1:
            raise QueryHandlerError(
                "Cannot safely translate mixed or multiple outer joins in a DELETE."
            )
        expression = _rewrite_left_join_delete(
            expression, target_source, left_joins[0], where, exp
        )
        return expression

    if any(
        str(join.args.get("side") or "").upper() in {"RIGHT", "FULL"}
        for join in joins
    ):
        raise QueryHandlerError(
            "Cannot safely translate RIGHT or FULL JOIN in a DELETE statement."
        )

    on_conditions = [join.args.get("on") for join in joins if join.args.get("on")]
    using_sources = [
        source for source in sources if source is not target_source
    ]
    if not using_sources:
        return expression

    delete_target = target_source.copy()
    # In SQLGlot's T-SQL DELETE AST the joins can be attached directly to
    # Delete.this. PostgreSQL expresses those relations through USING, so do
    # not carry the source JOIN tree onto the DELETE target.
    delete_target.set("joins", None)
    expression.set("this", delete_target)
    expression.set("using", using_sources)
    expression.set("from_", None)
    expression.set("tables", None)
    expression.set("joins", None)
    combined_where = where.this if where is not None else None
    for condition in on_conditions:
        combined_where = (
            condition.copy()
            if combined_where is None
            else exp.And(this=exp.Paren(this=combined_where), expression=condition.copy())
        )
    expression.set(
        "where", exp.Where(this=combined_where) if combined_where is not None else None
    )
    return expression


def _rewrite_left_join_delete(expression, target, join, where, exp):
    """Preserve LEFT JOIN ... right_column IS NULL semantics via EXISTS checks."""
    if where is None or join.args.get("on") is None:
        raise QueryHandlerError(
            "LEFT JOIN DELETE requires an ON clause and a right-side IS NULL filter."
        )
    right = join.this
    right_alias = (right.alias or right.name).casefold()
    conditions = _flatten_and(where.this, exp)
    null_tests = []
    target_filters = []
    for condition in conditions:
        if (
            isinstance(condition, exp.Is)
            and isinstance(condition.this, exp.Column)
            and isinstance(condition.expression, exp.Null)
            and (condition.this.table or "").casefold() == right_alias
        ):
            null_tests.append(condition.copy())
            continue
        if any(
            isinstance(node, exp.Column)
            and (node.table or "").casefold() == right_alias
            for node in condition.walk()
        ):
            raise QueryHandlerError(
                "LEFT JOIN DELETE only supports right-side IS NULL filters and "
                "additional predicates that reference the target table."
            )
        target_filters.append(condition.copy())
    if not null_tests:
        raise QueryHandlerError(
            "LEFT JOIN DELETE requires a right-side IS NULL filter to preserve "
            "unmatched-row semantics."
        )

    no_match = exp.Not(this=exp.Exists(this=_exists_query(right, join.args["on"], exp)))
    null_match_condition = _combine_and(
        [join.args["on"].copy(), *null_tests], exp
    )
    null_match = exp.Exists(this=_exists_query(right, null_match_condition, exp))
    # A nullable tested column can also be NULL on a matched row. Include that
    # case so this rewrite preserves SQL's LEFT JOIN semantics without assuming
    # that the tested column is a declared key or NOT NULL.
    unmatched_or_null_match = exp.Paren(
        this=exp.Or(this=no_match, expression=null_match)
    )
    predicates = [*target_filters, unmatched_or_null_match]
    delete_target = target.copy()
    delete_target.set("joins", None)
    expression.set("this", delete_target)
    expression.set("using", None)
    expression.set("from_", None)
    expression.set("tables", None)
    expression.set("joins", None)
    expression.set("where", exp.Where(this=_combine_and(predicates, exp)))
    return expression


def _exists_query(source, condition, exp):
    return exp.Select(
        expressions=[exp.Literal.number(1)],
        **{"from_": exp.From(this=source.copy()), "where": exp.Where(this=condition)},
    )


def _flatten_and(expression, exp):
    if isinstance(expression, exp.And):
        return [*_flatten_and(expression.this, exp), *_flatten_and(expression.expression, exp)]
    return [expression]


def _combine_and(expressions, exp):
    result = None
    for item in expressions:
        result = item if result is None else exp.And(this=result, expression=item)
    return result


def rewrite_mssql_updatable_cte(expression, sqlglot):
    """Rewrite UPDATE/DELETE targets that name a SQL Server CTE.

    PostgreSQL can read from a CTE while modifying a base relation, but cannot
    use the CTE itself as the modification target. A projected base-table
    column carries row identity through the CTE.
    """
    exp = sqlglot.exp
    if not isinstance(expression, (exp.Update, exp.Delete)):
        return expression

    with_clause = expression.args.get("with_")
    target = expression.args.get("this")
    if with_clause is None or not isinstance(target, exp.Table):
        return expression
    if with_clause.args.get("recursive"):
        raise QueryHandlerError(
            "Cannot modify a recursive CTE because its rows do not identify a "
            "single set of base-table rows."
        )

    target_name = target.name.casefold()
    cte = next(
        (
            item
            for item in with_clause.expressions
            if isinstance(item, exp.CTE)
            and item.alias_or_name.casefold() == target_name
        ),
        None,
    )
    if cte is None:
        return expression

    query = cte.this
    if isinstance(query, exp.Subquery):
        query = query.this
    if not isinstance(query, exp.Select):
        raise QueryHandlerError(
            f"Cannot modify CTE {target_name!r}: its body is not a simple SELECT."
        )
    if any(
        query.args.get(key)
        for key in ("distinct", "group", "having", "limit", "offset", "qualify")
    ):
        raise QueryHandlerError(
            f"Cannot modify CTE {target_name!r}: its query shape is not row-updatable."
        )

    from_clause = query.args.get("from_")
    first_relation = from_clause.this if from_clause is not None else None
    relations = [first_relation] if first_relation is not None else []
    joins = query.args.get("joins") or []
    relations.extend(join.this for join in joins if join.this is not None)
    if not relations or any(not isinstance(item, exp.Table) for item in relations):
        raise QueryHandlerError(
            f"Cannot modify CTE {target_name!r}: its FROM clause must contain base tables."
        )

    if isinstance(expression, exp.Update):
        target_relation = _updatable_cte_target(expression, query, relations, exp)
    else:
        # SQL Server DELETE from an updatable joined CTE targets its first FROM
        # relation. PostgreSQL requires that underlying base relation explicitly.
        target_relation = relations[0]

    cte_alias = cte.args.get("alias")
    explicit_names = (
        [
            str(column.this)
            for column in cte_alias.args["columns"]
            if isinstance(column, exp.Identifier)
        ]
        if cte_alias is not None and cte_alias.args.get("columns")
        else []
    )
    selected_columns = [
        item.alias_or_name.casefold()
        for item in query.expressions
        if item.alias_or_name
    ]
    selected_columns.extend(name.casefold() for name in explicit_names)
    qualifier = target_relation.alias or target_relation.name
    projected = _projected_base_columns(
        query, qualifier, relations, explicit_names, exp
    )
    if not projected:
        raise QueryHandlerError(
            f"Cannot rewrite CTE {target_name!r}: it does not project a simple "
            f"column from target table {target_relation.name!r} to identify rows."
        )
    # The converter has no source-schema metadata, so use the first projected
    # target-table column as the row locator. Its uniqueness cannot be verified.
    key_column, output_name, _ = projected[0]
    if cte_alias is not None and cte_alias.args.get("columns"):
        cte_output_names = {
            str(column.this).casefold()
            for column in cte_alias.args["columns"]
            if isinstance(column, exp.Identifier)
        }
    else:
        cte_output_names = set(selected_columns)

    expression.set("this", target_relation.copy())
    cte_reference = exp.Table(this=exp.Identifier(this=target_name))
    if isinstance(expression, exp.Update):
        for assignment in expression.expressions:
            value = assignment.args.get("expression")
            if value is not None:
                assignment.set(
                    "expression",
                    _qualify_cte_columns(value, cte_output_names, target_name, exp),
                )
        source_from = expression.args.get("from_")
        if source_from is None:
            expression.set("from_", exp.From(this=cte_reference))
        else:
            raise QueryHandlerError(
                "Cannot rewrite a CTE UPDATE that already has an outer FROM clause. "
                "Merge that source into the CTE query before conversion."
            )
    else:
        using = expression.args.get("using")
        if using is None:
            expression.set("using", [cte_reference])
        elif isinstance(using, list):
            using.append(cte_reference)
        else:
            expression.set("using", [using, cte_reference])

    target_alias = target_relation.alias or target_relation.name
    row_match = exp.EQ(
        this=exp.Column(
            this=exp.Identifier(this=key_column),
            table=exp.Identifier(this=target_alias),
        ),
        expression=exp.Column(
            this=exp.Identifier(this=output_name),
            table=exp.Identifier(this=target_name),
        ),
    )
    where = expression.args.get("where")
    if where is not None:
        where.set(
            "this",
            _qualify_cte_columns(where.this, cte_output_names, target_name, exp),
        )
    if where is None:
        expression.set("where", exp.Where(this=row_match))
    else:
        where.set(
            "this",
            exp.And(this=exp.Paren(this=where.this.copy()), expression=row_match),
        )
    return expression


def _projected_base_columns(query, target_qualifier, relations, explicit_names, exp):
    """Return projected base-table columns, in SELECT-list order."""
    result = []
    for index, item in enumerate(query.expressions):
        source = item.this if isinstance(item, exp.Alias) else item
        if not isinstance(source, exp.Column):
            continue
        source_qualifier = source.table.casefold() if source.table else ""
        if source_qualifier:
            if source_qualifier != target_qualifier.casefold():
                continue
        elif len(relations) != 1:
            continue
        output_name = (
            explicit_names[index]
            if index < len(explicit_names)
            else item.alias_or_name
        )
        if output_name:
            result.append((source.name, output_name, False))
    return result


def _qualify_cte_columns(expression, output_names: set[str], cte_name: str, exp):
    def qualify(node):
        if (
            isinstance(node, exp.Column)
            and not node.table
            and node.name.casefold() in output_names
        ):
            node.set("table", exp.Identifier(this=cte_name))
        return node

    return expression.transform(qualify)


def _updatable_cte_target(update, query, relations, exp):
    if len(relations) == 1:
        return relations[0]

    origins: dict[str, set[str]] = {}
    relation_keys = {}
    for relation in relations:
        key = relation.alias or relation.name
        relation_keys[key.casefold()] = relation
        relation_keys[relation.name.casefold()] = relation

    for item in query.expressions:
        source = item.this if isinstance(item, exp.Alias) else item
        if not isinstance(source, exp.Column):
            continue
        qualifier = source.table.casefold() if source.table else ""
        output_name = item.alias_or_name.casefold() if item.alias_or_name else ""
        if not output_name:
            continue
        relation = relation_keys.get(qualifier) if qualifier else None
        if relation is not None:
            origins.setdefault(output_name, set()).add(
                (relation.alias or relation.name).casefold()
            )

    target_origins = set()
    for assignment in update.expressions:
        assigned_column = assignment.this
        if not isinstance(assigned_column, exp.Column):
            raise QueryHandlerError("Cannot determine the target column of a CTE UPDATE.")
        column_origins = origins.get(assigned_column.name.casefold(), set())
        if len(column_origins) != 1:
            raise QueryHandlerError(
                "Cannot determine the underlying table for this joined CTE UPDATE; "
                "project each updated column from one qualified base-table column."
            )
        target_origins.update(column_origins)
    if len(target_origins) != 1:
        raise QueryHandlerError(
            "A joined CTE UPDATE must assign columns from one base table."
        )
    return relation_keys[next(iter(target_origins))]


def apply_mssql_query_handlers(
    expression,
    sqlglot,
    handler_names=None,
    handler_options=None,
    datatype_mappings=None,
):
    """Dispatch structural SQL Server query constructs to registered handlers."""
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
    options = handler_options or {}
    datatype_converter = (
        MSSQLDataTypeConverter(datatype_mappings)
        if datatype_mappings is not None
        else None
    )

    def normalize_pivot_projection(node):
        if not isinstance(node, exp.Select):
            return node
        pivot_output_names = set()
        from_clause = node.args.get("from_")
        if from_clause is not None and isinstance(from_clause.this, exp.Expression):
            pivot_output_names.update(
                from_clause.this.meta.get("mssql_pivot_output_names", [])
            )
        for join in node.args.get("joins") or []:
            relation = join.this
            if isinstance(relation, exp.Expression):
                pivot_output_names.update(
                    relation.meta.get("mssql_pivot_output_names", [])
                )
        if not pivot_output_names:
            return node

        normalized_projections = []
        for projection in node.expressions:
            source = projection.this if isinstance(projection, exp.Alias) else projection
            if (
                isinstance(source, exp.Column)
                and source.name.casefold() in pivot_output_names
            ):
                output_name = source.name.casefold()
                if isinstance(projection, exp.Alias):
                    projection = projection.copy()
                    projection.set("alias", exp.to_identifier(output_name))
                else:
                    projection = exp.alias_(
                        projection.copy(), output_name, quoted=False
                    )
            normalized_projections.append(projection)
        node.set("expressions", normalized_projections)
        return node

    def rewrite(node):
        if isinstance(node, exp.Table) and node.args.get("sample") is not None:
            handler_name = handlers.get("TABLESAMPLE")
            handler = (
                _QUERY_HANDLER_REGISTRY.get(handler_name.casefold())
                if handler_name
                else None
            )
            if handler is None:
                raise QueryHandlerError(
                    "No structural query handler is registered for TABLESAMPLE "
                    f"(configured handler: {handler_name or 'none'})."
                )
            node = handler(node, node.args["sample"], exp, options.get("TABLESAMPLE", {}))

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

    expression = expression.transform(rewrite).transform(normalize_pivot_projection)
    expression = _rewrite_xml_shredding_constructs(
        expression,
        sqlglot,
        handlers,
        options,
        datatype_converter,
    )
    return expression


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
    pivot_output_names = []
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
        pivot_output_names.append(label.casefold())

    select = exp.Select(expressions=select_items).from_(source_relation.copy())
    if group_refs:
        select.set("group", exp.Group(expressions=group_refs))
    result_alias = pivot.args.get("alias") or source_relation.args.get("alias")
    if result_alias is None:
        _fail("the PIVOT result must have an alias for outer references.")
    result = exp.Subquery(this=select, alias=result_alias.copy())
    result.meta["mssql_pivot_output_names"] = pivot_output_names
    return result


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


def _tablesample_handler(table, sample, exp, options):
    """Set SQL Server's configured default sample method on its AST node."""
    if sample.args.get("rows") is not None or sample.args.get("size") is not None:
        if options.get("rows_behavior", "error").casefold() == "error":
            raise QueryHandlerError(
                "Cannot safely lower SQL Server TABLESAMPLE ROWS: PostgreSQL's "
                "built-in TABLESAMPLE methods accept a percentage."
            )
        raise QueryHandlerError(
            "The configured SQL Server TABLESAMPLE ROWS policy is not implemented."
        )
    if sample.args.get("percent") is None:
        raise QueryHandlerError(
            "TABLESAMPLE did not produce a percentage in the SQLGlot AST; "
            "use an explicit PERCENT value or review this construct."
        )

    method = str(options.get("default_method", "")).strip().upper()
    if method not in {"SYSTEM", "BERNOULLI"}:
        raise QueryHandlerError(
            "TABLESAMPLE mapping must configure a PostgreSQL method "
            "(SYSTEM or BERNOULLI)."
        )
    table = table.copy()
    sample = sample.copy()
    if sample.args.get("method") is None:
        sample.set("method", exp.Var(this=method))
    table.set("sample", sample)
    return table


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


_TSQL_XQUERY_EXTENSION_RE = re.compile(
    r"\bsql\s*:\s*(?:variable|column)\s*\(", re.IGNORECASE
)


def _resolve_registered_handler(handlers, construct, expected_handler=None):
    handler_name = handlers.get(construct)
    handler = (
        _QUERY_HANDLER_REGISTRY.get(handler_name.casefold())
        if handler_name
        else None
    )
    if handler is None or (
        expected_handler and handler_name.casefold() != expected_handler
    ):
        raise QueryHandlerError(
            f"No structural query handler is registered for {construct} "
            f"(configured handler: {handler_name or 'none'})."
        )
    return handler


def _extract_xml_xpath_literal(call, method_name, expected_args, exp):
    args = call.expressions or []
    if len(args) != expected_args:
        raise QueryHandlerError(
            f"SQL Server XML {method_name} expects {expected_args} argument(s)."
        )
    xpath_arg = args[0]
    if not isinstance(xpath_arg, exp.Literal) or not xpath_arg.is_string:
        raise QueryHandlerError(
            f"SQL Server XML {method_name} requires a static string XPath expression."
        )
    xpath_text = str(xpath_arg.this)
    if not xpath_text.strip():
        raise QueryHandlerError(
            f"SQL Server XML {method_name} XPath expression cannot be empty."
        )
    if _TSQL_XQUERY_EXTENSION_RE.search(xpath_text):
        raise QueryHandlerError(
            f"SQL Server XML {method_name} with sql:variable()/sql:column() "
            "cannot be safely rewritten to PostgreSQL XMLTABLE."
        )
    return xpath_text


def _resolve_xml_value_type(type_arg, sqlglot, datatype_converter):
    exp = sqlglot.exp
    if not isinstance(type_arg, exp.Literal) or not type_arg.is_string:
        raise QueryHandlerError(
            "SQL Server XML .value() requires a static string SQL target type."
        )
    raw_type = str(type_arg.this).strip()
    if not raw_type:
        raise QueryHandlerError("SQL Server XML .value() target type cannot be empty.")
    try:
        parsed_cast = sqlglot.parse_one(f"CAST(NULL AS {raw_type})", read="tsql")
    except Exception as exc:
        raise QueryHandlerError(
            f"Invalid target SQL type {raw_type!r} in SQL Server XML .value(): {exc}"
        ) from exc
    parsed_type = (
        parsed_cast.args.get("to") if isinstance(parsed_cast, exp.Cast) else None
    )
    if not isinstance(parsed_type, exp.DataType):
        raise QueryHandlerError(
            f"Unsupported target SQL type {raw_type!r} in SQL Server XML .value()."
        )
    if datatype_converter is not None:
        pg_type, found = datatype_converter.convert_with_status(raw_type)
        if not found:
            raise QueryHandlerError(
                f"No PostgreSQL data type mapping is configured for {raw_type!r} "
                "in XML .value()."
            )
        return exp.DataType.build(pg_type, dialect="postgres")
    return parsed_type.copy()


def _dot_chain_to_column(node, exp):
    """Convert a pure identifier Dot chain (a.b.c) into an exp.Column when possible."""
    parts = []
    cur = node
    while isinstance(cur, exp.Dot):
        if not isinstance(cur.expression, exp.Identifier):
            return node.copy()
        parts.append(cur.expression.copy())
        cur = cur.this
    if isinstance(cur, exp.Identifier):
        parts.append(cur.copy())
    elif isinstance(cur, exp.Column) and not cur.args.get("table") and not cur.args.get("db") and not cur.args.get("catalog") and isinstance(cur.this, exp.Identifier):
        parts.append(cur.this.copy())
    else:
        return node.copy()
    parts.reverse()
    if len(parts) == 1:
        return exp.Column(this=parts[0])
    if len(parts) == 2:
        return exp.Column(this=parts[1], table=parts[0])
    if len(parts) == 3:
        return exp.Column(this=parts[2], table=parts[1], db=parts[0])
    if len(parts) == 4:
        return exp.Column(this=parts[3], table=parts[2], db=parts[1], catalog=parts[0])
    return node.copy()


def _xml_nodes_call_info(relation, exp):
    """Extract (xml_source_expr, nodes_call, table_alias, column_alias) for XML.nodes()."""
    if isinstance(relation, exp.Table):
        inner = relation.this
        nodes_call = None
        base_expr = None
        if isinstance(inner, exp.Anonymous) and str(inner.this).casefold() == "nodes":
            nodes_call = inner
            db_part = relation.args.get("db")
            catalog_part = relation.args.get("catalog")
            if db_part is not None and catalog_part is not None:
                base_expr = exp.Column(this=db_part.copy(), table=catalog_part.copy())
            elif db_part is not None:
                base_expr = exp.Column(this=db_part.copy())
        elif (
            isinstance(inner, exp.Dot)
            and isinstance(inner.expression, exp.Anonymous)
            and str(inner.expression.this).casefold() == "nodes"
        ):
            nodes_call = inner.expression
            db_part = relation.args.get("db")
            catalog_part = relation.args.get("catalog")
            if db_part is not None and isinstance(inner.this, exp.Identifier):
                base_expr = exp.Column(
                    this=inner.this.copy(),
                    table=db_part.copy(),
                    db=catalog_part.copy() if catalog_part is not None else None,
                )
            else:
                base_expr = _dot_chain_to_column(inner.this, exp)
        if nodes_call is None or base_expr is None:
            return None
        alias_node = relation.args.get("alias")
    elif isinstance(relation, exp.Lateral):
        inner = relation.this
        if (
            not isinstance(inner, exp.Dot)
            or not isinstance(inner.expression, exp.Anonymous)
            or str(inner.expression.this).casefold() != "nodes"
        ):
            return None
        nodes_call = inner.expression
        base_expr = _dot_chain_to_column(inner.this, exp)
        alias_node = relation.args.get("alias")
    else:
        return None

    columns = list(alias_node.columns) if isinstance(alias_node, exp.TableAlias) else []
    if len(columns) > 1:
        raise QueryHandlerError(
            "SQL Server XML .nodes() alias must declare at most one node column."
        )
    table_alias_id = (
        alias_node.this.copy()
        if isinstance(alias_node, exp.TableAlias) and isinstance(alias_node.this, exp.Identifier)
        else None
    )
    col_alias_id = (
        columns[0].copy()
        if columns and isinstance(columns[0], exp.Identifier)
        else None
    )
    return base_expr, nodes_call, table_alias_id, col_alias_id


def _scope_relation_aliases(scope, exp):
    """Collect lowercase table aliases declared in a SELECT/DML scope's FROM/JOINs."""
    aliases = set()
    from_node = scope.args.get("from_")
    joins = list(scope.args.get("joins") or [])
    relations = []
    if isinstance(from_node, exp.From):
        if from_node.this is not None:
            relations.append(from_node.this)
        joins.extend(from_node.args.get("joins") or [])
    elif isinstance(from_node, exp.Expression):
        relations.append(from_node)
    for join in joins:
        if isinstance(join, exp.Join) and join.this is not None:
            relations.append(join.this)
    for relation in relations:
        alias = relation.args.get("alias") if isinstance(relation, exp.Expression) else None
        if isinstance(alias, exp.TableAlias) and isinstance(alias.this, exp.Identifier):
            aliases.add(alias.this.name.casefold())
        elif isinstance(relation, exp.Table) and relation.name:
            aliases.add(relation.name.casefold())
    return aliases


def _matches_xml_nodes_receiver(receiver, table_alias_key, col_alias_key, exp):
    """Check whether receiver in receiver.value(...) refers to AS table_alias(col_alias)."""
    if col_alias_key:
        if (
            isinstance(receiver, exp.Dot)
            and isinstance(receiver.this, exp.Identifier)
            and isinstance(receiver.expression, exp.Identifier)
            and receiver.this.name.casefold() == table_alias_key
            and receiver.expression.name.casefold() == col_alias_key
        ):
            return True
        if (
            isinstance(receiver, exp.Column)
            and isinstance(receiver.this, exp.Identifier)
            and isinstance(receiver.args.get("table"), exp.Identifier)
            and not receiver.args.get("db")
            and receiver.args["table"].name.casefold() == table_alias_key
            and receiver.this.name.casefold() == col_alias_key
        ):
            return True
        return False
    if (
        isinstance(receiver, exp.Identifier)
        and receiver.name.casefold() == table_alias_key
    ):
        return True
    if (
        isinstance(receiver, exp.Column)
        and isinstance(receiver.this, exp.Identifier)
        and not receiver.args.get("table")
        and not receiver.args.get("db")
        and receiver.this.name.casefold() == table_alias_key
    ):
        return True
    return False


def _transform_in_xml_scope(node, root_scope, table_alias_key, fn, exp):
    """Visit descendants inside root_scope, stopping at child scopes that shadow alias."""
    if node is not root_scope and isinstance(node, (exp.Select, exp.Update, exp.Delete)):
        if table_alias_key in _scope_relation_aliases(node, exp):
            return node
    new_node = node
    for arg_key, arg_val in list(node.args.items()):
        if isinstance(arg_val, exp.Expression):
            updated = _transform_in_xml_scope(
                arg_val, root_scope, table_alias_key, fn, exp
            )
            if updated is not arg_val:
                new_node.set(arg_key, updated)
        elif isinstance(arg_val, list):
            changed = False
            new_list = []
            for item in arg_val:
                if isinstance(item, exp.Expression):
                    updated = _transform_in_xml_scope(
                        item, root_scope, table_alias_key, fn, exp
                    )
                    changed = changed or (updated is not item)
                    new_list.append(updated)
                else:
                    new_list.append(item)
            if changed:
                new_node.set(arg_key, new_list)
    return fn(new_node)


def _xml_nodes_handler(
    scope,
    binding_entries,
    sqlglot,
    handlers,
    options,
    datatype_converter,
):
    """Rewrite XML .nodes() sources and bound .value() calls in one scope to XMLTABLE."""
    exp = sqlglot.exp
    nodes_opts = options.get("XML.NODES()", {})
    col_prefix = str(nodes_opts.get("column_prefix") or "xml_col_").strip() or "xml_col_"
    default_col_name = str(nodes_opts.get("default_column_name") or "xml_node").strip() or "xml_node"
    default_col_type = str(nodes_opts.get("default_column_type") or "TEXT").strip() or "TEXT"
    default_col_path = str(nodes_opts.get("default_column_path") or ".").strip() or "."
    default_table_alias = str(nodes_opts.get("default_table_alias") or "_xml_nodes").strip() or "_xml_nodes"
    xml_type = str(nodes_opts.get("xml_type") or "XML").strip() or "XML"

    used_aliases = _scope_relation_aliases(scope, exp)
    next_alias_idx = 1

    for container, relation, base_expr, nodes_call, table_alias_id, col_alias_id in binding_entries:
        row_xpath = _extract_xml_xpath_literal(nodes_call, ".nodes()", 1, exp)
        if table_alias_id is None:
            candidate = default_table_alias
            while candidate.casefold() in used_aliases:
                next_alias_idx += 1
                candidate = f"{default_table_alias}_{next_alias_idx}"
            table_alias_id = exp.to_identifier(candidate)
            used_aliases.add(candidate.casefold())

        table_alias_key = table_alias_id.name.casefold()
        col_alias_key = col_alias_id.name.casefold() if col_alias_id is not None else None
        column_specs: dict[tuple[str, str], tuple[str, object]] = {}
        col_counter = 0

        def rewrite_bound_value(ast_node):
            nonlocal col_counter
            if (
                isinstance(ast_node, exp.Dot)
                and isinstance(ast_node.expression, exp.Anonymous)
                and str(ast_node.expression.this).casefold() == "value"
                and _matches_xml_nodes_receiver(
                    ast_node.this, table_alias_key, col_alias_key, exp
                )
            ):
                _resolve_registered_handler(
                    handlers, "XML.VALUE()", "xml_value_handler"
                )
                args = ast_node.expression.expressions or []
                xpath_str = _extract_xml_xpath_literal(
                    ast_node.expression, ".value()", 2, exp
                )
                target_dt = _resolve_xml_value_type(
                    args[1], sqlglot, datatype_converter
                )
                spec_key = (xpath_str, target_dt.sql(dialect="postgres").upper())
                if spec_key not in column_specs:
                    col_counter += 1
                    column_specs[spec_key] = (f"{col_prefix}{col_counter}", target_dt)
                col_name, _ = column_specs[spec_key]
                return exp.Column(
                    this=exp.to_identifier(col_name),
                    table=table_alias_id.copy(),
                )
            return ast_node

        def verify_no_remaining_node_refs(ast_node):
            if _matches_xml_nodes_receiver(ast_node, table_alias_key, col_alias_key, exp):
                raise QueryHandlerError(
                    "SQL Server XML .nodes() node reference can only be converted when "
                    "accessed via .value() in PostgreSQL."
                )
            return ast_node

        _transform_in_xml_scope(scope, scope, table_alias_key, rewrite_bound_value, exp)
        _transform_in_xml_scope(
            scope, scope, table_alias_key, verify_no_remaining_node_refs, exp
        )

        if column_specs:
            columns = [
                exp.ColumnDef(
                    this=exp.to_identifier(col_name),
                    kind=target_dt,
                    constraints=[
                        exp.ColumnConstraint(
                            kind=exp.PathColumnConstraint(
                                this=exp.Literal.string(xpath_str)
                            )
                        )
                    ],
                )
                for (xpath_str, _), (col_name, target_dt) in column_specs.items()
            ]
        else:
            columns = [
                exp.ColumnDef(
                    this=exp.to_identifier(default_col_name),
                    kind=exp.DataType.build(default_col_type, dialect="postgres"),
                    constraints=[
                        exp.ColumnConstraint(
                            kind=exp.PathColumnConstraint(
                                this=exp.Literal.string(default_col_path)
                            )
                        )
                    ],
                )
            ]

        xmltable = exp.XMLTable(
            this=exp.Literal.string(row_xpath),
            passing=[
                exp.Cast(
                    this=base_expr.copy(),
                    to=exp.DataType.build(xml_type, dialect="postgres"),
                )
            ],
            columns=columns,
        )
        clean_alias = exp.TableAlias(this=table_alias_id.copy())
        if isinstance(relation, exp.Table):
            replacement_table = exp.Table(this=xmltable, alias=clean_alias)
            if isinstance(container, exp.From):
                container.set("this", replacement_table)
            elif isinstance(container, exp.Join):
                container.set("this", replacement_table)
        elif isinstance(relation, exp.Lateral) and isinstance(container, exp.Join):
            is_cross_apply = bool(relation.args.get("cross_apply"))
            new_lateral = exp.Lateral(this=xmltable, alias=clean_alias)
            container.set("this", new_lateral)
            container.set("side", None)
            if is_cross_apply:
                container.set("kind", "CROSS")
                container.set("on", None)
            else:
                container.set("kind", "LEFT")
                container.set("on", exp.Boolean(this=True))


def _xml_value_handler(node, sqlglot, handlers, options, datatype_converter, alias_idx):
    """Rewrite a standalone scalar xml_expr.value(xpath, type) call via XMLTABLE."""
    exp = sqlglot.exp
    value_opts = options.get("XML.VALUE()", {})
    row_xpath = str(value_opts.get("scalar_row_xpath") or ".").strip() or "."
    alias_prefix = str(value_opts.get("scalar_alias_prefix") or "_xml_val").strip() or "_xml_val"
    col_name = str(value_opts.get("scalar_column_name") or "xml_value").strip() or "xml_value"
    xml_type = str(value_opts.get("xml_type") or "XML").strip() or "XML"

    args = node.expression.expressions or []
    xpath_str = _extract_xml_xpath_literal(node.expression, ".value()", 2, exp)
    target_dt = _resolve_xml_value_type(args[1], sqlglot, datatype_converter)
    xml_source = _dot_chain_to_column(node.this, exp)
    alias_name = alias_prefix if alias_idx == 1 else f"{alias_prefix}_{alias_idx}"

    return exp.Subquery(
        this=exp.Select(
            expressions=[
                exp.Column(
                    this=exp.to_identifier(col_name),
                    table=exp.to_identifier(alias_name),
                )
            ],
            from_=exp.From(
                this=exp.Table(
                    this=exp.XMLTable(
                        this=exp.Literal.string(row_xpath),
                        passing=[
                            exp.Cast(
                                this=xml_source,
                                to=exp.DataType.build(xml_type, dialect="postgres"),
                            )
                        ],
                        columns=[
                            exp.ColumnDef(
                                this=exp.to_identifier(col_name),
                                kind=target_dt,
                                constraints=[
                                    exp.ColumnConstraint(
                                        kind=exp.PathColumnConstraint(
                                            this=exp.Literal.string(xpath_str)
                                        )
                                    )
                                ],
                            )
                        ],
                    ),
                    alias=exp.TableAlias(this=exp.to_identifier(alias_name)),
                )
            ),
        )
    )


def _rewrite_xml_shredding_constructs(
    expression,
    sqlglot,
    handlers,
    options,
    datatype_converter,
):
    """Lower SQL Server XML .nodes() and .value() expressions to PostgreSQL XMLTABLE."""
    exp = sqlglot.exp

    # Process inner SELECT/DML scopes before outer ones so identically named
    # .nodes() aliases in nested CTEs/subqueries resolve locally first.
    scopes = list(expression.find_all(exp.Select, exp.Update, exp.Delete))
    scopes.reverse()
    for scope in scopes:
        entries = []
        from_node = scope.args.get("from_")
        if isinstance(from_node, exp.From) and from_node.this is not None:
            info = _xml_nodes_call_info(from_node.this, exp)
            if info is not None:
                entries.append((from_node, from_node.this, *info))
            for join in from_node.args.get("joins") or []:
                if isinstance(join, exp.Join) and join.this is not None:
                    info = _xml_nodes_call_info(join.this, exp)
                    if info is not None:
                        entries.append((join, join.this, *info))
        for join in scope.args.get("joins") or []:
            if isinstance(join, exp.Join) and join.this is not None:
                info = _xml_nodes_call_info(join.this, exp)
                if info is not None:
                    entries.append((join, join.this, *info))
        if entries:
            handler = _resolve_registered_handler(
                handlers, "XML.NODES()", "xml_nodes_handler"
            )
            handler(scope, entries, sqlglot, handlers, options, datatype_converter)

    # Reject any remaining unrewritten .nodes() call outside FROM/APPLY scopes.
    for anon in expression.find_all(exp.Anonymous):
        if str(anon.this).casefold() == "nodes" and (
            isinstance(anon.parent, (exp.Dot, exp.Table))
        ):
            raise QueryHandlerError(
                "SQL Server XML .nodes() is only supported in FROM, CROSS APPLY, or OUTER APPLY."
            )

    scalar_idx = 0

    def rewrite_scalar_value(node):
        nonlocal scalar_idx
        if (
            isinstance(node, exp.Dot)
            and isinstance(node.expression, exp.Anonymous)
            and str(node.expression.this).casefold() == "value"
        ):
            handler = _resolve_registered_handler(
                handlers, "XML.VALUE()", "xml_value_handler"
            )
            scalar_idx += 1
            return handler(
                node, sqlglot, handlers, options, datatype_converter, scalar_idx
            )
        return node

    return expression.transform(rewrite_scalar_value)


_QUERY_HANDLER_REGISTRY = {
    "pivot_handler": _pivot_handler,
    "unpivot_handler": _unpivot_handler,
    "tablesample_handler": _tablesample_handler,
    "xml_nodes_handler": _xml_nodes_handler,
    "xml_value_handler": _xml_value_handler,
}

REGISTERED_QUERY_HANDLERS = frozenset(_QUERY_HANDLER_REGISTRY)
