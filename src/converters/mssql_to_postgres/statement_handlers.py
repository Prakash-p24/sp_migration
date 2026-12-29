"""Execute generic actions configured on source-to-target database mappings. for example @@row_count"""

from copy import deepcopy
from dataclasses import dataclass, field, fields, is_dataclass
import re
from typing import Any

from src.converters.mssql_to_postgres.function_handlers import (
    FunctionHandlerError,
    parse_table_catalog_parts,
)
from src.ir.enums import SelectIntent, StatementKind
from src.ir.procedure import VariableDeclaration
from src.ir.statements import Statement


@dataclass
class MappingActionPlan:
    declarations: list[VariableDeclaration]
    replacements: list[tuple[str, str]]
    captures: list[dict[str, str]]
    guarded_statement_actions: list[dict[str, str]]
    warnings: list[dict[str, str]]
    transaction_depth_trackers: list[dict[str, str]] = field(default_factory=list)
    error_status_guards: list[dict[str, Any]] = field(default_factory=list)
    guarded_statement_rewrite_applied: bool = False
    unapplied_required_guards: list[str] = field(default_factory=list)


def prepare_mapping_actions(
    source_mappings,
    parameters,
    declarations,
    statements=None,
    exception_handlers=None,
) -> MappingActionPlan:
    """Compile database action metadata into a plan for procedure conversion."""
    actions = []
    guarded_statement_actions = []
    warnings = []
    for category, mappings in source_mappings.items():
        for source_value, mapping in mappings.items():
            metadata = mapping.get("metadata", {})
            options = metadata.get("handler_options", {}) if isinstance(metadata, dict) else {}
            if not isinstance(options, dict):
                warnings.append(_action_warning(category, source_value, "handler_options must be an object"))
                continue

            configured_actions = options.get("actions", [])
            if not configured_actions and metadata.get("requires_handler_actions"):
                warnings.append(_action_warning(
                    category,
                    source_value,
                    "mapping handler has no database-configured actions; reseeding may be required",
                ))
                continue
            if not isinstance(configured_actions, list):
                warnings.append(_action_warning(category, source_value, "handler actions must be a list"))
                continue

            for action in configured_actions:
                if isinstance(action, dict) and action.get("type") == "remove_guarded_statement":
                    guard_source = str(action.get("guard_source", "")).strip()
                    statement_keyword = str(action.get("statement_keyword", "")).strip()
                    guard_pattern = action.get("guard_pattern")
                    if (
                        action.get("scope") != "catch_body"
                        or not guard_source
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", statement_keyword)
                    ):
                        warnings.append(_action_warning(
                            category,
                            source_value,
                            "remove_guarded_statement requires scope=catch_body, guard_source, and a simple statement_keyword",
                        ))
                        continue
                    if guard_pattern is not None:
                        try:
                            re.compile(str(guard_pattern))
                        except re.error as exc:
                            warnings.append(_action_warning(
                                category,
                                source_value,
                                f"invalid guard_pattern regex: {exc}",
                            ))
                            continue
                    guarded_statement_actions.append(action)
                    continue
                if not isinstance(action, dict) or action.get("type") not in {
                    "declare_variable",
                    "replace_source_value",
                    "capture_diagnostics",
                    "track_transaction_depth",
                    "convert_error_status_guard",
                }:
                    warnings.append(_action_warning(
                        category, source_value, f"unsupported handler action: {action!r}"
                    ))
                    continue
                actions.append((category, source_value, action))

    remaining_reference_cache: dict[str, bool] = {}
    if statements is not None and any(
        action.get("when") == "remaining_reference" for _, _, action in actions
    ):
        scratch_statements = deepcopy(statements)
        scratch_handlers = deepcopy(exception_handlers or [])
        for guard_action in guarded_statement_actions:
            scratch_statements, _ = _run_guarded_statement_action(
                scratch_statements, guard_action
            )
            if scratch_handlers:
                scratch_handlers, _ = _run_guarded_statement_action(
                    scratch_handlers, guard_action
                )
        for _, source_value, action in actions:
            if action.get("when") != "remaining_reference":
                continue
            key = source_value.upper()
            if key not in remaining_reference_cache:
                remaining_reference_cache[key] = _has_unquoted_source_reference(
                    source_value,
                    scratch_statements,
                    scratch_handlers,
                    declarations,
                )

    active_actions = [
        (category, source_value, action)
        for category, source_value, action in actions
        if not (
            action.get("when") == "remaining_reference"
            and statements is not None
            and not remaining_reference_cache.get(source_value.upper(), False)
        )
    ]

    existing_names = {
        str(item.name).removeprefix("@").casefold()
        for item in [*parameters, *declarations]
        if getattr(item, "name", None)
    }
    bindings = {}
    generated_declarations = []
    error_status_guards = []
    for category, source_value, action in active_actions:
        if action["type"] != "convert_error_status_guard":
            continue
        nonzero_patterns = action.get("nonzero_patterns", [])
        zero_patterns = action.get("zero_patterns", [])
        if not isinstance(nonzero_patterns, list) or not isinstance(zero_patterns, list):
            warnings.append(_action_warning(
                category,
                source_value,
                "convert_error_status_guard requires nonzero_patterns and zero_patterns",
            ))
            continue
        try:
            compiled_nonzero = [re.compile(str(p), re.IGNORECASE) for p in nonzero_patterns]
            compiled_zero = [re.compile(str(p), re.IGNORECASE) for p in zero_patterns]
        except re.error as exc:
            warnings.append(_action_warning(
                category, source_value, f"invalid convert_error_status_guard regex: {exc}"
            ))
            continue
        omit_actions = {
            str(item).strip().upper()
            for item in (action.get("omit_tx_actions_in_guard") or ["BEGIN", "COMMIT", "ROLLBACK"])
        }
        error_status_guards.append({
            "source_value": str(action.get("source_value") or source_value),
            "nonzero_patterns": compiled_nonzero,
            "zero_patterns": compiled_zero,
            "exception_clause": str(action.get("exception_clause") or "EXCEPTION WHEN OTHERS THEN"),
            "omit_tx_actions": omit_actions,
        })

    for category, source_value, action in active_actions:
        if action["type"] != "declare_variable":
            continue
        logical_name = str(action.get("name", "")).removeprefix("@").strip()
        data_type = str(action.get("data_type", "")).strip()
        initial_value = action.get("initial_value")
        if not logical_name or not data_type:
            warnings.append(_action_warning(
                category, source_value, "declare_variable requires name and data_type"
            ))
            continue

        actual_name = logical_name
        suffix = 2
        while actual_name.casefold() in existing_names:
            actual_name = f"{logical_name}_{suffix}"
            suffix += 1
        existing_names.add(actual_name.casefold())
        bindings[(source_value.upper(), logical_name.casefold())] = actual_name
        generated_declarations.append(VariableDeclaration(
            name=actual_name,
            data_type=data_type,
            initial_value=str(initial_value) if initial_value is not None else None,
            metadata={"generated_by": "database_mapping_action"},
        ))

    replacements = []
    captures = []
    depth_trackers = []
    for category, source_value, action in active_actions:
        action_type = action["type"]
        if action_type in {"declare_variable", "convert_error_status_guard"}:
            continue
        logical_name = str(action.get("target_variable", "")).removeprefix("@").strip()
        actual_name = bindings.get((source_value.upper(), logical_name.casefold()))
        if not actual_name:
            warnings.append(_action_warning(
                category, source_value,
                f"{action_type} references an undeclared target variable",
            ))
            continue
        if action_type == "replace_source_value":
            replacements.append((source_value, f"@{actual_name}"))
            continue
        if action_type == "track_transaction_depth":
            inc = action.get("increment_template")
            dec = action.get("decrement_template")
            rst = action.get("reset_template")
            if not (isinstance(inc, str) and isinstance(dec, str) and isinstance(rst, str)):
                warnings.append(_action_warning(
                    category,
                    source_value,
                    "track_transaction_depth requires increment_template, decrement_template, and reset_template",
                ))
                continue
            try:
                for tmpl in (inc, dec, rst):
                    tmpl.format(target_variable="target_variable")
            except (IndexError, KeyError, ValueError) as exc:
                warnings.append(_action_warning(category, source_value, f"invalid depth template: {exc}"))
                continue
            depth_trackers.append({
                "source_value": source_value,
                "variable_name": actual_name,
                "source_variable": f"@{actual_name}",
                "increment_template": inc,
                "decrement_template": dec,
                "reset_template": rst,
            })
            continue

        timing = str(action.get("timing", "")).casefold()
        template = action.get("statement_template")
        diagnostics_item = str(action.get("diagnostics_item", "")).strip()
        if timing != "before_read" or not isinstance(template, str) or not diagnostics_item:
            warnings.append(_action_warning(
                category,
                source_value,
                "capture_diagnostics requires timing=before_read, diagnostics_item, and statement_template",
            ))
            continue
        try:
            template.format(target_variable="target_variable", diagnostics_item=diagnostics_item)
        except (IndexError, KeyError, ValueError) as exc:
            warnings.append(_action_warning(category, source_value, f"invalid statement_template: {exc}"))
            continue
        captures.append({
            "source_variable": f"@{actual_name}",
            "variable_name": actual_name,
            "diagnostics_item": diagnostics_item,
            "statement_template": template,
            "timing": timing,
        })

    return MappingActionPlan(
        declarations=generated_declarations,
        replacements=replacements,
        captures=captures,
        guarded_statement_actions=guarded_statement_actions,
        warnings=warnings,
        transaction_depth_trackers=depth_trackers,
        error_status_guards=error_status_guards,
    )


