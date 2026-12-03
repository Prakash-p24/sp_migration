"""Read conversion metadata required by the migration pipeline."""

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import aliased


def _dialect_codes(source_dialect: str, target_dialect: str) -> tuple[set[str], set[str]]:
    source_codes = {source_dialect.strip().upper()}
    target_codes = {target_dialect.strip().upper()}
    if source_codes & {"MSSQL", "SQLSERVER", "TSQL"}:
        source_codes.update({"MSSQL", "SQLSERVER", "TSQL"})
    if target_codes & {"POSTGRES", "POSTGRESQL", "PG"}:
        target_codes.update({"POSTGRES", "POSTGRESQL", "PG"})
    return source_codes, target_codes


def _load_mapping_rows(
    source_dialect: str,
    target_dialect: str,
    source_values: set[str],
    categories: set[str] | None = None,
):
    """Fetch exact active mapping rows for requested source constructs."""
    if not source_values:
        return []

    from src.database.connection import SessionLocal
    from src.database.models import ConversionCategory, ConversionMapping, RdbmsDialect

    source_codes, target_codes = _dialect_codes(source_dialect, target_dialect)
    source_model = aliased(RdbmsDialect)
    target_model = aliased(RdbmsDialect)
    statement = (
        select(
            ConversionMapping.source_value,
            ConversionMapping.target_value,
            ConversionMapping.metadata_,
            ConversionCategory.category_name,
        )
        .join(
            ConversionCategory,
            ConversionCategory.category_id == ConversionMapping.category_id,
        )
        .join(source_model, source_model.dialect_id == ConversionMapping.source_dialect_id)
        .join(target_model, target_model.dialect_id == ConversionMapping.target_dialect_id)
        .where(
            ConversionMapping.is_active.is_(True),
            func.upper(source_model.dialect_code).in_(source_codes),
            func.upper(target_model.dialect_code).in_(target_codes),
            func.upper(ConversionMapping.source_value).in_(
                {value.strip().upper() for value in source_values}
            ),
            source_model.is_active.is_(True),
            target_model.is_active.is_(True),
        )
        .order_by(ConversionMapping.priority.asc(), ConversionMapping.mapping_id.asc())
    )
    if categories is not None:
        statement = statement.where(
            func.upper(ConversionCategory.category_name).in_(
                {category.strip().upper() for category in categories}
            )
        )

    with SessionLocal() as session:
        return session.execute(statement).all()


def load_data_type_mappings(
    source_dialect: str,
    target_dialect: str,
    source_types: set[str] | list[str] | tuple[str, ...],
) -> dict[str, str]:
    """Load only DATA_TYPE rules needed by this procedure, in one query.

    The returned keys are normalized source type names. Priority ordering makes
    the selected target deterministic if legacy data contains duplicate rules.
    """
    lookup_types: set[str] = set()
    for source_type in source_types:
        normalized = " ".join(source_type.strip().upper().split())
        if not normalized:
            continue
        lookup_types.add(normalized)
        base_match = re.match(r"^([A-Z_][A-Z0-9_ ]*)\s*\(", normalized)
        if base_match:
            lookup_types.add(" ".join(base_match.group(1).split()))
    if not lookup_types:
        return {}

    rows = _load_mapping_rows(
        source_dialect,
        target_dialect,
        lookup_types,
        {"DATA_TYPE"},
    )

    mappings: dict[str, str] = {}
    for source_value, target_value, _, _ in rows:
        if target_value is None:
            continue
        normalized = " ".join(source_value.strip().upper().split())
        mappings.setdefault(normalized, target_value.strip())
    return mappings


def load_syntax_mappings(
    source_dialect: str,
    target_dialect: str,
    constructs: set[str] | list[str] | tuple[str, ...],
) -> dict[str, str]:
    """Load only syntax rules needed by the supplied procedure from metadata."""
    requested = {item.strip().upper() for item in constructs if item.strip()}
    if not requested:
        return {}

    rows = _load_mapping_rows(
        source_dialect,
        target_dialect,
        requested,
        {"SYNTAX"},
    )

    mappings: dict[str, str] = {}
    for source_value, target_value, _, _ in rows:
        if target_value is None:
            continue
        mappings.setdefault(source_value.strip().upper(), target_value.strip())
    return mappings


def load_function_rules(
    source_dialect: str,
    target_dialect: str,
    functions: set[str] | list[str] | tuple[str, ...],
) -> tuple[
    dict[str, str],
    dict[str, str],
    set[str],
    dict[str, dict[str, Any]],
]:
    """Load handler rules for source function names across mapping categories."""
    from src.converters.mssql_to_postgres.function_handlers import IMPLEMENTED_HANDLERS

    requested_names = {
        item.strip().upper().removesuffix("()")
        for item in functions
        if item.strip()
    }
    if not requested_names:
        return {}, {}, set(), {}
    requested_values = requested_names | {f"{name}()" for name in requested_names}

    rows = _load_mapping_rows(
        source_dialect,
        target_dialect,
        requested_values,
    )

    mappings: dict[str, str] = {}
    handlers: dict[str, str] = {}
    handler_required: set[str] = set()
    handler_options: dict[str, dict[str, Any]] = {}
    for source_value, target_value, mapping_metadata, category_name in rows:
        source_name = source_value.strip().upper().removesuffix("()")
        target = target_value.strip() if target_value else None
        handler_name = (mapping_metadata or {}).get("handler_name")
        handler_name = handler_name.strip() if handler_name else None
        supported_handler = (
            handler_name is not None
            and handler_name.casefold() in IMPLEMENTED_HANDLERS
        )
        if category_name.strip().upper() != "FUNCTION" and not supported_handler:
            continue
        simple_function_target = bool(
            target and re.fullmatch(r"[A-Za-z_][\w$]*\s*(?:\(\s*\))?", target)
        )
        if handler_name:
            handlers.setdefault(source_name, handler_name)
            options = (mapping_metadata or {}).get("handler_options")
            if isinstance(options, dict) and options:
                handler_options.setdefault(source_name, options)
        if target and not (handler_name and simple_function_target):
            mappings.setdefault(source_name, target)
        if target and not handler_name and not simple_function_target:
            handler_required.add(source_name)
    return mappings, handlers, handler_required.difference(handlers), handler_options
