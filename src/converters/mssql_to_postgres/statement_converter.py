"""Convert common statement nodes into PostgreSQL-target IR nodes."""

from copy import deepcopy

from src.converters.mssql_to_postgres.expression_converter import MSSQLExpressionConverter
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    transpile_tsql_statement_to_postgres,
)
from src.ir.enums import SelectIntent, StatementKind
from src.ir.statements import Statement, UnsupportedStatement


def build_variable_name_map(parameters, declarations) -> dict[str, str]:
    """Map declared MSSQL variable names to their PostgreSQL IR identifiers."""
    result = {}
    for item in [*parameters, *declarations]:
        name = getattr(item, "name", "")
        source_name = name[1:] if name.startswith("@") else name
        if source_name:
            result[source_name.casefold()] = source_name.lower()
    return result


class MSSQLStatementConverter:
    def __init__(
        self,
        datatype_mappings: dict[str, str] | None = None,
        variable_names: dict[str, str] | None = None,
    ):
        self.expression_converter = MSSQLExpressionConverter(datatype_mappings)
        self.variable_names = variable_names or {}

    def convert(self, node: Statement) -> Statement:
        """Convert known expressions recursively and retain statement ordering."""
        converted = deepcopy(node)
        if isinstance(converted, UnsupportedStatement):
            converted.metadata = {
                **converted.metadata,
                "conversion_status": "unsupported",
            }
            converted.attributes = deepcopy(node.attributes)
        else:
            converted.attributes = {
                key: self._convert_attribute(value)
                for key, value in node.attributes.items()
            }
            self._translate_embedded_sql(node, converted)
        converted.body = [self.convert(item) for item in node.body]
        converted.else_body = [self.convert(item) for item in node.else_body]
        return converted

    def _translate_embedded_sql(self, source: Statement, converted: Statement) -> None:
        """Translate a DML statement fragment, never the enclosing procedure."""
        statement_kind = source.statement_type
        if statement_kind not in {
            StatementKind.SELECT,
            StatementKind.INSERT,
            StatementKind.UPDATE,
            StatementKind.DELETE,
        } or not source.original_sql:
            return

        intent = source.intent or source.attributes.get("intent")
        if statement_kind == StatementKind.SELECT:
            if intent in {
                SelectIntent.VARIABLE_ASSIGNMENT.value,
                SelectIntent.INTO_TABLE.value,
            } or any(
                source.attributes.get(key)
                for key in ("into", "top_percent", "top_with_ties")
            ):
                return

        converted.metadata = {
            **converted.metadata,
            "postgres_sql": transpile_tsql_statement_to_postgres(
                source.original_sql,
                statement_kind.value.lower(),
                self.variable_names,
            ),
        }

    def _convert_attribute(self, value):
        if isinstance(value, Statement):
            return self.convert(value)
        if isinstance(value, list):
            return [self._convert_attribute(item) for item in value]
        if isinstance(value, dict):
            return {key: self._convert_attribute(item) for key, item in value.items()}
        return self.expression_converter.convert(value)