def apply_declaration_replacements(declarations, plan: MappingActionPlan) -> None:
    """Apply configured source-value replacements to variable declarations in place."""
    for source_value, target in plan.replacements:
        for decl in declarations or ():
            if isinstance(getattr(decl, "initial_value", None), str):
                decl.initial_value = _replace_source_text(
                    decl.initial_value, source_value, target
                )
            if isinstance(getattr(decl, "query", None), str):
                decl.query = _replace_source_text(decl.query, source_value, target)


def apply_mapping_actions(statements, plan: MappingActionPlan, variable_names, *, declarations=None):
    """Apply configured guard cleanup, value replacements, and statement capture actions."""
    statements = deepcopy(statements)
    for action in plan.guarded_statement_actions:
        if action.get("type") == "remove_guarded_statement":
            statements, removed = _run_guarded_statement_action(statements, action)
            plan.guarded_statement_rewrite_applied = (
                plan.guarded_statement_rewrite_applied or removed
            )
            guard_source = str(action.get("guard_source", "")).strip()
            if removed and guard_source in plan.unapplied_required_guards:
                plan.unapplied_required_guards.remove(guard_source)
            elif (
                statements
                and not removed
                and not action.get("optional")
                and not plan.guarded_statement_rewrite_applied
                and guard_source
                and guard_source not in plan.unapplied_required_guards
            ):
                plan.unapplied_required_guards.append(guard_source)

    if plan.error_status_guards:
        statements, _ = _apply_error_status_guards(statements, plan.error_status_guards)

    for source_value, target in plan.replacements:
        _rewrite_source_value(statements, source_value, target)
    if declarations:
        apply_declaration_replacements(declarations, plan)

    for action in plan.captures:
        target_variable = variable_names[action["variable_name"].casefold()]
        statement_sql = action["statement_template"].format(
            target_variable=target_variable,
            diagnostics_item=action["diagnostics_item"],
        )
        statements = _inject_before_reference(
            statements,
            action["source_variable"],
            target_variable,
            statement_sql,
            action["timing"],
        )
    return statements


def get_identity_mapping_rules(source_mappings):
    """Return identity expressions explicitly enabled by mapping metadata."""
    rules = {}
    for category in ("SYSTEM_VARIABLE", "SEQUENCE"):
        for source, mapping in source_mappings.get(category, {}).items():
            metadata = mapping.get("metadata", {}) if isinstance(mapping, dict) else {}
            options = (
                metadata.get("handler_options", {})
                if isinstance(metadata, dict)
                else {}
            )
            if not isinstance(options, dict) or not options.get("identity_assignment"):
                continue
            normalized_source = " ".join(source.strip().upper().split())
            if normalized_source.endswith("()"):
                function_name = re.escape(normalized_source[:-2])
                argument_pattern = (
                    r"(?P<argument>'(?:''|[^'])*'|NULL)"
                    if options.get("identity_lookup")
                    in {"sequence_last_value", "dynamic_catalog_sequence"}
                    else ""
                )
                expression = (
                    function_name
                    + r"\s*\(\s*"
                    + argument_pattern
                    + r"\s*\)"
                )
            else:
                expression = re.escape(normalized_source)
            rules[normalized_source] = {
                "expression_pattern": expression,
                "options": options,
                "target": mapping.get("target"),
            }
    return rules


def match_identity_mapping_rule(expression, identity_rules):
    """Find the configured identity rule matching a source expression."""
    value = expression.strip()
    for name, rule in identity_rules.items():
        match = re.fullmatch(rule["expression_pattern"], value, re.IGNORECASE)
        if match:
            return name, rule, match
    return None


def get_sequence_value_config(source_mappings):
    """Load the NEXT VALUE FOR rule and its source-to-target sequence mappings."""
    rule = source_mappings.get("SEQUENCE", {}).get("NEXT VALUE FOR", {})
    metadata = rule.get("metadata", {}) if isinstance(rule, dict) else {}
    options = metadata.get("handler_options", {}) if isinstance(metadata, dict) else {}
    if not isinstance(options, dict) or not options.get("sequence_value"):
        return None
    category = str(options.get("sequence_mapping_category", "")).strip().upper()
    return {
        "options": options,
        "mappings": source_mappings.get(category, {}),
    }


