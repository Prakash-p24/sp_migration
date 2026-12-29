"""Coordinates the registered parser-to-generator path for a dialect pair."""

import logging

from src.core.migration_engine import MigrationNotImplementedError
from src.core.registry import ComponentRegistry
from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.converters.postgres_to_mssql.procedure_converter import PostgreSQLProcedureConverter
from src.database.migration_history import (
    create_migration_history,
    finish_migration_history,
)
from src.formatters.base import OutputFormattingError
from src.formatters.registry import output_formatter_registry
from src.generators.postgres_generator import PostgreSQLGenerator
from src.generators.mssql_generator import MSSQLGenerator
from src.parsers.mssql_parser import MSSQLParser
from src.parsers.postgres_parser import PostgreSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor
from src.visitors.postgres_ir_visitor import PostgreSQLIRVisitor

logger = logging.getLogger(__name__)


SUPPORTED_DIALECTS = frozenset({"mssql", "postgres", "mysql"})

SOURCE_PARSERS = {
    "mssql": MSSQLParser,
    "postgres": PostgreSQLParser,
}
SOURCE_VISITORS = {
    "mssql": MSSQLIRVisitor,
    "postgres": PostgreSQLIRVisitor,
}
PAIR_CONVERTERS = {
    ("mssql", "postgres"): MSSQLProcedureConverter,
    ("postgres", "mssql"): PostgreSQLProcedureConverter,
}
TARGET_GENERATORS = {
    "postgres": PostgreSQLGenerator,
    "mssql": MSSQLGenerator,
}


def build_component_registry(
    source_dialect: str,
    target_dialect: str,
) -> ComponentRegistry:
    """Build a registry containing components selected for one dialect pair."""
    source = source_dialect.strip().lower()
    target = target_dialect.strip().lower()
    registry = ComponentRegistry()

    parser = SOURCE_PARSERS.get(source)
    visitor = SOURCE_VISITORS.get(source)
    converter = PAIR_CONVERTERS.get((source, target))
    generator = TARGET_GENERATORS.get(target)

    if parser is not None:
        registry.register_parser(source, parser)
    if visitor is not None:
        registry.register_visitor(source, visitor)
    if converter is not None:
        registry.register_converter(source, target, converter)
    if generator is not None:
        registry.register_generator(target, generator)
    return registry


class MigrationHistoryPersistenceError(RuntimeError):
    """Raised when a failed migration cannot be recorded in the history table."""


class MigrationPipeline:
    def __init__(self, component_registry: ComponentRegistry | None = None):
        self.component_registry = component_registry

    def run(
        self,
        source_sql: str,
        source_dialect: str,
        target_dialect: str = "postgres",
        max_sp: int = None,
    ):
        # Keep max_sp in the call signature for compatibility, but the request
        # limit is intentionally disabled until its enforcement is implemented.
        effective_max_sp = None
        logger.info(
            "Stored procedure limit max_sp=%s; limit enforcement is disabled.",
            effective_max_sp,
        )
        source = source_dialect.strip().lower()
        target = target_dialect.strip().lower()
        migration_id = create_migration_history(source, target, source_sql)
        stage = "request_validation"
        procedure_name = None
        issues: list[dict[str, object]] = []

        try:
            if source not in SUPPORTED_DIALECTS:
                raise ValueError(
                    "Unsupported source dialect. Supported values: mssql, postgres, mysql."
                )
            if target not in SUPPORTED_DIALECTS:
                raise ValueError(
                    "Unsupported target dialect. Supported values: mssql, postgres, mysql."
                )

            registry = self.component_registry or build_component_registry(source, target)
            path = registry.get_path(source, target)
            if path is None:
                raise MigrationNotImplementedError(
                    f"Migration from {source} to {target} is not implemented yet."
                )

            stage = "parsing"
            tree = path.parser_factory().parse(source_sql)
            stage = "ir_visitation"
            procedures = path.visitor_factory().visit(tree)
            logger.info(
                "Parsed %d stored procedure(s) from request.", len(procedures)
            )
            for procedure in procedures:
                procedure.header.target_dialect = target
            logger.info(
                "Common IR generated for %s to %s migration: %s",
                source,
                target,
                procedures,
            )
            if procedures:
                procedure_names = [self._procedure_name(item) for item in procedures]
                procedure_name = ", ".join(name for name in procedure_names if name) or None
            if not procedures:
                raise ValueError(
                    "The SQL parsed successfully, but it does not contain a supported stored procedure."
                )
            # if len(procedures) > max_sp:
            #     raise ValueError(
            #         f"Request contains {len(procedures)} stored procedures, "
            #         f"which exceeds max_sp={max_sp}."
            #     )
            formatter = output_formatter_registry.get(target)
            formatting_issues = []
            converted_parts = []
            for procedure in procedures:
                current_procedure_name = self._procedure_name(procedure)
                stage = "ir_conversion"
                target_ir = path.converter_factory().convert(procedure)
                logger.info(
                    "%s-target IR generated for procedure %s.",
                    target,
                    current_procedure_name or "<unnamed>",
                )
                issues.extend(
                    {
                        "severity": "warning",
                        "stage": stage,
                        "procedure": current_procedure_name,
                        **warning,
                    }
                    for warning in target_ir.metadata.get("warnings", [])
                )

                stage = "sql_generation"
                generated_code = path.generator_factory().generate(target_ir)
                stage = "sql_formatting"
                try:
                    converted_part = formatter.format(generated_code)
                except OutputFormattingError as exc:
                    converted_part = generated_code
                    formatting_issues.append({
                        "severity": "warning",
                        "stage": stage,
                        "code": "OUTPUT_FORMATTING_FAILED",
                        "message": str(exc),
                    })
                    logger.warning(
                        "Generated %s SQL was retained without formatting for migration %s: %s",
                        target,
                        migration_id,
                        exc,
                    )
                converted_parts.append(converted_part.strip())

            converted_code = "\n\n".join(
                part for part in converted_parts if part
            )
            stage = "history_success_persistence"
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
                "converted_code": converted_code
            },
        }

    @staticmethod
    def _procedure_name(procedure) -> str | None:
        name = getattr(procedure.header, "procedure_name", None)
        if not name:
            return None
        schema = getattr(procedure.header, "schema", None)
        return f"{schema}.{name}" if schema else name
