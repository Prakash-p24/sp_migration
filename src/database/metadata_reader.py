"""Read conversion metadata required by the migration pipeline."""

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.orm import aliased

_EXECUTABLE_MAPPING_CATEGORIES = {
    "SYNTAX",
    "JSON",
    "SYSTEM_VARIABLE",
    "FUNCTION",
}


@dataclass(frozen=True)
class ProcedureMappings:
    data_types: dict[str, str] = field(default_factory=dict)
    syntax: dict[str, str] = field(default_factory=dict)
    syntax_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    construct_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    outputs: dict[str, dict[str, str]] = field(default_factory=dict)
    operator_mappings: dict[str, str] = field(default_factory=dict)
    function_mappings: dict[str, str] = field(default_factory=dict)
    function_handlers: dict[str, str] = field(default_factory=dict)
    handler_required: set[str] = field(default_factory=set)
    function_handler_options: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    compound_assignment_mappings: dict[str, str] = field(default_factory=dict)
    temp_table_rules: dict[str, dict[str, Any]] = field(default_factory=dict)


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
    include_categories: set[str] | None = None,
    include_symbolic_operators: bool = False,
    include_all_rows: bool = False,
    source_sql: str = "",
):
    """Fetch exact active mapping rows for requested source constructs."""
    if (
        not source_values
        and not include_categories
        and not include_symbolic_operators
        and not include_all_rows
        and not source_sql
    ):
        return []

    from src.database.connection import SessionLocal
    from src.database.models import ConversionCategory, ConversionMapping, RdbmsDialect

    source_codes, target_codes = _dialect_codes(source_dialect, target_dialect)
    source_model = aliased(RdbmsDialect)
    target_model = aliased(RdbmsDialect)
    requested_filters = []
    if source_values:
        requested_filters.append(
            func.upper(ConversionMapping.source_value).in_(
                {value.strip().upper() for value in source_values}
            )
        )
    if include_categories:
        requested_filters.append(
            func.upper(ConversionCategory.category_name).in_(
                {category.strip().upper() for category in include_categories}
            )
        )
    if include_symbolic_operators:
        requested_filters.append(
            ConversionMapping.source_value.op("~")(
                r"^[[:space:]]*[!<>=~^&#|+*/%-]+[[:space:]]*$"
            )
        )
    if include_all_rows:
        requested_filters.append(ConversionMapping.mapping_id.is_not(None))
    if source_sql:
        # SQLGlot canonicalizes some source type aliases (for example,
        # UNIQUEIDENTIFIER to UUID). Fetch candidate DATA_TYPE rows by their
        # occurrence in the original SQL, then boundary-filter them below.
        requested_filters.append(
            and_(
                func.upper(ConversionCategory.category_name) == "DATA_TYPE",
                func.upper(literal(source_sql)).like(
                    func.concat("%", func.upper(ConversionMapping.source_value), "%")
                ),
            )
        )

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
            or_(*requested_filters),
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


def _normalize_constructs(
    values: set[str] | list[str] | tuple[str, ...],
) -> set[str]:
    return {value.strip().upper() for value in values if value.strip()}


def _normalize_data_types(
    source_types: set[str] | list[str] | tuple[str, ...],
) -> set[str]:
    lookup_types: set[str] = set()
    for source_type in source_types:
        normalized = " ".join(source_type.strip().upper().split())
        if not normalized:
            continue
        lookup_types.add(normalized)
        base_match = re.match(r"^([A-Z_][A-Z0-9_ ]*)\s*\(", normalized)
        if base_match:
            lookup_types.add(" ".join(base_match.group(1).split()))
    return lookup_types


def _data_type_values_in_sql(sql: str, rows) -> set[str]:
    """Select only fetched DATA_TYPE source keys present in the original SQL."""
    protected = re.compile(r"('(?:''|[^'])*'|--[^\r\n]*|/\*[\s\S]*?\*/)")
    code = " ".join(
        " " if index % 2 else part
        for index, part in enumerate(protected.split(sql))
    ).upper()
    found = set()
    for source_value, _, _, category_name in rows:
        if category_name.strip().upper() != "DATA_TYPE":
            continue
        source = " ".join(source_value.strip().upper().split())
        if not source:
            continue
        phrase = r"\s+".join(re.escape(part) for part in source.split())
        if re.search(rf"(?<![\w$@#]){phrase}(?![\w$])", code):
            found.add(source)
    return found