def apply_identity_mapping(
    statements, source_mappings, variable_names, identity_rules=None
):
    """Resolve configured identity assignments or capture mapped identity columns."""
    identity_rules = identity_rules or get_identity_mapping_rules(source_mappings)
    warnings = []
    assignment_pattern = re.compile(
        r"(?is)^\s*SET\s+@?(?P<variable>[A-Za-z_][\w$]*)\s*=\s*"
        r"(?P<value>.+?)\s*;?\s*$"
    )

    def rewrite(items):
        rewritten = []
        previous_insert = None
        for statement in items:
            statement.body = rewrite(statement.body)
            statement.else_body = rewrite(statement.else_body)
            if isinstance(statement.attributes.get("catch_body"), list):
                statement.attributes["catch_body"] = rewrite(
                    statement.attributes["catch_body"]
                )

            if statement.statement_type == StatementKind.INSERT:
                previous_insert = statement
                rewritten.append(statement)
                continue

            if statement.statement_type == StatementKind.ASSIGNMENT:
                source_sql = str(
                    statement.original_sql
                    or statement.attributes.get("source_sql")
                    or ""
                )
                match = assignment_pattern.match(source_sql)
                if match:
                    identity_match = match_identity_mapping_rule(
                        match.group("value"), identity_rules
                    )
                    if identity_match is None:
                        rewritten.append(statement)
                        continue
                    identity_name, identity_rule, expression_match = identity_match
                    options = identity_rule["options"]
                    identity_category = str(
                        options.get("identity_mapping_category") or "IDENTITY_COLUMN"
                    ).strip().upper()
                    dynamic_strategy = str(
                        options.get("dynamic_strategy") or "lastval"
                    ).strip().casefold()
                    table_mappings = source_mappings.get(identity_category, {})
                    lookup = {
                        _normalize_table_name(source): mapping
                        for source, mapping in table_mappings.items()
                    }
                    variable_source = match.group("variable").casefold()
                    variable = variable_names.get(variable_source)
                    table = (
                        previous_insert.attributes.get("table")
                        if previous_insert is not None
                        else None
                    )
                    if isinstance(table, dict):
                        tbl_schema = str(table.get("schema") or "").strip()
                        tbl_name = str(table.get("name") or "").strip()
                        table = f"{tbl_schema}.{tbl_name}" if tbl_schema and tbl_name else tbl_name
                    table_key = _normalize_table_name(str(table or ""))
                    if options.get("identity_lookup") in {
                        "sequence_last_value",
                        "dynamic_catalog_sequence",
                    }:
                        table_literal = expression_match.groupdict().get("argument") or ""
                        if table_literal.strip().upper() == "NULL":
                            table_name = ""
                            table_key = ""
                            table = None
                        else:
                            table_name = (
                                table_literal[1:-1].replace("''", "'")
                                if len(table_literal) >= 2
                                else ""
                            )
                            table_key = _normalize_table_name(table_name)
                            table = table_name
                    mapping = lookup.get(table_key) if table_key else None
                    if mapping is None and "." in table_key:
                        # Permit an unqualified metadata key only when it is
                        # unique, avoiding accidental cross-schema matches.
                        unqualified = table_key.rsplit(".", 1)[-1]
                        matches = [
                            value
                            for key, value in lookup.items()
                            if key.rsplit(".", 1)[-1] == unqualified
                        ]
                        mapping = matches[0] if len(matches) == 1 else None

                    identity_column = None
                    if isinstance(mapping, dict):
                        metadata = mapping.get("metadata", {})
                        identity_column = (
                            metadata.get("identity_column")
                            if isinstance(metadata, dict)
                            else None
                        ) or mapping.get("target")

                    target_expression = identity_rule.get("target")
                    identity_lookup = options.get("identity_lookup")
                    if identity_lookup in {
                        "sequence_last_value",
                        "dynamic_catalog_sequence",
                    }:
                        table_literal = (expression_match.groupdict().get("argument") or "").strip()
                        if variable and table_literal.upper() == "NULL":
                            statement.metadata = {
                                **statement.metadata,
                                "conversion_status": "mapped_identity_sequence_lookup",
                                "identity_assignment": {
                                    "kind": "ident_current_null",
                                    "variable": variable,
                                    "options": options,
                                },
                            }
                            rewritten.append(statement)
                            continue
                        parsed_table = (
                            table_literal[1:-1].replace("''", "'")
                            if len(table_literal) >= 2
                            else ""
                        )
                        if variable and parsed_table.strip():
                            try:
                                parse_table_catalog_parts(parsed_table)
                                valid_table_ref = True
                            except FunctionHandlerError:
                                valid_table_ref = False
                            if valid_table_ref and options.get("sequences_catalog"):
                                statement.metadata = {
                                    **statement.metadata,
                                    "conversion_status": "mapped_identity_sequence_lookup",
                                    "identity_assignment": {
                                        "kind": "ident_current_lookup",
                                        "variable": variable,
                                        "table": parsed_table,
                                        "options": options,
                                    },
                                }
                                warnings.append({
                                    "code": "IDENTITY_TABLE_WIDE_SEMANTIC_DIFFERENCE",
                                    "identity_function": identity_name,
                                    "construct": identity_name,
                                    "table": parsed_table,
                                    "source_variable": match.group("variable"),
                                    "message": (
                                        f"{identity_name} resolves {parsed_table!r} dynamically via "
                                        "pg_catalog.pg_sequences.last_value for table-wide, "
                                        "cross-session values (NULL when uninitialized); unowned "
                                        "custom DEFAULT sequences and sequence cache increments differ."
                                    ),
                                    "location": (
                                        str(statement.location)
                                        if statement.location is not None
                                        else "unknown"
                                    ),
                                })
                                rewritten.append(statement)
                                continue

                        field_name = options.get("sequence_metadata_field")
                        sequence_name = None
                        if isinstance(mapping, dict) and isinstance(field_name, str):
                            identity_metadata = mapping.get("metadata", {})
                            if isinstance(identity_metadata, dict):
                                sequence_name = identity_metadata.get(field_name)
                        target_template = options.get("target_template")
                        if (
                            variable
                            and isinstance(sequence_name, str)
                            and isinstance(target_template, str)
                            and "{variable}" in target_template
                            and "{sequence_name}" in target_template
                            and re.fullmatch(
                                r"[A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)*",
                                sequence_name.strip(),
                            )
                        ):
                            statement.metadata = {
                                **statement.metadata,
                                "conversion_status": "mapped_identity_sequence_lookup",
                                "identity_assignment": {
                                    "kind": "ident_current_static",
                                    "variable": variable,
                                    "sequence_name": sequence_name.strip(),
                                    "options": options,
                                },
                            }
                            rewritten.append(statement)
                            continue

                    if (
                        dynamic_strategy in {"returning_first", "returning_only"}
                        and previous_insert is not None
                        and variable
                        and isinstance(identity_column, str)
                        and identity_column.strip()
                        and not previous_insert.attributes.get("output_into")
                        and not previous_insert.attributes.get("dml_output")
                        and not re.search(
                            r"\bRETURNING\b",
                            str(previous_insert.metadata.get("postgres_sql") or ""),
                            re.IGNORECASE,
                        )
                    ):
                        captures = previous_insert.attributes.setdefault(
                            "identity_returning", []
                        )
                        capture = {
                            "column": identity_column.strip(),
                            "variable": variable,
                        }
                        if capture not in captures:
                            captures.append(capture)
                        # Captured directly by INSERT ... RETURNING ... INTO.
                        continue

                    if (
                        variable
                        and dynamic_strategy == "trigger_aware_lastval"
                        and identity_lookup is None
                        and isinstance(target_expression, str)
                        and target_expression.strip()
                    ):
                        table_ref = str(table).strip() if isinstance(table, str) and table.strip() else None
                        if table_ref is not None:
                            try:
                                parse_table_catalog_parts(table_ref)
                            except FunctionHandlerError:
                                table_ref = None
                        statement.metadata = {
                            **statement.metadata,
                            "conversion_status": "mapped_identity_trigger_aware_lastval",
                            "identity_assignment": {
                                "kind": "trigger_aware_identity",
                                "variable": variable,
                                "table": table_ref,
                                "expression": target_expression.strip(),
                                "options": options,
                            },
                        }
                        warnings.append({
                            "code": "IDENTITY_TRIGGER_SEMANTIC_DIFFERENCE",
                            "identity_function": identity_name,
                            "construct": identity_name,
                            "table": str(table or "unknown"),
                            "source_variable": match.group("variable"),
                            "message": (
                                f"{identity_name} resolves trigger-aware session identity from "
                                "database metadata: uses LASTVAL() when an INSERT trigger exists, "
                                "or CURRVAL() on the table identity sequence otherwise."
                            ),
                            "location": (
                                str(statement.location)
                                if statement.location is not None
                                else "unknown"
                            ),
                        })
                        rewritten.append(statement)
                        continue

                    fallback_target = options.get("fallback_target")
                    if (
                        variable
                        and dynamic_strategy == "returning_first"
                        and isinstance(fallback_target, str)
                        and fallback_target.strip()
                    ):
                        statement.metadata = {
                            **statement.metadata,
                            "conversion_status": "mapped_identity_scope_fallback",
                            "identity_assignment": {
                                "kind": "guarded_fallback",
                                "variable": variable,
                                "identity_name": identity_name,
                                "table": str(table or "target table"),
                                "expression": fallback_target.strip(),
                                "options": options,
                            },
                        }
                        warnings.append({
                            "code": "IDENTITY_SCOPE_FALLBACK_SEMANTIC_DIFFERENCE",
                            "identity_function": identity_name,
                            "construct": identity_name,
                            "table": str(table or "unknown"),
                            "source_variable": match.group("variable"),
                            "message": (
                                f"Could not resolve IDENTITY_COLUMN metadata for {table!r} to emit "
                                "INSERT ... RETURNING; fell back to DB-configured guarded expression."
                            ),
                            "location": (
                                str(statement.location)
                                if statement.location is not None
                                else "unknown"
                            ),
                        })
                        rewritten.append(statement)
                        continue

                    if (
                        variable
                        and dynamic_strategy == "lastval"
                        and identity_lookup is None
                        and isinstance(target_expression, str)
                        and target_expression.strip()
                    ):
                        statement.metadata = {
                            **statement.metadata,
                            "conversion_status": "mapped_identity_value",
                            "identity_assignment": {
                                "kind": "direct_expression",
                                "variable": variable,
                                "expression": target_expression.strip(),
                                "options": options,
                            },
                        }
                        rewritten.append(statement)
                        continue

                    if (
                        previous_insert is not None
                        and variable
                        and isinstance(identity_column, str)
                        and identity_column.strip()
                    ):
                        captures = previous_insert.attributes.setdefault(
                            "identity_returning", []
                        )
                        capture = {
                            "column": identity_column.strip(),
                            "variable": variable,
                        }
                        if capture not in captures:
                            captures.append(capture)
                        # The identity is now captured by INSERT ... RETURNING.
                        continue

                    message = (
                        f"Could not resolve configured sequence metadata for {table!r}."
                        if options.get("identity_lookup") == "sequence_last_value"
                        else (
                            f"Could not associate {identity_name} with a preceding "
                            "INSERT and resolve that table's identity column from "
                            "IDENTITY_COLUMN metadata."
                        )
                    )
                    warnings.append({
                        "code": "IDENTITY_COLUMN_MAPPING_NOT_FOUND",
                        "identity_function": identity_name,
                        "table": str(table or "unknown"),
                        "source_variable": match.group("variable"),
                        "message": message,
                        "location": (
                            str(statement.location)
                            if statement.location is not None
                            else "unknown"
                        ),
                    })
                    rewritten.append(statement)
                    continue

            rewritten.append(statement)
        return rewritten

    return rewrite(statements), warnings


