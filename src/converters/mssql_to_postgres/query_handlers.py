"""Structural query rewrites for SQL Server constructs parsed by SQLGlot."""

from __future__ import annotations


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
    expression, sqlglot, handler_names=None, handler_options=None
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

    return expression.transform(rewrite).transform(normalize_pivot_projection)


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


_QUERY_HANDLER_REGISTRY = {
    "pivot_handler": _pivot_handler,
    "unpivot_handler": _unpivot_handler,
    "tablesample_handler": _tablesample_handler,
}

REGISTERED_QUERY_HANDLERS = frozenset(_QUERY_HANDLER_REGISTRY)
