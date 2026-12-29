"""Apply PostgreSQL-to-MSSQL data type mappings supplied by the database."""

from __future__ import annotations

from functools import lru_cache
import re


def normalize_postgres_type_name(data_type: str) -> str:
    """Normalize case, whitespace, and schema prefixes without type aliases."""
    text = " ".join(str(data_type or "").strip().split())
    if not text:
        return ""
    if text.lower().startswith("pg_catalog."):
        text = text[len("pg_catalog."):].strip()
    upper = text.upper()
    # Move PostgreSQL's timestamp precision after the canonical type name so
    # the seeded base mapping can be found and the precision can be retained.
    zoned_timestamp = re.fullmatch(
        r"TIMESTAMP\s*(?:\((\d+)\))?\s+WITH\s+TIME\s+ZONE", upper
    )
    if zoned_timestamp:
        precision = zoned_timestamp.group(1)
        return f"TIMESTAMP WITH TIME ZONE({precision})" if precision else "TIMESTAMP WITH TIME ZONE"
    match = re.fullmatch(r"([A-Z_][A-Z0-9_ ]*?)\s*(?:\((.*)\))?", upper)
    if not match:
        return upper
    base = " ".join(match.group(1).split())
    args = match.group(2)
    if args is not None:
        return f"{base}({args.strip()})"
    return base


def is_postgres_array_type(data_type: str) -> bool:
    """Return True when the PostgreSQL type denotes an array type."""
    normalized = normalize_postgres_type_name(data_type)
    return normalized.endswith("[]") or " ARRAY" in normalized or normalized == "ARRAY"


@lru_cache(maxsize=256)
def _sqlglot_type_spelling(data_type: str) -> str:
    """Return SQLGlot's PostgreSQL spelling for a database-provided type key."""
    try:
        import sqlglot

        expression = sqlglot.parse_one(
            f"CAST(NULL AS {data_type})", read="postgres"
        )
        data_type_node = expression.find(sqlglot.exp.DataType)
        if data_type_node is not None:
            return normalize_postgres_type_name(
                data_type_node.sql(dialect="postgres")
            )
    except Exception:
        pass
    return normalize_postgres_type_name(data_type)


def _expand_sqlglot_type_spellings(mapping: dict[str, str]) -> dict[str, str]:
    """Index DB type rules by their source and SQLGlot-canonical spellings."""
    expanded = dict(mapping)
    for source, target in mapping.items():
        expanded.setdefault(_sqlglot_type_spelling(source), target)
    return expanded


class PostgreSQLDataTypeConverter:
    """Map PostgreSQL data types to MSSQL T-SQL types."""

    def __init__(
        self,
        mappings: dict[str, str] | None = None,
        overrides: dict[str, str] | None = None,
    ):
        self.db_mappings = {
            normalize_postgres_type_name(source): str(target).strip()
            for source, target in (mappings or {}).items()
            if target is not None and str(target).strip()
        }
        self.db_mappings = _expand_sqlglot_type_spellings(self.db_mappings)
        self.overrides = {
            normalize_postgres_type_name(source): str(target).strip()
            for source, target in (overrides or {}).items()
            if target is not None and str(target).strip()
        }
        self.overrides = _expand_sqlglot_type_spellings(self.overrides)
        self.applied_mappings: list[dict[str, str]] = []

    def convert(self, data_type: str) -> str:
        """Convert a PostgreSQL type to MSSQL, returning the original if unmapped."""
        return self.convert_with_status(data_type)[0]

    def convert_with_status(self, data_type: str) -> tuple[str, bool]:
        """Return ``(mapped_type, found)`` for a PostgreSQL data type."""
        raw = str(data_type or "").strip()
        if not raw:
            return raw, False
        if is_postgres_array_type(raw):
            return raw, False

        normalized = normalize_postgres_type_name(raw)
        match = re.fullmatch(r"([A-Z_][A-Z0-9_ ]*?)\s*(?:\((.*)\))?", normalized)
        if not match:
            return raw, False

        base = " ".join(match.group(1).split())
        arguments = match.group(2).strip() if match.group(2) is not None else None

        base_candidates = (normalized, base) if normalized != base else (normalized,)
        def find_mapping(mapping: dict[str, str]) -> str | None:
            for candidate in base_candidates:
                if candidate in mapping:
                    return mapping[candidate]
            # Some parser and database type spellings differ only by whitespace
            # (for example CHARACTERVARYING vs CHARACTER VARYING). Compare the
            # database-provided names, without embedding PostgreSQL type names here.
            compact_candidates = {candidate.replace(" ", "") for candidate in base_candidates}
            return next(
                (
                    value
                    for key, value in mapping.items()
                    if key.replace(" ", "") in compact_candidates
                ),
                None,
            )

        target_name = find_mapping(self.overrides)
        if target_name is None:
            target_name = find_mapping(self.db_mappings)

        if target_name is None:
            return raw, False

        rendered = target_name
        if arguments is not None and "(" not in target_name:
            rendered = f"{target_name}({arguments})"
        mapping = {"source": raw, "target": rendered}
        if mapping not in self.applied_mappings:
            self.applied_mappings.append(mapping)
        return rendered, True