def _normalize_table_name(value: str) -> str:
    without_identifier_quotes = re.sub(r'[\[\]"]', "", value)
    return re.sub(r"\s+", "", without_identifier_quotes.strip("; ")).casefold()


def statement_produces_result_cursor(
    statement: Statement,
    dynamic_query_returns_rows: bool | None = None,
) -> bool:
    """Return True when a statement opens/returns a PostgreSQL REF CURSOR result set."""
    if (
        statement.metadata.get("catch_before_throw_cursor_suppressed")
        or statement.metadata.get("catch_before_throw_diagnostic_folded")
    ):
        return False
    if statement.statement_type == StatementKind.SELECT and (
        statement.intent or statement.attributes.get("intent")
    ) == SelectIntent.RESULT_SET.value:
        return True
    merge_sql = statement.metadata.get("postgres_sql")
    if (
        statement.statement_type == StatementKind.MERGE
        and isinstance(merge_sql, str)
        and re.search(r"\bRETURNING\b", merge_sql, re.IGNORECASE)
    ):
        return True
    if bool(statement.attributes.get("dml_output")):
        return True
    dynamic_context = statement.attributes.get("dynamic_sql_context")
    dynamic_parameters = (
        dynamic_context.get("parameters", [])
        if isinstance(dynamic_context, dict)
        else []
    )
    return (
        statement.statement_type == StatementKind.DYNAMIC_SQL
        and isinstance(statement.attributes.get("dynamic_sql_variable"), str)
        and not any(parameter.get("output") for parameter in dynamic_parameters)
        and dynamic_query_returns_rows is not False
    )


_XACT_STATE_ROLLBACK_GUARD = re.compile(
    r"\bXACT_STATE\s*\(\s*\)\s*(?:=\s*-1|<>\s*0|!=\s*0)",
    re.IGNORECASE,
)


def remove_xact_state_catch_guards(statements):
    """Remove pure CATCH rollback guards on XACT_STATE() (-1 or <> 0)."""
    return _remove_catch_guarded_statements(
        statements,
        "XACT_STATE()",
        "ROLLBACK",
        guard_matcher=lambda condition: bool(_XACT_STATE_ROLLBACK_GUARD.search(condition)),
    )


def _col_expression_text(col: dict) -> str:
    if col.get("kind") == "COLUMN":
        base = f"{col['table']}.{col['name']}" if col.get("table") else str(col.get("name", ""))
    else:
        base = str(col.get("source_text", ""))
    alias = col.get("alias")
    return f"{base} AS {alias}" if alias else base


def _replace_select_projection(sql: str, new_projection: str) -> str:
    """Replace the column projection list in a SELECT SQL string safely."""
    prefix_match = re.match(r"^(\s*SELECT\s+(?:DISTINCT\s+)?)", sql, re.IGNORECASE)
    if not prefix_match:
        return f"SELECT {new_projection}"
    start = prefix_match.end()
    depth = 0
    in_single = False
    in_double = False
    in_bracket = False
    i = start
    end = len(sql)
    stop_kw = re.compile(r"^(?:FROM|WHERE|GROUP|HAVING|ORDER|OPTION|FOR)\b", re.IGNORECASE)
    while i < len(sql):
        ch = sql[i]
        if in_single:
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        elif in_double:
            if ch == '"':
                if i + 1 < len(sql) and sql[i + 1] == '"':
                    i += 2
                    continue
                in_double = False
        elif in_bracket:
            if ch == "]":
                in_bracket = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "[":
                in_bracket = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == ";":
                end = i
                break
            elif depth == 0 and (i == start or not sql[i - 1].isalnum() and sql[i - 1] != "_"):
                if stop_kw.match(sql[i:]):
                    end = i
                    break
        i += 1
    tail = sql[end:].lstrip()
    if tail and not tail.startswith(";"):
        return f"{sql[:start]}{new_projection} {tail}"
    return f"{sql[:start]}{new_projection}{tail}"


