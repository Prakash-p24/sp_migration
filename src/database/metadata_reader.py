"""Read conversion metadata required by the migration pipeline."""

from asyncio.log import logger
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import aliased

_EXECUTABLE_MAPPING_CATEGORIES = {
    "SYNTAX",
    "JSON",
    "SYSTEM_VARIABLE",
    "FUNCTION",
    "FUNCTION_REVERSE",
    "SEQUENCE",
    "IDENTITY_COLUMN",
    "CONTROL_FLOW",
    "ERROR_HANDLING",
    "TABLE_VALUED",
}
_PROTECTED_SQL = re.compile(
    r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\[(?:[^\]]|\]\])*\]"
    r"|--[^\r\n]*|/\*[\s\S]*?\*/"
)


@dataclass(frozen=True)
class ProcedureMappings:
    data_types: dict[str, str] = field(default_factory=dict)
    typed_default_mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    syntax: dict[str, str] = field(default_factory=dict)
    syntax_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    construct_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    operator_mappings: dict[str, str] = field(default_factory=dict)
    function_mappings: dict[str, str] = field(default_factory=dict)
    function_handlers: dict[str, str] = field(default_factory=dict)
    handler_required: set[str] = field(default_factory=set)
    function_handler_options: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    compound_assignment_mappings: dict[str, str] = field(default_factory=dict)
    temp_table_rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    source_mappings: dict[str, dict[str, dict[str, Any]]] = field(
        default_factory=dict
    )
    data_type_ambiguities: dict[str, list[str]] = field(default_factory=dict)
    data_type_origins: dict[str, str] = field(default_factory=dict)
    mapping_ambiguities: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    mapping_rules: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)


