"""Coordinates parser, IR visitor, converter, generator and validators."""

import logging

from src.core.migration_engine import MigrationNotImplementedError
from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.database.migration_history import (
    create_migration_history,
    finish_migration_history,
)
from src.formatters.base import OutputFormattingError
from src.formatters.registry import output_formatter_registry
from src.generators.postgres_generator import PostgreSQLGenerator
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor

logger = logging.getLogger(__name__)


class MigrationHistoryPersistenceError(RuntimeError):
    """Raised when a failed migration cannot be recorded in the history table."""


class MigrationPipeline:
    def run(
        self,
        source_sql: str,
        source_dialect: str,
        target_dialect: str = "postgres",
        target_version: str = "16",
    ):
        source = source_dialect.strip().lower()
        target = target_dialect.strip().lower()
        migration_id = create_migration_history(source, target, source_sql)
        stage = "request_validation"
        procedure_name = None
        issues: list[dict[str, object]] = []

        try:
            if source not in {"mssql", "mysql"}:
                raise ValueError("Unsupported source dialect. Supported values: mssql, mysql.")
            if target != "postgres":
                raise ValueError("Unsupported target dialect. Supported value: postgres.")
            if str(target_version) not in {"16", "17", "18", "19"}:
                raise ValueError(
                    "Unsupported PostgreSQL target version. Supported majors: 16, 17, 18, 19."
                )
            if source == "mysql":
                raise MigrationNotImplementedError(
                    "MySQL parsing is not implemented yet because the project does not "
                    "have a MySQL grammar."
                )

            stage = "parsing"
            tree = MSSQLParser().parse(source_sql)
            stage = "ir_visitation"
            procedures = MSSQLIRVisitor().visit(tree)
            logger.info("SQL Server IR generated successfully for procedure %s.", procedures)
            if procedures:
                procedure_names = [self._procedure_name(item) for item in procedures]
                procedure_name = ", ".join(name for name in procedure_names if name) or None
            if not procedures:
                raise ValueError(
                    "The SQL parsed successfully, but it does not contain a "
                    "CREATE, ALTER, or CREATE OR ALTER procedure."
                )
            if len(procedures) > 1:
                raise ValueError("Submit one stored procedure per migration request.")

            procedure_name = self._procedure_name(procedures[0]) or procedure_name
            stage = "ir_conversion"
            postgres_ir = MSSQLProcedureConverter().convert(procedures[0])
            logger.info("PostgreSQL IR generated successfully for procedure %s.", postgres_ir)
            issues.extend(
                {"severity": "warning", "stage": stage, **warning}
                for warning in postgres_ir.metadata.get("warnings", [])
            )

            stage = "sql_generation"
            generated_code = PostgreSQLGenerator().generate(
                postgres_ir, target_version=str(target_version)
            )
            stage = "sql_formatting"
            formatter = output_formatter_registry.get(target)
            formatting_issues = []
            try:
                converted_code = formatter.format(generated_code)
            except OutputFormattingError as exc:
                converted_code = generated_code
                formatting_issues.append({
                    "severity": "warning",
                    "stage": stage,
                    "code": "OUTPUT_FORMATTING_FAILED",
                    "message": str(exc),
                })
                logger.warning(
                    "Generated PostgreSQL SQL was retained without formatting for migration %s: %s",
                    migration_id,
                    exc,
                )
            finish_migration_history(
                migration_id,
                status="COMPLETED",
                procedure_name=procedure_name,
                converted_code=converted_code,
                issues=formatting_issues,
            )
        except Exception as exc:
            issues.append({
                "severity": "error",
                "stage": stage,
                "error_type": type(exc).__name__,
                "message": str(exc),
            })
            try:
                finish_migration_history(
                    migration_id,
                    status="FAILED",
                    procedure_name=procedure_name,
                    converted_code=None,
                    issues=issues,
                )
            except Exception as history_error:
                logger.exception(
                    "Could not update migration history row %s after conversion failure.",
                    migration_id,
                )
                raise MigrationHistoryPersistenceError(
                    f"Migration {migration_id} failed with {type(exc).__name__}: {exc}; "
                    f"could not persist its FAILED history status: {history_error}"
                ) from history_error
            raise

        return {
            "status_code": 200,
            "message": (
                "Stored procedure converted with formatting warnings."
                if formatting_issues
                else "Stored procedure converted successfully."
            ),
            "data": {
                "source": source,
                "target": target,
                "target_version": str(target_version),
                "converted_code": converted_code
                # "issues": formatting_issues,
            },
        }

    @staticmethod
    def _procedure_name(procedure) -> str | None:
        name = getattr(procedure.header, "procedure_name", None)
        if not name:
            return None
        schema = getattr(procedure.header, "schema", None)
        return f"{schema}.{name}" if schema else name