def _normalize_function_values(
    functions: set[str] | list[str] | tuple[str, ...],
) -> set[str]:
    names = {
        function.strip().upper().removesuffix("()")
        for function in functions
        if function.strip()
    }
    return names | {f"{name}()" for name in names}


def _mapped_constructs_in_sql(sql: str, rows) -> set[str]:
    """Find database-mapped constructs in SQL without maintaining a code list."""
    protected = re.compile(r"('(?:''|[^'])*'|--[^\r\n]*|/\*[\s\S]*?\*/)")
    code = " ".join(
        " " if index % 2 else part
        for index, part in enumerate(protected.split(sql))
    ).upper()
    found = set()
    # Only these categories describe executable constructs that the
    # procedure translator handles here. Type and documentation mappings can
    # share a source token (for example NVARCHAR or GETDATE) while carrying
    # review metadata for a different conversion path.
    for source_value, _, _, category_name in rows:
        if category_name.strip().upper() not in _EXECUTABLE_MAPPING_CATEGORIES:
            continue
        source = " ".join(source_value.strip().upper().split())
        if not source:
            continue
        if source.endswith("()"):
            function_name = re.escape(source[:-2])
            pattern = rf"\b{function_name}\s*\("
        else:
            phrase = r"\s+".join(re.escape(part) for part in source.split())
            pattern = rf"(?<![\w$@#]){phrase}(?![\w$])"
        if re.search(pattern, code, re.IGNORECASE):
            found.add(source)
    return found


def _build_construct_metadata(rows, constructs: set[str]) -> dict[str, dict[str, Any]]:
    metadata = {}
    for source_value, _, mapping_metadata, category_name in _matching_rows(rows, constructs):
        source = " ".join(source_value.strip().upper().split())
        if (
            source in constructs
            and category_name.strip().upper() in _EXECUTABLE_MAPPING_CATEGORIES
            and isinstance(mapping_metadata, dict)
            and mapping_metadata
        ):
            metadata.setdefault(source, dict(mapping_metadata))
    return metadata


def _matching_rows(rows, requested: set[str], category: str | None = None):
    normalized_category = category.upper() if category else None
    preferred_rows = []
    fallback_rows = []
    preferred_sources = set()
    for row in rows:
        source_value, _, _, row_category = row
        normalized_source = source_value.strip().upper()
        if normalized_source not in requested:
            continue
        if (
            normalized_category is None
            or row_category.strip().upper() == normalized_category
        ):
            preferred_rows.append(row)
            preferred_sources.add(normalized_source)
        else:
            fallback_rows.append(row)
    yield from preferred_rows
    yield from (
        row
        for row in fallback_rows
        if row[0].strip().upper() not in preferred_sources
    )


def _build_data_type_mappings(rows, requested: set[str]) -> dict[str, str]:
    mappings = {}
    for source_value, target_value, _, _ in _matching_rows(
        rows, requested, "DATA_TYPE"
    ):
        if target_value is not None:
            normalized = " ".join(source_value.strip().upper().split())
            mappings.setdefault(normalized, target_value.strip())
    return mappings