def handle_unsupported_transaction_metadata(statements, declarations=None) -> dict[str, bool]:
    """Handle unsupported @@TRANCOUNT and CATCH-only XACT_STATE() metadata explicitly.

    Instead of inventing fake transaction counters or assigning NULL to
    represent SQL Server transaction metadata, omits unsupported assignments,
    marks unsupported diagnostic projections cleanly, preserves PostgreSQL-native
    error context metadata, and records diagnostic role flags for warnings.
    """
    trancount_re = re.compile(r"(?<![\w$@#])@@TRANCOUNT(?![\w$])", re.IGNORECASE)
    xact_re = re.compile(r"\bXACT_STATE\s*\(\s*\)", re.IGNORECASE)
    err_num_re = re.compile(r"\bERROR_NUMBER\s*\(\s*\)", re.IGNORECASE)
    err_line_re = re.compile(r"\bERROR_LINE\s*\(\s*\)", re.IGNORECASE)
    err_msg_re = re.compile(r"\bERROR_MESSAGE\s*\(\s*\)", re.IGNORECASE)
    err_sev_re = re.compile(r"\bERROR_SEVERITY\s*\(\s*\)", re.IGNORECASE)
    err_state_re = re.compile(r"\bERROR_STATE\s*\(\s*\)", re.IGNORECASE)
    assign_re = re.compile(
        r"^\s*SET\s+@([A-Za-z_][\w$]*)\s*=\s*(.+?)\s*;?\s*$",
        re.IGNORECASE | re.DOTALL,
    )

    unsupported_tx_vars: dict[str, str] = {}
    unsupported_error_vars: dict[str, str] = {}
    tentative_error_assignments: list[tuple[str, Statement]] = []
    error_line_vars: set[str] = set()
    error_message_vars: set[str] = set()
    report = {
        "has_trancount_metadata": False,
        "has_catch_xact_state_metadata": False,
        "has_error_line": False,
        "has_catch_error_number": False,
        "has_error_severity": False,
        "has_error_state": False,
    }

    def match_tx_construct(expr: str, in_catch: bool) -> str | None:
        cleaned = expr.strip().rstrip(";").strip()
        if re.fullmatch(r"@@TRANCOUNT", cleaned, re.IGNORECASE):
            return "@@TRANCOUNT"
        if in_catch and re.fullmatch(r"XACT_STATE\s*\(\s*\)", cleaned, re.IGNORECASE):
            return "XACT_STATE()"
        return None

    def match_unavailable_error_construct(expr: str, in_catch: bool) -> str | None:
        if not in_catch:
            return None
        cleaned = expr.strip().rstrip(";").strip()
        if re.fullmatch(r"ERROR_SEVERITY\s*\(\s*\)", cleaned, re.IGNORECASE):
            return "ERROR_SEVERITY()"
        if re.fullmatch(r"ERROR_STATE\s*\(\s*\)", cleaned, re.IGNORECASE):
            return "ERROR_STATE()"
        return None

    def resolve_unavailable_error_construct(expr: str, in_catch: bool) -> str | None:
        direct = match_unavailable_error_construct(expr, in_catch)
        if direct:
            return direct
        if in_catch:
            var_match = re.fullmatch(r"@([A-Za-z_][\w$]*)", expr.strip())
            if var_match:
                return unsupported_error_vars.get(var_match.group(1).casefold())
        return None

    def expr_unsupported_construct(expr: str, in_catch: bool) -> str | None:
        direct = match_tx_construct(expr, in_catch)
        if direct:
            return direct
        if trancount_re.search(expr):
            return "@@TRANCOUNT"
        if in_catch and xact_re.search(expr):
            return "XACT_STATE()"
        var_match = re.fullmatch(r"@([A-Za-z_][\w$]*)", expr.strip())
        if var_match:
            return unsupported_tx_vars.get(var_match.group(1).casefold())
        return None

    # Pass 1: inspect top-level procedure declarations & collect pure initializers
    for decl in declarations or ():
        if not isinstance(decl, VariableDeclaration):
            continue
        init_val = getattr(decl, "initial_value", None)
        if not isinstance(init_val, str):
            continue
        construct = match_tx_construct(init_val, in_catch=False)
        if construct:
            clean = str(decl.name).removeprefix("@").casefold()
            unsupported_tx_vars[clean] = construct
            decl.initial_value = None
            report["has_trancount_metadata"] = True

    # Pass 2: walk statements tracking CATCH scope and folded pre-THROW SELECTs
    def process_list(items: list[Statement], *, in_catch: bool, before_throw: bool = False) -> None:
        for stmt in items:
            if stmt.statement_type == StatementKind.DECLARE:
                for decl in stmt.attributes.get("declarations", []):
                    if not isinstance(decl, VariableDeclaration):
                        continue
                    init_val = getattr(decl, "initial_value", None)
                    if not isinstance(init_val, str):
                        continue
                    construct = match_tx_construct(init_val, in_catch=in_catch)
                    if construct:
                        clean = str(decl.name).removeprefix("@").casefold()
                        unsupported_tx_vars[clean] = construct
                        decl.initial_value = None
                        if construct == "@@TRANCOUNT":
                            report["has_trancount_metadata"] = True
                        else:
                            report["has_catch_xact_state_metadata"] = True
                continue

            if stmt.statement_type == StatementKind.ASSIGNMENT:
                src = str(stmt.attributes.get("source_sql") or stmt.original_sql or "")
                m = assign_re.fullmatch(src)
                if m:
                    var_name = m.group(1)
                    rhs = m.group(2).strip()
                    construct = match_tx_construct(rhs, in_catch=in_catch)
                    if construct:
                        unsupported_tx_vars[var_name.casefold()] = construct
                        stmt.metadata = {
                            **stmt.metadata,
                            "omitted_tx_metadata_comment": (
                                f"-- Unsupported SQL Server {construct} assignment "
                                f"(@{var_name} := {construct}) omitted: PostgreSQL has no equivalent."
                            ),
                            "postgres_sql": "",
                        }
                        if construct == "@@TRANCOUNT":
                            report["has_trancount_metadata"] = True
                        else:
                            report["has_catch_xact_state_metadata"] = True
                        continue
                    if in_catch and err_line_re.search(rhs):
                        error_line_vars.add(var_name.casefold())
                        report["has_error_line"] = True
                        stmt.metadata = {
                            **stmt.metadata,
                            "pg_context_line_comment": True,
                        }
                    if in_catch and err_msg_re.search(rhs):
                        error_message_vars.add(var_name.casefold())
                    unavailable_err = match_unavailable_error_construct(rhs, in_catch=in_catch)
                    if unavailable_err:
                        unsupported_error_vars[var_name.casefold()] = unavailable_err
                        stmt.metadata = {
                            **stmt.metadata,
                            "omitted_tx_metadata_comment": (
                                f"-- Unsupported SQL Server {unavailable_err} assignment "
                                f"(@{var_name} := {unavailable_err}) omitted: PostgreSQL has no equivalent."
                            ),
                            "postgres_sql": "",
                        }
                        tentative_error_assignments.append((var_name.casefold(), stmt))
                        if unavailable_err == "ERROR_SEVERITY()":
                            report["has_error_severity"] = True
                        else:
                            report["has_error_state"] = True
                        continue

            if (
                in_catch
                and getattr(stmt, "parser_rule", None) == "Raiseerror_statementContext"
            ):
                sev_raw = str(stmt.attributes.get("raiserror_severity") or "").strip()
                sev_construct = resolve_unavailable_error_construct(sev_raw, in_catch=True)
                if sev_construct:
                    stmt.metadata = {
                        **stmt.metadata,
                        "raiserror_unavailable_severity": True,
                    }
                    if sev_construct == "ERROR_SEVERITY()":
                        report["has_error_severity"] = True
                    else:
                        report["has_error_state"] = True
                state_raw = str(stmt.attributes.get("raiserror_state") or "").strip()
                state_construct = resolve_unavailable_error_construct(state_raw, in_catch=True)
                if state_construct:
                    stmt.metadata = {
                        **stmt.metadata,
                        "raiserror_unavailable_state": True,
                    }
                    if state_construct == "ERROR_SEVERITY()":
                        report["has_error_severity"] = True
                    else:
                        report["has_error_state"] = True
                arg_unavail: dict[int, str] = {}
                for idx_arg, raw_arg in enumerate(stmt.attributes.get("raiserror_args", []) or []):
                    arg_s = str(raw_arg).strip()
                    if re.fullmatch(r"ERROR_NUMBER\s*\(\s*\)", arg_s, re.IGNORECASE):
                        stmt.metadata = {
                            **stmt.metadata,
                            "raiserror_catch_error_number": True,
                        }
                        report["has_catch_error_number"] = True
                    arg_construct = resolve_unavailable_error_construct(arg_s, in_catch=True)
                    if arg_construct:
                        arg_unavail[idx_arg] = arg_construct
                        if arg_construct == "ERROR_SEVERITY()":
                            report["has_error_severity"] = True
                        else:
                            report["has_error_state"] = True
                if arg_unavail:
                    stmt.metadata = {
                        **stmt.metadata,
                        "raiserror_arg_unavailable_map": arg_unavail,
                    }

            if stmt.statement_type == StatementKind.SELECT:
                cols = stmt.attributes.get("columns", [])
                kept_cols = []
                omitted_labels = []
                all_rewritten_cols = []
                has_unsupported_col = False

                for col in cols:
                    if not isinstance(col, dict):
                        kept_cols.append(col)
                        continue
                    raw_expr = (
                        str(col.get("source_text", ""))
                        if col.get("kind") == "EXPRESSION"
                        else f"@{col['name']}" if str(col.get("name", "")).startswith("@") else ""
                    )
                    # Tag diagnostic role when inside CATCH
                    if in_catch:
                        stripped = raw_expr.strip()
                        var_ref = stripped[1:].casefold() if stripped.startswith("@") and not stripped.startswith("@@") else None
                        if err_num_re.search(stripped):
                            col["diag_role"] = "error_number"
                            if before_throw:
                                report["has_catch_error_number"] = True
                        elif err_line_re.search(stripped) or (var_ref and var_ref in error_line_vars):
                            col["diag_role"] = "error_line"
                            report["has_error_line"] = True
                        elif err_msg_re.search(stripped) or (var_ref and var_ref in error_message_vars):
                            col["diag_role"] = "error_message"
                        elif err_sev_re.search(stripped) or (
                            var_ref and unsupported_error_vars.get(var_ref) == "ERROR_SEVERITY()"
                        ):
                            col["diag_role"] = "error_severity"
                            report["has_error_severity"] = True
                        elif err_state_re.search(stripped) or (
                            var_ref and unsupported_error_vars.get(var_ref) == "ERROR_STATE()"
                        ):
                            col["diag_role"] = "error_state"
                            report["has_error_state"] = True

                    construct = expr_unsupported_construct(raw_expr, in_catch) if raw_expr else None
                    if construct:
                        has_unsupported_col = True
                        col["unsupported_tx_metadata"] = construct
                        if construct == "@@TRANCOUNT":
                            report["has_trancount_metadata"] = True
                        else:
                            report["has_catch_xact_state_metadata"] = True
                        label = str(col.get("alias") or raw_expr)
                        omitted_labels.append(f"{label} ({construct})")
                        notice = (
                            f"'UNSUPPORTED_IN_POSTGRESQL: SQL Server {construct} "
                            f"has no PostgreSQL equivalent'::TEXT"
                        )
                        rewritten = dict(col)
                        rewritten["kind"] = "EXPRESSION"
                        rewritten["source_text"] = notice
                        all_rewritten_cols.append(rewritten)
                    else:
                        kept_cols.append(col)
                        all_rewritten_cols.append(col)

                if before_throw:
                    stmt.metadata = {
                        **stmt.metadata,
                        "skip_sqlglot_for_folded_catch_select": True,
                    }
                elif has_unsupported_col:
                    if kept_cols:
                        stmt.attributes["columns"] = kept_cols
                        stmt.metadata = {
                            **stmt.metadata,
                            "omitted_tx_metadata_columns": omitted_labels,
                        }
                        if isinstance(stmt.original_sql, str):
                            stmt.original_sql = _replace_select_projection(
                                stmt.original_sql,
                                ", ".join(_col_expression_text(c) for c in kept_cols),
                            )
                    else:
                        stmt.attributes["columns"] = all_rewritten_cols
                        if isinstance(stmt.original_sql, str):
                            stmt.original_sql = _replace_select_projection(
                                stmt.original_sql,
                                ", ".join(_col_expression_text(c) for c in all_rewritten_cols),
                            )

            if (
                stmt.statement_type == StatementKind.EXCEPTION
                and stmt.attributes.get("handler_type") == "TRY_CATCH"
            ):
                process_list(stmt.body, in_catch=in_catch, before_throw=False)
                c_body = stmt.attributes.get("catch_body", [])
                throw_seen = False
                before_throw_indices: set[int] = set()
                for rev_idx in range(len(c_body) - 1, -1, -1):
                    c_stmt = c_body[rev_idx]
                    if (
                        c_stmt.statement_type == StatementKind.EXCEPTION
                        and getattr(c_stmt, "parser_rule", None)
                        in {"Throw_statementContext", "Raiseerror_statementContext"}
                    ):
                        throw_seen = True
                    elif throw_seen:
                        before_throw_indices.add(rev_idx)
                for idx_c, c_stmt in enumerate(c_body):
                    process_list([c_stmt], in_catch=True, before_throw=(idx_c in before_throw_indices))
                continue

            if stmt.body:
                process_list(stmt.body, in_catch=in_catch, before_throw=before_throw)
            if stmt.else_body:
                process_list(stmt.else_body, in_catch=in_catch, before_throw=before_throw)

    process_list(statements, in_catch=False, before_throw=False)

    # Pass 3: prune declarations of unsupported variables that are no longer referenced anywhere active
    if (unsupported_tx_vars or unsupported_error_vars) and declarations is not None:
        referenced_vars: set[str] = set()
        var_ref_re = re.compile(r"(?<![\w$@#])@([A-Za-z_][\w$]*)(?![\w$])")

        def collect_active_refs(stmts: list[Statement]) -> None:
            for st in stmts:
                if (
                    st.metadata.get("omitted_tx_metadata_comment")
                    or st.metadata.get("skip_sqlglot_for_folded_catch_select")
                ):
                    continue
                if st.statement_type == StatementKind.DECLARE:
                    continue
                if getattr(st, "parser_rule", None) == "Raiseerror_statementContext" and (
                    st.metadata.get("raiserror_unavailable_severity")
                    or st.metadata.get("raiserror_unavailable_state")
                    or st.metadata.get("raiserror_arg_unavailable_map")
                ):
                    if not st.metadata.get("raiserror_unavailable_severity"):
                        sev_text = st.attributes.get("raiserror_severity")
                        if isinstance(sev_text, str):
                            for m in var_ref_re.finditer(sev_text):
                                referenced_vars.add(m.group(1).casefold())
                    msg_text = st.attributes.get("raiserror_message")
                    if isinstance(msg_text, str):
                        for m in var_ref_re.finditer(msg_text):
                            referenced_vars.add(m.group(1).casefold())
                    unavail_map = st.metadata.get("raiserror_arg_unavailable_map") or {}
                    for idx_arg, raw_arg in enumerate(st.attributes.get("raiserror_args", []) or []):
                        if idx_arg not in unavail_map and isinstance(raw_arg, str):
                            for m in var_ref_re.finditer(raw_arg):
                                referenced_vars.add(m.group(1).casefold())
                elif st.statement_type not in {
                    StatementKind.BLOCK,
                    StatementKind.EXCEPTION,
                    StatementKind.IF,
                    StatementKind.LOOP,
                }:
                    for text_val in (
                        st.original_sql,
                        st.attributes.get("source_sql"),
                    ):
                        if isinstance(text_val, str):
                            for m in var_ref_re.finditer(text_val):
                                referenced_vars.add(m.group(1).casefold())
                else:
                    cond = st.attributes.get("condition")
                    if isinstance(cond, str):
                        for m in var_ref_re.finditer(cond):
                            referenced_vars.add(m.group(1).casefold())
                for col in st.attributes.get("columns", []) or []:
                    if isinstance(col, dict):
                        for key in ("source_text", "name"):
                            val = col.get(key)
                            if isinstance(val, str):
                                for m in var_ref_re.finditer(val):
                                    referenced_vars.add(m.group(1).casefold())
                if st.body:
                    collect_active_refs(st.body)
                if st.else_body:
                    collect_active_refs(st.else_body)
                if "catch_body" in st.attributes:
                    collect_active_refs(st.attributes["catch_body"])

        collect_active_refs(statements)
        for err_var, err_stmt in tentative_error_assignments:
            if err_var in referenced_vars:
                err_stmt.metadata.pop("omitted_tx_metadata_comment", None)
                err_stmt.metadata.pop("postgres_sql", None)
        dead_vars = {
            v for v in (set(unsupported_tx_vars) | set(unsupported_error_vars))
            if v not in referenced_vars
        }
        if dead_vars:
            declarations[:] = [
                d
                for d in declarations
                if not (
                    isinstance(d, VariableDeclaration)
                    and str(d.name).removeprefix("@").casefold() in dead_vars
                )
            ]

            def prune_declare_stmts(stmts: list[Statement]) -> None:
                for st in stmts:
                    if st.statement_type == StatementKind.DECLARE:
                        decls = st.attributes.get("declarations", [])
                        st.attributes["declarations"] = [
                            d
                            for d in decls
                            if not (
                                isinstance(d, VariableDeclaration)
                                and str(d.name).removeprefix("@").casefold() in dead_vars
                            )
                        ]
                    if st.body:
                        prune_declare_stmts(st.body)
                    if st.else_body:
                        prune_declare_stmts(st.else_body)
                    if "catch_body" in st.attributes:
                        prune_declare_stmts(st.attributes["catch_body"])

            prune_declare_stmts(statements)

    return report


