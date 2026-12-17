"""PostgreSQL expression IR to MSSQL-target expression IR converter."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields, is_dataclass
from typing import Callable

from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter
from src.converters.postgres_to_mssql.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    transpile_postgres_expression_to_tsql,
)
from src.ir.expressions import (
    AggregateExpression,
    BinaryExpression,
    BooleanExpression,
    CaseExpression,
    CastExpression,
    ExistsExpression,
    FunctionCall,
    InExpression,
    RawExpression,
    SubqueryExpression,
    UnaryExpression,
    WindowExpression,
)
from src.ir.procedure import VariableDeclaration


class PostgreSQLExpressionConverter:
    """Recursively translate PostgreSQL expression IR nodes and fragments to T-SQL."""

    def __init__(
        self,
        datatype_converter: PostgreSQLDataTypeConverter | None = None,
        variable_names: dict[str, str] | None = None,
        function_mappings: dict[str, str] | None = None,
        function_handlers: dict[str, str] | None = None,
        function_handler_options: dict[str, dict] | None = None,
        operator_mappings: dict[str, str] | None = None,
        expression_translator: Callable[[str, bool], str] | None = None,
    ):
        self.datatype_converter = datatype_converter or PostgreSQLDataTypeConverter()
        self.variable_names = variable_names or {}
        self.function_mappings = function_mappings or {}
        self.function_handlers = function_handlers or {}
        self.function_handler_options = function_handler_options or {}
        self.operator_mappings = operator_mappings or {}
        self.expression_translator = expression_translator
        self.applied_function_mappings: list[dict[str, str]] = []
        self.applied_operator_mappings: list[dict[str, str]] = []

    def convert(self, node, *, boolean_value_context: bool = False):
        if isinstance(node, VariableDeclaration):
            converted = deepcopy(node)
            mapped, _ = self.datatype_converter.convert_with_status(node.data_type)
            converted.data_type = mapped
            if node.initial_value:
                converted.initial_value = self.map_text(
                    node.initial_value,
                    boolean_value_context=(mapped.upper() == "BIT"),
                )
            return converted
        if isinstance(node, RawExpression):
            converted = deepcopy(node)
            converted.source_text = self.map_text(
                node.source_text,
                boolean_value_context=boolean_value_context,
            )
            converted.metadata = {
                **converted.metadata,
                "expression_unclassified": False,
                "target_dialect": "mssql",
            }
            return converted
        if isinstance(node, FunctionCall):
            source_sql = getattr(node, "original_sql", None)
            if isinstance(source_sql, str) and source_sql.strip():
                return RawExpression(
                    source_text=self.map_text(source_sql),
                    location=node.location,
                    original_sql=node.original_sql,
                    metadata={**node.metadata, "target_dialect": "mssql"},
                )
            converted = deepcopy(node)
            converted.arguments = [self.convert(item) for item in node.arguments]
            return converted
        if isinstance(node, BinaryExpression):
            converted = deepcopy(node)
            converted.operator = self.operator_mappings.get(
                node.operator.strip().upper(), node.operator
            )
            converted.left = self.convert(node.left) if node.left else None
            converted.right = self.convert(node.right) if node.right else None
            return converted
        if isinstance(node, (UnaryExpression, CastExpression)):
            converted = deepcopy(node)
            for item in fields(node):
                value = getattr(node, item.name)
                if is_dataclass(value) or isinstance(value, (list, dict)):
                    setattr(converted, item.name, self.convert(value))
            if isinstance(converted, CastExpression):
                converted.data_type = self.datatype_converter.convert(node.data_type)
            return converted
        if isinstance(
            node,
            (
                BooleanExpression,
                CaseExpression,
                ExistsExpression,
                InExpression,
                SubqueryExpression,
                WindowExpression,
                AggregateExpression,
            ),
        ):
            converted = deepcopy(node)
            for item in fields(node):
                value = getattr(node, item.name)
                setattr(converted, item.name, self.convert(value))
            return converted
        if isinstance(node, list):
            return [self.convert(item, boolean_value_context=boolean_value_context) for item in node]
        if isinstance(node, dict):
            return {
                key: self.convert(value, boolean_value_context=boolean_value_context)
                for key, value in node.items()
            }
        if isinstance(node, str):
            return self.map_text(node, boolean_value_context=boolean_value_context)
        if is_dataclass(node):
            return deepcopy(node)
        return node

    def map_text(self, text: str, *, boolean_value_context: bool = False) -> str:
        if not text or not text.strip():
            return text
        if self.expression_translator is not None:
            return self.expression_translator(text, boolean_value_context)
        return transpile_postgres_expression_to_tsql(
            text,
            variable_names=self.variable_names,
            function_handlers=self.function_handlers,
            datatype_converter=self.datatype_converter,
            function_handler_options=self.function_handler_options,
            function_mappings=self.function_mappings,
            operator_mappings=self.operator_mappings,
            boolean_value_context=boolean_value_context,
        )


def map_typed_default(
    value: str,
    target_type: str,
    expression_converter: PostgreSQLExpressionConverter,
    typed_default_mappings: dict[str, dict[str, str]] | None = None,
) -> str:
    """Convert PostgreSQL parameter/variable default expressions to T-SQL defaults."""
    literal = str(value).strip()
    while literal.startswith("(") and literal.endswith(")"):
        depth = 0
        wraps = True
        for index, char in enumerate(literal):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(literal) - 1:
                    wraps = False
                    break
        if not wraps or depth != 0:
            break
        literal = literal[1:-1].strip()

    normalized_type = " ".join(str(target_type).strip().upper().split())
    normalized_lit = " ".join(literal.upper().split())

    if typed_default_mappings:
        configured = typed_default_mappings.get(normalized_type, {}).get(normalized_lit)
        if configured is not None:
            return configured

    if normalized_type == "BIT":
        stripped = normalized_lit.strip("'")
        if stripped in {"TRUE", "T", "YES", "ON", "1"}:
            return "1"
        if stripped in {"FALSE", "F", "NO", "OFF", "0"}:
            return "0"

    try:
        return expression_converter.map_text(
            value,
            boolean_value_context=(normalized_type == "BIT"),
        )
    except SQLFragmentTranslationError:
        return value