@dataclass(frozen=True)
class _MappingRow:
    """Mapping row with the four-field iterable expected by existing builders."""

    source_value: str
    target_value: str | None
    metadata: dict[str, Any]
    category_name: str
    match_type: str = "EXACT"
    priority: int = 100
    mapping_id: int = 0
    is_active: bool = True

    def __iter__(self):
        yield self.source_value
        yield self.target_value
        yield self.metadata
        yield self.category_name

    def __getitem__(self, index):
        return tuple(self)[index]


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
    source_sql: str = "",
    *,
    direction: str = "forward",
):
    """Fetch active rows and orient their values for the requested direction."""
    if not source_values and not source_sql:
        return []
    normalized_direction = direction.strip().lower()
    if normalized_direction not in {"forward", "reverse"}:
        raise ValueError("Mapping direction must be 'forward' or 'reverse'.")

    from src.database.connection import SessionLocal
    from src.database.models import ConversionCategory, ConversionMapping, RdbmsDialect

    lookup_source = source_dialect
    lookup_target = target_dialect
    lookup_column = ConversionMapping.source_value
    output_source = ConversionMapping.source_value
    output_target = ConversionMapping.target_value
    if normalized_direction == "reverse":
        lookup_source, lookup_target = target_dialect, source_dialect
        lookup_column = ConversionMapping.target_value
        output_source = ConversionMapping.target_value
        output_target = ConversionMapping.source_value

    source_codes, target_codes = _dialect_codes(lookup_source, lookup_target)
    source_model = aliased(RdbmsDialect)
    target_model = aliased(RdbmsDialect)
    requested_filters = []
    if source_values:
        normalized_source_values = {value.strip().upper() for value in source_values}
        requested_filters.append(
            func.upper(lookup_column).in_(normalized_source_values)
        )
        if normalized_direction == "reverse":
            # PostgreSQL's parser can emit multiword types without spaces. Match
            # those spellings to database target values by normalized text shape,
            # while keeping this fallback limited to DATA_TYPE rows.
            compact_values = {value.replace(" ", "") for value in normalized_source_values}
            requested_filters.append(
                (
                    func.upper(ConversionCategory.category_name) == "DATA_TYPE"
                )
                & func.replace(func.upper(lookup_column), " ", "").in_(compact_values)
            )
    if source_sql:
        # Fetch candidates by occurrence in the supplied procedure, across
        # categories. Python boundary filtering below removes substring hits.
        requested_filters.append(
            func.upper(literal(source_sql)).like(
                func.concat("%", func.upper(lookup_column), "%")
            )
        )

    statement = (
        select(
            output_source,
            output_target,
            ConversionMapping.metadata_,
            ConversionCategory.category_name,
            ConversionMapping.match_type,
            ConversionMapping.priority,
            ConversionMapping.mapping_id,
            ConversionMapping.is_active,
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
    with SessionLocal() as session:
        result = session.execute(statement).all()
    return [_coerce_mapping_row(row) for row in result]


def _coerce_mapping_row(row) -> _MappingRow:
    """Accept database rows and compact test rows in one representation."""
    values = tuple(row)
    defaults = ("EXACT", 100, 0, True)
    extras = values[4:] + defaults[len(values[4:]):]
    source, target, metadata, category = values[:4]
    return _MappingRow(
        source_value=source,
        target_value=target,
        metadata=metadata if isinstance(metadata, dict) else {},
        category_name=category,
        match_type=str(extras[0] or "EXACT").upper(),
        priority=int(extras[1] if extras[1] is not None else 100),
        mapping_id=int(extras[2] if extras[2] is not None else 0),
        is_active=bool(extras[3]),
    )


def _resolve_mapping_rows(rows, *, direction: str = "forward"):
    """Choose unique best-priority mappings and collect unresolved collisions."""
    grouped: dict[tuple[str, str], list[_MappingRow]] = {}
    for row in rows:
        if not row.is_active:
            continue
        if (
            direction.strip().lower() == "reverse"
            and row.metadata.get("reverse_supported") is not True
        ):
            continue
        key = (row.category_name.strip().upper(), " ".join(row.source_value.strip().upper().split()))
        grouped.setdefault(key, []).append(row)

    resolved: list[_MappingRow] = []
    ambiguities: dict[str, dict[str, list[str]]] = {}
    ambiguous_sources: set[str] = set()

    def rank(row):
        if direction.strip().lower() == "reverse":
            reverse_priority = row.metadata.get("reverse_priority")
            if isinstance(reverse_priority, int):
                return reverse_priority
        return row.priority

    for (category, source), candidates in grouped.items():
        candidates.sort(key=rank)
        best_rank = rank(candidates[0])
        best = [row for row in candidates if rank(row) == best_rank]
        outcomes = {
            (row.target_value, row.match_type, repr(row.metadata))
            for row in best
        }
        if len(outcomes) > 1:
            ambiguities.setdefault(category, {})[source] = list(dict.fromkeys(
                "<NULL>" if row.target_value is None else row.target_value
                for row in best
            ))
            ambiguous_sources.add(source)
            continue
        resolved.append(best[0])
    # Prevent a lower-precedence category from silently supplying a mapping
    # after the preferred category's reverse result was found ambiguous.
    resolved = [
        row for row in resolved
        if " ".join(row.source_value.strip().upper().split()) not in ambiguous_sources
    ]
    return resolved, ambiguities


def _build_mapping_rules(rows) -> dict[str, dict[str, dict[str, Any]]]:
    """Expose selected rows with their match type, priority, and metadata."""
    rules: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        category = row.category_name.strip().upper()
        source = " ".join(row.source_value.strip().upper().split())
        rules.setdefault(category, {})[source] = {
            "target": row.target_value,
            "match_type": row.match_type,
            "priority": row.priority,
            "mapping_id": row.mapping_id,
            "metadata": row.metadata,
            "is_active": row.is_active,
        }
    return rules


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
        if normalized == "TIMESTAMP WITHOUT TIME ZONE":
            lookup_types.add("TIMESTAMP")
        if re.fullmatch(r"TIMESTAMP\s*\(\d+\)\s+WITH\s+TIME\s+ZONE", normalized):
            lookup_types.add("TIMESTAMP WITH TIME ZONE")
    return lookup_types


def _sql_code(sql: str) -> str:
    """Remove literals, quoted identifiers, and comments before source matching."""
    return " ".join(_PROTECTED_SQL.sub(" ", sql).split()).upper()


def _normalize_function_values(
    functions: set[str] | list[str] | tuple[str, ...],
) -> set[str]:
    names = {
        function.strip().upper().removesuffix("()")
        for function in functions
        if function.strip()
    }
    return names | {f"{name}()" for name in names}


def _source_values_in_sql(sql: str, rows, categories: set[str]) -> set[str]:
    """Find fetched source keys in SQL, limited to the requested categories."""
    code = _sql_code(sql)
    found = set()
    for source_value, _, _, category_name in rows:
        if category_name.strip().upper() not in categories:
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


def _build_source_mappings(
    rows, constructs: set[str]
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[str, Any]]]:
    """Build category mappings and first applicable metadata for used constructs."""
    mappings: dict[str, dict[str, dict[str, Any]]] = {}
    construct_metadata: dict[str, dict[str, Any]] = {}
    for source_value, target_value, metadata, category_name in rows:
        source = " ".join(source_value.strip().upper().split())
        category = category_name.strip().upper()
        if source not in constructs:
            continue
        mappings.setdefault(category, {}).setdefault(
            source,
            {
                "target": target_value.strip() if target_value is not None else None,
                "metadata": dict(metadata) if isinstance(metadata, dict) else {},
            },
        )
        if (
            category in _EXECUTABLE_MAPPING_CATEGORIES
            and isinstance(metadata, dict)
            and metadata
        ):
            construct_metadata.setdefault(source, dict(metadata))
    return mappings, construct_metadata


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
    normalized_requested = {" ".join(value.strip().upper().split()) for value in requested}
    compact_requested = {value.replace(" ", "") for value in normalized_requested}
    selected = []
    for row in rows:
        source_value, _, _, category = row
        source = " ".join(source_value.strip().upper().split())
        if category.strip().upper() == "DATA_TYPE" and source in normalized_requested:
            selected.append(row)
    selected_sources = {
        " ".join(row[0].strip().upper().split()) for row in selected
    }
    selected.extend(
        row
        for row in rows
        if row[3].strip().upper() == "DATA_TYPE"
        and " ".join(row[0].strip().upper().split()).replace(" ", "") in compact_requested
        and " ".join(row[0].strip().upper().split()) not in selected_sources
    )
    for source_value, target_value, _, _ in selected:
        if target_value is not None:
            normalized = " ".join(source_value.strip().upper().split())
            mappings.setdefault(normalized, target_value.strip())
    return mappings


def _build_typed_default_mappings(
    rows, requested: set[str]
) -> dict[str, dict[str, str]]:
    """Load default literal rewrites attached to applicable data type rules."""
    mappings: dict[str, dict[str, str]] = {}
    for _, target_value, metadata, _ in _matching_rows(
        rows, requested, "DATA_TYPE"
    ):
        configured = (
            metadata.get("default_value_mappings", {})
            if isinstance(metadata, dict)
            else {}
        )
        if not target_value or not isinstance(configured, dict):
            continue
        target_type = " ".join(target_value.strip().upper().split())
        target_mappings = mappings.setdefault(target_type, {})
        for source_default, target_default in configured.items():
            target_mappings.setdefault(
                " ".join(str(source_default).strip().upper().split()),
                str(target_default).strip(),
            )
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


def _build_output_mappings(
    rows, requested: set[str]
) -> dict[str, dict[str, Any]]:
    mappings = {}
    for source_value, target_value, mapping_metadata, _ in _matching_rows(
        rows, requested, "OUTPUT"
    ):
        if target_value is None:
            continue
        handler_name = (mapping_metadata or {}).get("handler_name")
        handler_options = (mapping_metadata or {}).get("handler_options", {})
        mappings.setdefault(
            source_value.strip().upper(),
            {
                "target": target_value.strip(),
                "handler_name": handler_name.strip() if handler_name else "",
                "handler_options": (
                    dict(handler_options)
                    if isinstance(handler_options, dict)
                    else {}
                ),
            },
        )
    return mappings


def _is_operator_token(value: str) -> bool:
    return bool(re.fullmatch(r"[!<>=~^&#|+*/%\-]+", value.strip()))


def _build_operator_mappings(
    rows, *, direction: str = "forward"
) -> dict[str, str]:
    reverse = direction.strip().lower() == "reverse"
    mappings = {}
    for source_value, target_value, metadata, category_name in rows:
        if category_name.strip().upper() != "OPERATOR":
            continue
        if target_value is None:
            continue
        source = source_value.strip().upper()
        target = target_value.strip()
        if reverse:
            if not isinstance(metadata, dict) or metadata.get("reverse_supported") is not True:
                continue
            target = str(metadata.get("reverse_target") or "").strip()
            if not target:
                continue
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


def _build_temp_table_rules(
    rows, *, direction: str = "forward"
) -> dict[str, dict[str, Any]]:
    """Load database-managed PostgreSQL temp-table rendering rules."""
    rules = {}
    for source_value, target_value, mapping_metadata, category_name in rows:
        if category_name.strip().upper() != "TEMP_TABLE":
            continue
        source = " ".join(source_value.strip().upper().split())
        rule = dict(mapping_metadata) if isinstance(mapping_metadata, dict) else {}
        if direction.strip().lower() == "reverse" and isinstance(
            rule.get("reverse_temp_table"), dict
        ):
            rules.setdefault(source, rule)
        if source not in {"#LOCAL_TEMP", "##GLOBAL_TEMP", "@TABLE_VARIABLE", "TEMP TABLE DROP"}:
            continue
        if target_value is not None:
            rule["target"] = target_value.strip()
        rules.setdefault(source, rule)
    return rules


def _operator_values_in_sql(sql: str) -> set[str]:
    """Collect operator tokens used in SQL code, excluding literals/comments."""
    code = _sql_code(sql)
    return {
        match.group(0).strip().upper()
        for match in re.finditer(r"[!<>=~^&|+*/%-]+", code)
    }


def _temp_table_values_in_sql(sql: str) -> set[str]:
    """Return only temp-table mapping keys needed by this procedure's SQL."""
    code = _sql_code(sql)
    requested = set()
    if re.search(r"##[A-Za-z_][\w$]*", code):
        requested.add("##GLOBAL_TEMP")
        requested.add("TEMP TABLE DROP")
    if re.search(r"(?<!#)#[A-Za-z_][\w$]*", code):
        requested.add("#LOCAL_TEMP")
        requested.add("TEMP TABLE DROP")
    if re.search(r"\bDECLARE\s+@[A-Za-z_][\w$]*\s+(?:AS\s+)?TABLE\b", code, re.IGNORECASE):
        requested.add("@TABLE_VARIABLE")
        requested.add("TEMP TABLE DROP")
    if re.search(r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#{1,2}[A-Za-z_]", code, re.IGNORECASE):
        requested.add("TEMP TABLE DROP")
    if re.search(r"\bCREATE\s+TEMP(?:ORARY)?\s+TABLE\b", code, re.IGNORECASE):
        requested.add("CREATE TEMP TABLE")
    return requested


def _build_function_rules(
    rows, requested_values: set[str], *, direction: str = "forward"
):
    if direction == "reverse":
        from src.converters.postgres_to_mssql.function_handlers import REGISTERED_HANDLERS

        preferred_category = "FUNCTION_REVERSE"
        implemented_handlers = REGISTERED_HANDLERS
    else:
        from src.converters.mssql_to_postgres.function_handlers import IMPLEMENTED_HANDLERS

        preferred_category = "FUNCTION"
        implemented_handlers = IMPLEMENTED_HANDLERS

    mappings: dict[str, str] = {}
    handlers: dict[str, str] = {}
    handler_required: set[str] = set()
    handler_options: dict[str, dict[str, Any]] = {}
    function_rows = list(_matching_rows(rows, requested_values, preferred_category))
    if direction == "reverse":
        # Reuse database-seeded identity mappings from the shared FUNCTION
        # category in reverse. Specialized PostgreSQL handlers above remain
        # first choice; only unchanged function-name pairs are safe to invert.
        for row in _matching_rows(rows, requested_values, "FUNCTION"):
            source_name = row[0].strip().upper().removesuffix("()")
            target_value = str(row[1] or "").strip()
            target_name = target_value.upper().removesuffix("()")
            if source_name and source_name == target_name:
                function_rows.append(row)

    for source_value, target_value, mapping_metadata, _ in function_rows:
        source_name = source_value.strip().upper().removesuffix("()")
        target = target_value.strip() if target_value else None
        handler_name = (mapping_metadata or {}).get("handler_name")
        handler_name = handler_name.strip() if handler_name else None
        direct_target = bool((mapping_metadata or {}).get("direct_target"))
        supported_handler = (
            handler_name is not None
            and handler_name.casefold() in implemented_handlers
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
    source_constructs: set[str] | list[str] | tuple[str, ...] = (),
    source_sql: str = "",
    direction: str = "forward",
) -> ProcedureMappings:
    """Load procedure mappings in the requested mapping direction.

    Reverse mode matches requested constructs against stored target values and
    returns the stored source values.
    """
    direction = direction.strip().lower()
    if direction not in {"forward", "reverse"}:
        raise ValueError("Mapping direction must be 'forward' or 'reverse'.")

    data_type_values = _normalize_data_types(source_types)
    syntax_values = _normalize_constructs(syntax_constructs)
    output_values = _normalize_constructs(outputs)
    function_values = _normalize_function_values(functions)
    explicit_source_constructs = _normalize_constructs(source_constructs)
    operator_values = _operator_values_in_sql(source_sql)
    temp_table_values = _temp_table_values_in_sql(source_sql)
    requested_values = (
        data_type_values
        | syntax_values
        | output_values
        | function_values
        | explicit_source_constructs
        | operator_values
        | temp_table_values
    )
    rows = _load_mapping_rows(
        source_dialect,
        target_dialect,
        requested_values,
        source_sql=source_sql,
        direction=direction,
    )
    rows, mapping_ambiguities = _resolve_mapping_rows(rows, direction=direction)

    logger.info(
        "Loaded mapping rows  '%s'", rows)

    data_type_values.update(
        _source_values_in_sql(source_sql, rows, {"DATA_TYPE"})
    )
    data_types = _build_data_type_mappings(rows, data_type_values)
    data_type_ambiguities = mapping_ambiguities.get("DATA_TYPE", {})
    mapping_origin = "reverse" if direction == "reverse" else "direct"
    data_type_origins = {source: mapping_origin for source in data_types}
    source_constructs = _source_values_in_sql(
        source_sql, rows, _EXECUTABLE_MAPPING_CATEGORIES
    )
    source_constructs.update(explicit_source_constructs)
    # Include exact source values found in the procedure across categories;
    # consumers can use the category-specific target and handler metadata.
    source_mappings, construct_metadata = _build_source_mappings(
        rows, source_constructs
    )
    (
        function_mappings,
        function_handlers,
        handler_required,
        function_handler_options,
    ) = _build_function_rules(
        rows,
        function_values | source_constructs,
        direction=direction,
    )
    syntax_mappings, syntax_metadata = _build_syntax_rules(rows, syntax_values)
    return ProcedureMappings(
        data_types=data_types,
        data_type_ambiguities=data_type_ambiguities,
        data_type_origins=data_type_origins,
        typed_default_mappings=_build_typed_default_mappings(rows, data_type_values),
        syntax=syntax_mappings,
        syntax_metadata=syntax_metadata,
        construct_metadata=construct_metadata,
        outputs=_build_output_mappings(rows, output_values),
        operator_mappings=_build_operator_mappings(rows, direction=direction),
        function_mappings=function_mappings,
        function_handlers=function_handlers,
        handler_required=handler_required,
        function_handler_options=function_handler_options,
        compound_assignment_mappings=_build_compound_assignment_mappings(rows),
        temp_table_rules=_build_temp_table_rules(rows, direction=direction),
        source_mappings=source_mappings,
        mapping_ambiguities=mapping_ambiguities,
        mapping_rules=_build_mapping_rules(rows),
    )
