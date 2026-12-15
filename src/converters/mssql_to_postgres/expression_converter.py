"""MSSQL expression IR to PostgreSQL-target IR mappings."""

import re
from copy import deepcopy
from dataclasses import fields, is_dataclass
from typing import Callable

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
from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    find_mapped_function_calls,
    rewrite_tsql_operators,
)


class MSSQLExpressionConverter:
    """Apply known function/operator mappings recursively to expression IR."""

    def __init__(
        self,
        datatype_mappings: dict[str, str] | None = None,
        function_mappings: dict[str, str] | None = None,
        operator_mappings: dict[str, str] | None = None,
        function_handlers: dict[str, str] | None = None,
        expression_translator: Callable[[str], str] | None = None,
    ):
        self.datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
        self.function_mappings = {
            source.strip().upper().removesuffix("()"): target.strip()
            for source, target in (function_mappings or {}).items()
        }
        self.operator_mappings = {
            source.strip().upper(): target
            for source, target in (operator_mappings or {}).items()
        }
        self.function_handlers = {
            source.strip().upper().removesuffix("()"): target
            for source, target in (function_handlers or {}).items()
        }
        self.expression_translator = expression_translator
        self.applied_function_mappings: list[dict[str, str]] = []
        self.applied_operator_mappings: list[dict[str, str]] = []

    def convert(self, node):
        if isinstance(node, VariableDeclaration):
            converted = deepcopy(node)
            mapped, _ = self.datatype_converter.convert_with_status(node.data_type)
            converted.data_type = mapped
            if node.initial_value:
                converted.initial_value = self._map_text(node.initial_value)
            return converted
        if isinstance(node, RawExpression):
            converted = deepcopy(node)
            converted.source_text = self._map_text(node.source_text)
            return converted
        if isinstance(node, FunctionCall):
            source_sql = getattr(node, "original_sql", None)
            if (
                self.expression_translator
                and node.name.strip().upper() in self.function_handlers
                and isinstance(source_sql, str)
                and source_sql.strip()
            ):
                return RawExpression(
                    source_text=self._map_text(source_sql),
                    location=node.location,
                    original_sql=node.original_sql,
                    metadata=dict(node.metadata),
                )
            converted = deepcopy(node)
            mapping = self.function_mappings.get(node.name.upper())
            mapped_function = self._mapped_function_name(mapping) if mapping else None
            if mapped_function and mapping and mapping.strip().endswith("()"):
                self._record(self.applied_function_mappings, node.name, mapping)
                converted.name = mapped_function
                converted.arguments = [self.convert(item) for item in node.arguments]
                return converted
            if mapping and not node.arguments:
                self._record(self.applied_function_mappings, node.name, mapping)
                return RawExpression(
                    source_text=mapping,
                    location=node.location,
                    original_sql=node.original_sql,
                    metadata=dict(node.metadata),
                )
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
                if is_dataclass(value):
                    setattr(converted, item.name, self.convert(value))
                elif isinstance(value, (list, dict)):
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
            return [self.convert(item) for item in node]
        if isinstance(node, dict):
            return {key: self.convert(value) for key, value in node.items()}
        if isinstance(node, str):
            return self._map_text(node)
        if is_dataclass(node):
            return deepcopy(node)
        return node

    def _map_text(self, text: str) -> str:
        if self.expression_translator and self.function_handlers:
            mapped_handlers = find_mapped_function_calls(
                text, self.function_handlers
            )
            if mapped_handlers:
                return self.expression_translator(text)

        result = text
        for source, target in self.function_mappings.items():
            function_name = self._mapped_function_name(target)
            if function_name and target.rstrip().endswith("()"):
                pattern = rf"\b{re.escape(source)}\s*\("
                replacement = f"{function_name}("
            else:
                # Expression-valued DB rules can be applied generically when
                # the source function has no arguments (for example GETUTCDATE).
                pattern = rf"\b{re.escape(source)}\s*\(\s*\)"
                replacement = target
            result, count = re.subn(pattern, replacement, result, flags=re.IGNORECASE)
            if count:
                self._record(self.applied_function_mappings, source, target)
        result, applied_operators = rewrite_tsql_operators(
            result, self.operator_mappings
        )
        for mapping in applied_operators:
            self._record(
                self.applied_operator_mappings,
                mapping["source"],
                mapping["target"],
            )
        return result

    @staticmethod
    def _mapped_function_name(target: str) -> str | None:
        """Return a simple target function name; expressions need a handler."""
        match = re.fullmatch(r"\s*([A-Za-z_][\w$]*)\s*\(\s*\)\s*", target)
        if match:
            return match.group(1)
        match = re.fullmatch(r"\s*([A-Za-z_][\w$]*)\s*", target)
        return match.group(1) if match else None

    @staticmethod
    def _record(collection: list[dict[str, str]], source: str, target: str) -> None:
        mapping = {"source": source, "target": target}
        if mapping not in collection:
            collection.append(mapping)
