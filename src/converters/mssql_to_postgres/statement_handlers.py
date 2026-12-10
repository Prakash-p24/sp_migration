"""Execute generic actions configured on source-to-target database mappings. for example @@row_count"""

from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass
import re

from src.ir.enums import StatementKind
from src.ir.procedure import VariableDeclaration
from src.ir.statements import Statement


@dataclass
class MappingActionPlan:
    declarations: list[VariableDeclaration]
    replacements: list[tuple[str, str]]
    captures: list[dict[str, str]]
    guarded_statement_actions: list[dict[str, str]]
    warnings: list[dict[str, str]]
    guarded_statement_rewrite_applied: bool = False


def prepare_mapping_actions(source_mappings, parameters, declarations) -> MappingActionPlan:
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
                    guarded_statement_actions.append(action)
                    continue
                if not isinstance(action, dict) or action.get("type") not in {
                    "declare_variable",
                    "replace_source_value",
                    "capture_diagnostics",
                }:
                    warnings.append(_action_warning(
                        category, source_value, f"unsupported handler action: {action!r}"
                    ))
                    continue
                actions.append((category, source_value, action))

    existing_names = {
        str(item.name).removeprefix("@").casefold()
        for item in [*parameters, *declarations]
        if getattr(item, "name", None)
    }
    bindings = {}
    generated_declarations = []
    for category, source_value, action in actions:
        if action["type"] != "declare_variable":
            continue
        logical_name = str(action.get("name", "")).removeprefix("@").strip()
        data_type = str(action.get("data_type", "")).strip()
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
            metadata={"generated_by": "database_mapping_action"},
        ))

    replacements = []
    captures = []
    for category, source_value, action in actions:
        action_type = action["type"]
        if action_type == "declare_variable":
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
    )


def apply_mapping_actions(statements, plan: MappingActionPlan, variable_names):
    """Apply configured value replacements and statement capture actions."""
    statements = deepcopy(statements)
    for source_value, target in plan.replacements:
        _rewrite_source_value(statements, source_value, target)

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
    for action in plan.guarded_statement_actions:
        if action.get("type") == "remove_guarded_statement":
            statements, removed = _remove_catch_guarded_statements(
                statements,
                action["guard_source"],
                action["statement_keyword"],
            )
            plan.guarded_statement_rewrite_applied = (
                plan.guarded_statement_rewrite_applied or removed
            )
    return statements


def apply_scope_identity_mapping(statements, source_mappings, variable_names):
    """Resolve SCOPE_IDENTITY assignments dynamically (LASTVAL) or via table metadata."""
    system_mappings = source_mappings.get("SYSTEM_VARIABLE", {})
    identity_rule = system_mappings.get("SCOPE_IDENTITY()", {})
    rule_metadata = identity_rule.get("metadata", {})
    options = rule_metadata.get("handler_options", {})
    if not isinstance(options, dict):
        options = {}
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
    warnings = []
    scope_assignment = re.compile(
        r"(?is)^\s*SET\s+@?(?P<variable>[A-Za-z_][\w$]*)\s*=\s*"
        r"(?:CAST\s*\(\s*)?SCOPE_IDENTITY\s*\(\s*\)"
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
                match = scope_assignment.match(source_sql)
                if match:
                    variable_source = match.group("variable").casefold()
                    variable = variable_names.get(variable_source)
                    table = (
                        previous_insert.attributes.get("table")
                        if previous_insert is not None
                        else None
                    )
                    table_key = _normalize_table_name(str(table or ""))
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

                    if variable and dynamic_strategy == "lastval":
                        statement.metadata = {
                            **statement.metadata,
                            "conversion_status": "mapped_scope_identity_lastval",
                            "postgres_sql": f"{variable} := LASTVAL()",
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

                    warnings.append({
                        "code": "IDENTITY_COLUMN_MAPPING_NOT_FOUND",
                        "table": str(table or "unknown"),
                        "source_variable": match.group("variable"),
                        "message": (
                            "Could not associate SCOPE_IDENTITY() with a preceding "
                            "INSERT and resolve that table's identity column from "
                            "IDENTITY_COLUMN metadata."
                        ),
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


def _remove_catch_guarded_statements(statements, guard_source, statement_keyword):
    """Remove statements made redundant by the target exception handling model."""
    removed_any = False
    result = []
    for statement in statements:
        attrs = statement.attributes
        if attrs.get("handler_type") == "TRY_CATCH":
            catch_body = attrs.get("catch_body", [])
            rewritten, removed = _rewrite_guard_list(
                catch_body, guard_source, statement_keyword
            )
            attrs["catch_body"] = rewritten
            removed_any = removed_any or removed
        statement.body, removed = _remove_catch_guarded_statements(
            statement.body, guard_source, statement_keyword
        )
        removed_any = removed_any or removed
        statement.else_body, removed = _remove_catch_guarded_statements(
            statement.else_body, guard_source, statement_keyword
        )
        removed_any = removed_any or removed
        result.append(statement)
    return result, removed_any


def _rewrite_guard_list(statements, guard_source, statement_keyword):
    result = []
    removed_any = False
    for statement in statements:
        condition = str(
            statement.attributes.get("condition") or statement.original_sql or ""
        )
        if (
            statement.statement_type == StatementKind.IF
            and re.search(re.escape(guard_source), condition, re.IGNORECASE)
            and statement.body
            and not statement.else_body
            and all(
                _is_statement_only(item, statement_keyword)
                for item in statement.body
            )
        ):
            removed_any = True
            continue
        statement.body, removed = _rewrite_guard_list(
            statement.body, guard_source, statement_keyword
        )
        removed_any = removed_any or removed
        statement.else_body, removed = _rewrite_guard_list(
            statement.else_body, guard_source, statement_keyword
        )
        removed_any = removed_any or removed
        if "catch_body" in statement.attributes:
            statement.attributes["catch_body"], removed = _rewrite_guard_list(
                statement.attributes["catch_body"], guard_source, statement_keyword
            )
            removed_any = removed_any or removed
        result.append(statement)
    return result, removed_any


def _is_statement_only(statement, keyword):
    if statement.statement_type == StatementKind.BLOCK:
        return bool(statement.body) and all(
            _is_statement_only(item, keyword) for item in statement.body
        )
    if statement.statement_type == StatementKind.TRANSACTION:
        source = str(statement.attributes.get("source_sql", statement.original_sql or ""))
        return bool(re.match(rf"\s*{re.escape(keyword)}\b", source, re.IGNORECASE))
    return False


def _action_warning(category: str, source_value: str, message: str) -> dict[str, str]:
    return {
        "code": "DATABASE_MAPPING_REQUIRES_REVIEW",
        "construct": source_value,
        "category": category,
        "message": message,
    }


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
