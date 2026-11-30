"""Coordinates parser, IR visitor, converter, generator and validators."""

from src.core.migration_engine import MigrationNotImplementedError
from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.generators.postgres_generator import PostgreSQLGenerator
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor


class MigrationPipeline:
    def run(self, source_sql: str, source_dialect: str, target_dialect: str = "postgres"):
        source = source_dialect.strip().lower()
        target = target_dialect.strip().lower()
        if source not in {"mssql", "mysql"}:
            raise ValueError("Unsupported source dialect. Supported values: mssql, mysql.")
        if target != "postgres":
            raise ValueError("Unsupported target dialect. Supported value: postgres.")
        if source == "mysql":
            raise MigrationNotImplementedError(
                "MySQL parsing is not implemented yet because the project does not "
                "have a MySQL grammar."
            )

        parser = MSSQLParser()
        tree = parser.parse(source_sql)
        procedures = MSSQLIRVisitor().visit(tree)
        if not procedures:
            raise ValueError(
                "The SQL parsed successfully, but it does not contain a "
                "CREATE, ALTER, or CREATE OR ALTER procedure."
            )
        if len(procedures) > 1:
            raise ValueError("Submit one stored procedure per migration request.")
        postgres_ir = MSSQLProcedureConverter().convert(procedures[0])
        generator = PostgreSQLGenerator()
        converted_code = generator.generate(postgres_ir)
        return {
            "status_code": 200,
            "message": "Stored procedure converted successfully.",
            "data": {
                "source": source,
                "target": target,
                "converted_code": converted_code,
            },
        }