def _build_syntax_rules(
    rows, requested: set[str]
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    mappings: dict[str, str] = {}
    metadata: dict[str, dict[str, Any]] = {}
    for source_value, target_value, mapping_metadata, _ in _matching_rows(
        rows, requested, "SYNTAX"
    ):
        normalized = source_value.strip().upper()
        if normalized in mappings or normalized in metadata:
            continue
        if target_value is not None:
            mappings[normalized] = target_value.strip()
        if isinstance(mapping_metadata, dict) and mapping_metadata:
            metadata[normalized] = dict(mapping_metadata)
    # Structural constructs also have established metadata categories. Use
    # those seeded rows as fallback rules when no SYNTAX-category rule exists.
    for source_value, target_value, mapping_metadata, _ in _matching_rows(
        rows, requested
    ):
        normalized = source_value.strip().upper()
        if normalized in mappings or normalized in metadata:
            continue
        if target_value is not None:
            mappings[normalized] = target_value.strip()
        if isinstance(mapping_metadata, dict) and mapping_metadata:
            metadata[normalized] = dict(mapping_metadata)
    return mappings, metadata


def _build_syntax_mappings(rows, requested: set[str]) -> dict[str, str]:
    mappings, _ = _build_syntax_rules(rows, requested)
    return mappings


def _build_output_mappings(
    rows, requested: set[str]
) -> dict[str, dict[str, str]]:
    mappings = {}
    for source_value, target_value, mapping_metadata, _ in _matching_rows(
        rows, requested, "OUTPUT"
    ):
        if target_value is None:
            continue
        handler_name = (mapping_metadata or {}).get("handler_name")
        mappings.setdefault(
            source_value.strip().upper(),
            {
                "target": target_value.strip(),
                "handler_name": handler_name.strip() if handler_name else "",
            },
        )
    return mappings


def _is_operator_token(value: str) -> bool:
    return bool(re.fullmatch(r"[!<>=~^&#|+*/%\-]+", value.strip()))


def _build_operator_mappings(rows) -> dict[str, str]:
    mappings = {}
    for source_value, target_value, _, _ in rows:
        if target_value is None:
            continue
        source = source_value.strip().upper()
        target = target_value.strip()
        if _is_operator_token(source) and _is_operator_token(target):
            mappings.setdefault(source, target)
    return mappings


def _build_compound_assignment_mappings(rows) -> dict[str, str]:
    mappings = {}
    source_pattern = re.compile(r"[!<>=~^&#|+*/%-]+=")
    target_pattern = re.compile(
        r"\s*x\s*:=\s*x\s*[!<>=~^&#|+*/%-]+\s*value\s*",
        re.IGNORECASE,
    )
    for source_value, target_value, _, category_name in rows:
        source = source_value.strip().upper()
        if (
            category_name.strip().upper() != "OPERATOR"
            or source == "="
            or source_pattern.fullmatch(source) is None
            or target_value is None
            or target_pattern.fullmatch(target_value) is None
        ):
            continue
        mappings.setdefault(source, target_value.strip())
    return mappings


def _build_temp_table_rules(rows) -> dict[str, dict[str, Any]]:
    """Load database-managed PostgreSQL temp-table rendering rules."""
    rules = {}
    for source_value, target_value, mapping_metadata, category_name in rows:
        if category_name.strip().upper() != "TEMP_TABLE":
            continue
        source = " ".join(source_value.strip().upper().split())
        if source not in {"#LOCAL_TEMP", "##GLOBAL_TEMP", "@TABLE_VARIABLE", "TEMP TABLE DROP"}:
            continue
        rule = dict(mapping_metadata) if isinstance(mapping_metadata, dict) else {}
        if target_value is not None:
            rule["target"] = target_value.strip()
        rules.setdefault(source, rule)
    return rules


def _operator_values_in_sql(sql: str) -> set[str]:
    """Collect operator tokens used in SQL code, excluding literals/comments."""
    protected = re.compile(
        r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\[(?:[^\]]|\]\])*]"
        r"|--[^\r\n]*|/\*[\s\S]*?\*/)"
    )
    code = " ".join(
        " " if index % 2 else part
        for index, part in enumerate(protected.split(sql))
    )
    return {
        match.group(0).strip().upper()
        for match in re.finditer(r"[!<>=~^&|+*/%-]+", code)
    }