def _remove_catch_guarded_statements(
    statements, guard_source, statement_keyword, guard_matcher=None
):
    """Remove statements made redundant by the target exception handling model."""
    matcher = guard_matcher or (
        lambda condition: bool(re.search(re.escape(guard_source), condition, re.IGNORECASE))
    )
    removed_any = False
    result = []
    for statement in statements:
        attrs = statement.attributes
        if attrs.get("handler_type") == "TRY_CATCH":
            catch_body = attrs.get("catch_body", [])
            rewritten, removed, removed_index = _rewrite_guard_list_with_position(
                catch_body, matcher, statement_keyword
            )
            attrs["catch_body"] = rewritten
            if removed:
                meta = {**statement.metadata, "catch_had_rollback": True}
                if removed_index is not None and "catch_rollback_index" not in meta:
                    meta["catch_rollback_index"] = removed_index
                statement.metadata = meta
            removed_any = removed_any or removed
        statement.body, removed = _remove_catch_guarded_statements(
            statement.body, guard_source, statement_keyword, guard_matcher=matcher
        )
        removed_any = removed_any or removed
        statement.else_body, removed = _remove_catch_guarded_statements(
            statement.else_body, guard_source, statement_keyword, guard_matcher=matcher
        )
        removed_any = removed_any or removed
        result.append(statement)
    return result, removed_any


