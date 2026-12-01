"""Persistence helpers for stored-procedure migration audit records."""

from sqlalchemy import func, select


def create_migration_history(
    source: str,
    target: str,
    source_code: str,
) -> int:
    """Create a PENDING audit row and return its migration ID."""
    from src.database.connection import SessionLocal
    from src.database.models import SpMigrationHistory

    source_id = _dialect_id(source)
    target_id = _dialect_id(target)
    if source_id is None or target_id is None:
        missing = source if source_id is None else target
        raise ValueError(f"No active database dialect mapping exists for {missing!r}.")

    with SessionLocal() as session:
        record = SpMigrationHistory(
            source_dialect_id=source_id,
            target_dialect_id=target_id,
            procedure_name="UNKNOWN",
            source_code=source_code,
            status="PENDING",
            issues=[],
        )
        session.add(record)
        session.commit()
        session.refresh(record)
        return record.migration_id


def finish_migration_history(
    migration_id: int,
    *,
    status: str,
    procedure_name: str | None,
    converted_code: str | None,
    issues: list[dict[str, object]],
) -> None:
    """Save the final outcome, generated code, and warnings/errors."""
    from src.database.connection import SessionLocal
    from src.database.models import SpMigrationHistory

    with SessionLocal() as session:
        record = session.get(SpMigrationHistory, migration_id)
        if record is None:
            raise LookupError(f"Migration history row {migration_id} was not found.")
        if procedure_name:
            record.procedure_name = procedure_name[:255]
        record.status = status
        record.converted_code = converted_code
        record.issues = issues
        session.commit()


def _dialect_id(dialect: str) -> int | None:
    from src.database.connection import SessionLocal
    from src.database.models import RdbmsDialect

    code = dialect.strip().upper()
    aliases = {
        "MSSQL": {"MSSQL", "SQLSERVER", "TSQL"},
        "SQLSERVER": {"MSSQL", "SQLSERVER", "TSQL"},
        "TSQL": {"MSSQL", "SQLSERVER", "TSQL"},
        "POSTGRES": {"POSTGRES", "POSTGRESQL", "PG"},
        "POSTGRESQL": {"POSTGRES", "POSTGRESQL", "PG"},
        "PG": {"POSTGRES", "POSTGRESQL", "PG"},
    }
    codes = aliases.get(code, {code})
    statement = (
        select(RdbmsDialect.dialect_id)
        .where(
            func.upper(RdbmsDialect.dialect_code).in_(codes),
            RdbmsDialect.is_active.is_(True),
        )
        .limit(1)
    )
    with SessionLocal() as session:
        return session.scalar(statement)