def _temp_table_values_in_sql(sql: str) -> set[str]:
    """Return only temp-table mapping keys needed by this procedure's SQL."""
    protected = re.compile(r"('(?:''|[^'])*'|--[^\r\n]*|/\*[\s\S]*?\*/)")
    code = " ".join(
        " " if index % 2 else part
        for index, part in enumerate(protected.split(sql))
    )
    requested = set()
    if re.search(r"##[A-Za-z_][\w$]*", code):
        requested.add("##GLOBAL_TEMP")
    if re.search(r"(?<!#)#[A-Za-z_][\w$]*", code):
        requested.add("#LOCAL_TEMP")
    if re.search(r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#{1,2}[A-Za-z_]", code, re.IGNORECASE):
        requested.add("TEMP TABLE DROP")
    return requested


def _build_function_rules(rows, requested_values: set[str]):
    from src.converters.mssql_to_postgres.function_handlers import IMPLEMENTED_HANDLERS

    mappings: dict[str, str] = {}
    handlers: dict[str, str] = {}
    handler_required: set[str] = set()
    handler_options: dict[str, dict[str, Any]] = {}
    for source_value, target_value, mapping_metadata, _ in _matching_rows(
        rows, requested_values, "FUNCTION"
    ):
        source_name = source_value.strip().upper().removesuffix("()")
        target = target_value.strip() if target_value else None
        handler_name = (mapping_metadata or {}).get("handler_name")
        handler_name = handler_name.strip() if handler_name else None
        direct_target = bool((mapping_metadata or {}).get("direct_target"))
        supported_handler = (
            handler_name is not None
            and handler_name.casefold() in IMPLEMENTED_HANDLERS
        )
        simple_function_target = bool(
            target and re.fullmatch(r"[A-Za-z_][\w$]*\s*(?:\(\s*\))?", target)
        )
        if handler_name and supported_handler:
            handlers.setdefault(source_name, handler_name)
            options = (mapping_metadata or {}).get("handler_options")
            if isinstance(options, dict) and options:
                handler_options.setdefault(source_name, options)
        elif handler_name and not simple_function_target:
            handler_required.add(source_name)
        if target and (
            not handler_name
            or (supported_handler and not simple_function_target)
            or (not supported_handler and simple_function_target)
        ):
            mappings.setdefault(source_name, target)
        if (
            target
            and not handler_name
            and not simple_function_target
            and not direct_target
        ):
            handler_required.add(source_name)
    return mappings, handlers, handler_required.difference(handlers), handler_options


def load_procedure_mappings(
    source_dialect: str,
    target_dialect: str,
    *,
    source_types: set[str] | list[str] | tuple[str, ...],
    syntax_constructs: set[str] | list[str] | tuple[str, ...],
    outputs: set[str] | list[str] | tuple[str, ...],
    functions: set[str] | list[str] | tuple[str, ...],
    source_sql: str = "",
) -> ProcedureMappings:
    """Load all mappings used by a procedure with one database query."""
    data_type_values = _normalize_data_types(source_types)
    syntax_values = _normalize_constructs(syntax_constructs)
    output_values = _normalize_constructs(outputs)
    function_values = _normalize_function_values(functions)
    operator_values = _operator_values_in_sql(source_sql)
    temp_table_values = _temp_table_values_in_sql(source_sql)
    requested_values = (
        data_type_values
        | syntax_values
        | output_values
        | function_values
        | operator_values
        | temp_table_values
    )
    rows = _load_mapping_rows(
        source_dialect,
        target_dialect,
        requested_values,
        include_symbolic_operators=False,
        include_all_rows=False,
        source_sql=source_sql,
    )
    data_type_values.update(_data_type_values_in_sql(source_sql, rows))
    source_constructs = _mapped_constructs_in_sql(source_sql, rows)
    (
        function_mappings,
        function_handlers,
        handler_required,
        function_handler_options,
    ) = _build_function_rules(rows, function_values)
    syntax_mappings, syntax_metadata = _build_syntax_rules(rows, syntax_values)
    return ProcedureMappings(
        data_types=_build_data_type_mappings(rows, data_type_values),
        syntax=syntax_mappings,
        syntax_metadata=syntax_metadata,
        construct_metadata=_build_construct_metadata(rows, source_constructs),
        outputs=_build_output_mappings(rows, output_values),
        operator_mappings=_build_operator_mappings(rows),
        function_mappings=function_mappings,
        function_handlers=function_handlers,
        handler_required=handler_required,
        function_handler_options=function_handler_options,
        compound_assignment_mappings=_build_compound_assignment_mappings(rows),
        temp_table_rules=_build_temp_table_rules(rows),
    )