def _rewrite_guard_list(statements, matcher, statement_keyword):
    rewritten, removed, _ = _rewrite_guard_list_with_position(
        statements, matcher, statement_keyword
    )
    return rewritten, removed


def _rewrite_guard_list_with_position(statements, matcher, statement_keyword):
    result = []
    removed_any = False
    first_removed_index = None
    for statement in statements:
        condition = str(
            statement.attributes.get("condition") or statement.original_sql or ""
        )
        if (
            statement.statement_type == StatementKind.IF
            and matcher(condition)
            and statement.body
            and not statement.else_body
        ):
            if all(_is_statement_only(item, statement_keyword) for item in statement.body):
                removed_any = True
                if first_removed_index is None:
                    first_removed_index = len(result)
                continue
            stripped_body, stripped = _strip_leading_matching_statements(
                statement.body, statement_keyword
            )
            if stripped and stripped_body:
                removed_any = True
                if first_removed_index is None:
                    first_removed_index = len(result)
                result.extend(stripped_body)
                continue
        statement.body, removed, _ = _rewrite_guard_list_with_position(
            statement.body, matcher, statement_keyword
        )
        removed_any = removed_any or removed
        statement.else_body, removed, _ = _rewrite_guard_list_with_position(
            statement.else_body, matcher, statement_keyword
        )
        removed_any = removed_any or removed
        if "catch_body" in statement.attributes:
            statement.attributes["catch_body"], removed, _ = _rewrite_guard_list_with_position(
                statement.attributes["catch_body"], matcher, statement_keyword
            )
            removed_any = removed_any or removed
        result.append(statement)
    return result, removed_any, first_removed_index


def _strip_leading_matching_statements(statements, keyword):
    """Strip ROLLBACK statements bundled with trailing logic (e.g. THROW) in a CATCH IF."""
    flattened = []
    for item in statements:
        if item.statement_type == StatementKind.BLOCK:
            flattened.extend(item.body)
        else:
            flattened.append(item)
    kept = []
    removed = False
    for item in flattened:
        if _is_statement_only(item, keyword):
            removed = True
        else:
            kept.append(item)
    return kept, removed


def _is_statement_only(statement, keyword):
    if statement.statement_type == StatementKind.BLOCK:
        return bool(statement.body) and all(
            _is_statement_only(item, keyword) for item in statement.body
        )
    if statement.statement_type == StatementKind.TRANSACTION:
        source = str(statement.attributes.get("source_sql", statement.original_sql or ""))
        return bool(re.match(rf"\s*{re.escape(keyword)}\b", source, re.IGNORECASE))
    return False


def _run_guarded_statement_action(statements, action):
    guard_pattern = action.get("guard_pattern")
    guard_matcher = None
    if guard_pattern:
        compiled = re.compile(str(guard_pattern), re.IGNORECASE)
        guard_matcher = lambda condition, regex=compiled: bool(regex.search(condition))
    return _remove_catch_guarded_statements(
        statements,
        action["guard_source"],
        action["statement_keyword"],
        guard_matcher=guard_matcher,
    )


def _has_unquoted_source_reference(
    source_value: str, statements, exception_handlers, declarations
) -> bool:
    sentinel = "__SP_MIGRATION_REF_CHECK__"

    def contains_unquoted(value) -> bool:
        if isinstance(value, str):
            return _replace_source_text(value, source_value, sentinel) != value
        if isinstance(value, dict):
            return any(contains_unquoted(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return any(contains_unquoted(item) for item in value)
        if is_dataclass(value):
            return any(
                contains_unquoted(getattr(value, field_.name))
                for field_ in fields(value)
            )
        return False

    if statements and contains_unquoted(statements):
        return True
    if exception_handlers and contains_unquoted(exception_handlers):
        return True
    for decl in declarations or ():
        if contains_unquoted(getattr(decl, "initial_value", None)):
            return True
        if contains_unquoted(getattr(decl, "query", None)):
            return True
    return False


def _action_warning(category: str, source_value: str, message: str) -> dict[str, str]:
    return {
        "code": "DATABASE_MAPPING_REQUIRES_REVIEW",
        "construct": source_value,
        "category": category,
        "message": message,
    }


def _is_error_guard_wrappable(statement: Statement) -> bool:
    if statement.metadata.get("skip_generation"):
        return False
    if statement.statement_type in {StatementKind.DECLARE, StatementKind.TRANSACTION}:
        return False
    if (
        statement.statement_type == StatementKind.EXCEPTION
        and statement.attributes.get("handler_type") == "ERROR_STATUS_GUARD"
    ):
        return False
    return True


def _rewrite_unquoted_regex(value: str, pattern: re.Pattern, replacement: str) -> str:
    protected = re.compile(
        r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\[(?:[^\]]|\]\])*\]"
        r"|--[^\r\n]*|/\*[\s\S]*?\*/"
    )
    quoted = protected.findall(value)
    parts = protected.split(value)
    result = []
    for index, part in enumerate(parts):
        result.append(pattern.sub(lambda _: replacement, part) if index % 2 == 0 else part)
        if index < len(quoted):
            result.append(quoted[index])
    return "".join(result)


def _tx_statement_action(statement: Statement) -> str:
    if statement.statement_type != StatementKind.TRANSACTION:
        return ""
    action = str(statement.attributes.get("tx_action", "")).upper()
    if action:
        return action
    sql = str(
        statement.attributes.get("source_sql") or statement.original_sql or ""
    ).strip().upper()
    for token in ("BEGIN", "COMMIT", "ROLLBACK", "SAVE"):
        if re.match(rf"^\s*{token}\b", sql):
            return token
    return ""


def _unwrap_and_strip_tx_in_branch(
    statements: list[Statement], omit_tx_actions: set[str]
) -> tuple[list[Statement], bool]:
    """Flatten block wrappers in an @@ERROR branch and omit explicit COMMIT/ROLLBACK."""
    kept: list[Statement] = []
    saw_rollback = False
    for stmt in statements:
        if stmt.statement_type == StatementKind.BLOCK:
            inner, inner_rb = _unwrap_and_strip_tx_in_branch(stmt.body, omit_tx_actions)
            kept.extend(inner)
            saw_rollback = saw_rollback or inner_rb
            continue
        if stmt.statement_type == StatementKind.TRANSACTION:
            act = _tx_statement_action(stmt)
            if act == "ROLLBACK":
                saw_rollback = True
            if act in omit_tx_actions:
                continue
        kept.append(stmt)
    return kept, saw_rollback


def _match_error_status_condition(condition: str, guards: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    stripped = condition.strip()
    if not stripped:
        return None
    for guard in guards:
        for kind, patterns in (
            ("nonzero", guard["nonzero_patterns"]),
            ("zero", guard["zero_patterns"]),
        ):
            for pat in patterns:
                if pat.fullmatch(stripped):
                    return kind, guard
    return None


def _apply_error_status_guards(statements, guards):
    """Convert zero/non-zero IF @@ERROR checks into PostgreSQL BEGIN ... EXCEPTION blocks."""
    matched_any = False

    def rewrite_list(items: list[Statement]) -> list[Statement]:
        nonlocal matched_any
        result: list[Statement] = []
        tx_begin_stack: list[int] = []
        idx = 0
        while idx < len(items):
            stmt = items[idx]
            if stmt.body:
                stmt.body = rewrite_list(stmt.body)
            if stmt.else_body:
                stmt.else_body = rewrite_list(stmt.else_body)
            if isinstance(stmt.attributes.get("catch_body"), list):
                stmt.attributes["catch_body"] = rewrite_list(stmt.attributes["catch_body"])

            tx_act = _tx_statement_action(stmt)
            if tx_act == "BEGIN":
                tx_begin_stack.append(len(result))
                result.append(stmt)
                idx += 1
                continue
            if tx_act in {"COMMIT", "ROLLBACK"} and tx_begin_stack:
                tx_begin_stack.pop()
                result.append(stmt)
                idx += 1
                continue

            if stmt.statement_type == StatementKind.IF and result:
                cond = str(stmt.attributes.get("condition") or stmt.original_sql or "")
                matched = _match_error_status_condition(cond, guards)
                if matched is not None:
                    kind, guard = matched
                    omit_actions = guard["omit_tx_actions"]
                    if tx_begin_stack:
                        span_start = tx_begin_stack[-1]
                        candidate_span = result[span_start:]
                        guarded_stmts = [
                            s for s in candidate_span
                            if not (
                                s.statement_type == StatementKind.TRANSACTION
                                and _tx_statement_action(s) in omit_actions
                            )
                        ]
                        has_executable = any(
                            _is_error_guard_wrappable(s) for s in guarded_stmts
                        )
                        if has_executable:
                            tx_begin_stack.pop()
                            result = result[:span_start]
                        else:
                            guarded_stmts = []
                    elif _is_error_guard_wrappable(result[-1]):
                        guarded_stmts = [result.pop()]
                    else:
                        guarded_stmts = []

                    if guarded_stmts:
                        matched_any = True
                        error_raw = stmt.body if kind == "nonzero" else stmt.else_body
                        success_raw = stmt.else_body if kind == "nonzero" else stmt.body
                        catch_body, saw_rollback = _unwrap_and_strip_tx_in_branch(
                            error_raw, omit_actions
                        )
                        success_body, _ = _unwrap_and_strip_tx_in_branch(
                            success_raw, omit_actions
                        )
                        next_idx = idx + 1
                        if (
                            next_idx < len(items)
                            and _tx_statement_action(items[next_idx]) == "COMMIT"
                        ):
                            trailing = [
                                t for t in items[next_idx + 1 :]
                                if t.statement_type not in {StatementKind.DECLARE, StatementKind.RETURN}
                                and not t.metadata.get("skip_generation")
                            ]
                            if not trailing:
                                next_idx += 1

                        guard_meta: dict[str, Any] = {}
                        if saw_rollback:
                            guard_meta["guard_had_rollback"] = True
                        result.append(Statement(
                            statement_type=StatementKind.EXCEPTION,
                            attributes={
                                "handler_type": "ERROR_STATUS_GUARD",
                                "exception_clause": guard["exception_clause"],
                                "catch_body": catch_body,
                            },
                            body=[*guarded_stmts, *success_body],
                            location=guarded_stmts[0].location,
                            metadata=guard_meta,
                        ))
                        idx = next_idx
                        continue

            result.append(stmt)
            idx += 1
        return result

    return rewrite_list(statements), matched_any


def _replace_source_text(value: str, source_value: str, target: str) -> str:
    protected = re.compile(
        r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\[(?:[^\]]|\]\])*\]"
        r"|--[^\r\n]*|/\*[\s\S]*?\*/"
    )
    source = re.compile(
        rf"(?<![\w$@#]){re.escape(source_value)}(?![\w$])",
        re.IGNORECASE,
    )
    quoted = protected.findall(value)
    parts = protected.split(value)
    result = []
    for index, part in enumerate(parts):
        result.append(source.sub(lambda _: target, part) if index % 2 == 0 else part)
        if index < len(quoted):
            result.append(quoted[index])
    return "".join(result)


def _rewrite_source_value(statements, source_value: str, target: str):
    def rewrite(value):
        if isinstance(value, str):
            return _replace_source_text(value, source_value, target)
        if isinstance(value, dict):
            return {key: rewrite(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rewrite(item) for item in value]
        if isinstance(value, tuple):
            return tuple(rewrite(item) for item in value)
        if is_dataclass(value):
            for field_ in fields(value):
                old = getattr(value, field_.name)
                new = rewrite(old)
                if new != old:
                    setattr(value, field_.name, new)
        return value

    for statement in statements:
        if statement.original_sql:
            statement.original_sql = _replace_source_text(
                statement.original_sql, source_value, target
            )
        statement.attributes = rewrite(statement.attributes)
        _rewrite_source_value(statement.body, source_value, target)
        _rewrite_source_value(statement.else_body, source_value, target)


def _inject_before_reference(
    statements, source_variable, target_variable, statement_sql, timing
):
    if timing != "before_read":
        return statements
    patterns = [
        re.compile(
            rf"(?<![\w$@#]){re.escape(reference)}(?![\w$])",
            re.IGNORECASE,
        )
        for reference in (source_variable, target_variable)
    ]
    result = []
    for statement in statements:
        statement.body = _inject_before_reference(
            statement.body, source_variable, target_variable, statement_sql, timing
        )
        statement.else_body = _inject_before_reference(
            statement.else_body, source_variable, target_variable, statement_sql, timing
        )
        if "catch_body" in statement.attributes:
            statement.attributes["catch_body"] = _inject_before_reference(
                statement.attributes["catch_body"],
                source_variable,
                target_variable,
                statement_sql,
                timing,
            )
        attributes = {
            key: value
            for key, value in statement.attributes.items()
            if key != "catch_body"
        }
        uses_variable = any(
            _contains_text(attributes, pattern)
            or _contains_text(statement.metadata.get("postgres_sql", ""), pattern)
            for pattern in patterns
        )
        has_nested_body = bool(
            statement.body or statement.else_body or "catch_body" in statement.attributes
        )
        if not has_nested_body:
            uses_variable = uses_variable or any(
                pattern.search(statement.original_sql or "") for pattern in patterns
            )
        if uses_variable:
            result.append(Statement(
                statement_type=StatementKind.ASSIGNMENT,
                metadata={
                    "postgres_sql": statement_sql,
                    "generated_by": "database_mapping_action",
                },
            ))
        result.append(statement)
    return result


def _contains_text(value, pattern: re.Pattern) -> bool:
    if isinstance(value, str):
        return bool(pattern.search(value))
    if isinstance(value, dict):
        return any(_contains_text(item, pattern) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_text(item, pattern) for item in value)
    if is_dataclass(value):
        return any(_contains_text(getattr(value, item.name), pattern) for item in fields(value))
    return False
