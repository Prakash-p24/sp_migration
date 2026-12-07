"""Convert common MSSQL procedure IR into PostgreSQL-target IR."""

from copy import deepcopy
from dataclasses import fields, is_dataclass
import re

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.function_handlers import REGISTERED_HANDLERS
from src.converters.mssql_to_postgres.statement_converter import (
    MSSQLStatementConverter,
    build_variable_name_map,
    build_variable_type_map,
)
from src.converters.mssql_to_postgres.sqlglot_transpiler import extract_tsql_data_types
from src.database.metadata_reader import load_procedure_mappings
from src.ir.procedure import Procedure
from src.ir.enums import StatementKind
from src.ir.statements import Statement, UnsupportedStatement


class MSSQLProcedureConverter:
    def convert(
        self,
        node: Procedure,
        datatype_mappings: dict[str, str] | None = None,
    ) -> Procedure:
        """Load type rules once, then map all type-bearing nodes in one pass."""
        source_dialect = node.header.source_dialect or "mssql"
        target_dialect = node.header.target_dialect or "postgres"
        syntax_constructs = {"TOP"} if self._contains_top(node.body) else set()
        syntax_constructs.update(self._collect_query_handler_rules(node.body))
        syntax_constructs.update(self._collect_set_option_rules(node.body))
        source_functions = {
            item.get("name", "")
            for item in node.metadata.get("source_function_calls", [])
            if item.get("name")
        }
        loaded_mappings = load_procedure_mappings(
            source_dialect,
            target_dialect,
            source_types=(
                self._collect_source_types(node)
                if datatype_mappings is None
                else set()
            ),
            syntax_constructs=syntax_constructs,
            outputs=self._collect_output_constructs(node.body),
            functions=source_functions,
            # Scan executable procedure statements for mapped constructs.
            # The outer CREATE/ALTER PROCEDURE header is handled separately;
            # matching it against generic database rules causes false review
            # warnings for the procedure declaration itself.
            source_sql="\n".join(
                statement.original_sql or "" for statement in node.body
            ),
        )
        if datatype_mappings is None:
            datatype_mappings = loaded_mappings.data_types
        syntax_mappings = loaded_mappings.syntax
        syntax_metadata = loaded_mappings.syntax_metadata
        output_mappings = loaded_mappings.outputs
        function_mappings = loaded_mappings.function_mappings
        function_handlers = loaded_mappings.function_handlers
        handler_required = loaded_mappings.handler_required
        function_handler_options = loaded_mappings.function_handler_options
        operator_mappings = loaded_mappings.operator_mappings

        converted = deepcopy(node)
        datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
        variable_names = build_variable_name_map(converted.parameters, converted.declarations)
        statement_converter = MSSQLStatementConverter(
            datatype_mappings,
            variable_names,
            syntax_mappings,
            function_mappings,
            function_handlers,
            function_handler_options,
            output_mappings,
            operator_mappings,
            compound_assignment_mappings=(
                loaded_mappings.compound_assignment_mappings
            ),
            syntax_metadata=syntax_metadata,
            variable_types=build_variable_type_map(
                converted.parameters, converted.declarations, variable_names
            ),
        )
        warnings: list[dict[str, str]] = []
        # for construct, mapping_metadata in loaded_mappings.construct_metadata.items():
        #     handler_options = mapping_metadata.get("handler_options", {})
        #     if not isinstance(handler_options, dict):
        #         handler_options = {}
        #     reason = (
        #         mapping_metadata.get("unsupported_reason")
        #         or handler_options.get("unsupported_reason")
        #     )
        #     if mapping_metadata.get("requires_review") or reason:
        #         warnings.append({
        #             "code": "DATABASE_MAPPING_REQUIRES_REVIEW",
        #             "construct": construct,
        #             "message": str(
        #                 reason
        #                 or mapping_metadata.get(
        #                     "review_message",
        #                     "The active database mapping marks this construct for manual review.",
        #                 )
        #             ),
        #             "location": "unknown",
        #         })
        warned_functions: set[str] = set()
        for function_call in node.metadata.get("source_function_calls", []):
            function_name = function_call.get("name", "")
            if not function_name or function_name in warned_functions:
                continue
            warned_functions.add(function_name)
            handler_name = function_handlers.get(function_name)
            if function_name in handler_required:
                warnings.append({
                    "code": "FUNCTION_HANDLER_NOT_FOUND",
                    "function_name": function_name,
                    "message": "This function mapping requires a semantic handler to preserve its source behavior.",
                    "location": function_call.get("location", "unknown"),
                })
            elif handler_name and handler_name.casefold() not in REGISTERED_HANDLERS:
                warnings.append({
                    "code": "FUNCTION_HANDLER_REQUIRES_REVIEW",
                    "function_name": function_name,
                    "handler_name": handler_name,
                    "message": "The database mapping names a handler that is not registered in the semantic function handler module.",
                    "location": function_call.get("location", "unknown"),
                })
            elif function_name not in function_mappings and function_name not in function_handlers:
                warnings.append({
                    "code": "FUNCTION_MAPPING_NOT_FOUND",
                    "function_name": function_name,
                    "function_kind": function_call.get("kind", "unknown"),
                    "location": function_call.get("location", "unknown"),
                })
        typed_nodes = [
            *converted.parameters,
            *(
                item
                for item in converted.declarations
                if hasattr(item, "data_type")
                and getattr(item, "metadata", {}).get("declaration_kind")
                != "TABLE_VARIABLE"
            ),
        ]
        if typed_nodes and not datatype_mappings:
            warnings.append({"code": "NO_DATA_TYPE_MAPPINGS_FOUND"})

        for parameter in converted.parameters:
            source_type = parameter.data_type
            mapped, found = datatype_converter.convert_with_status(source_type)
            parameter.data_type = mapped
            if not found:
                warnings.append({
                    "code": "TYPE_MAPPING_NOT_FOUND",
                    "source_type": source_type,
                    "location": self._location_text(parameter.location),
                })
            if parameter.default_value:
                parameter.default_value = statement_converter.expression_converter._map_text(
                    parameter.default_value
                )

        for declaration in converted.declarations:
            if not hasattr(declaration, "data_type"):
                continue
            if (
                getattr(declaration, "metadata", {}).get("declaration_kind")
                == "TABLE_VARIABLE"
            ):
                if declaration.metadata.get("unsupported_features"):
                    warnings.append({
                        "code": "TABLE_VARIABLE_REQUIRES_REVIEW",
                        "variable_name": declaration.name,
                        "features": declaration.metadata["unsupported_features"],
                        "location": self._location_text(declaration.location),
                    })
                columns = declaration.metadata.get("columns", [])
                if not columns:
                    warnings.append({
                        "code": "TABLE_VARIABLE_REQUIRES_REVIEW",
                        "variable_name": declaration.name,
                        "features": ["No supported table-variable columns were found"],
                        "location": self._location_text(declaration.location),
                    })
                for column in columns:
                    source_type = column["data_type"]
                    mapped, found = datatype_converter.convert_with_status(source_type)
                    if found:
                        column["target_data_type"] = mapped
                    else:
                        warnings.append({
                            "code": "TYPE_MAPPING_NOT_FOUND",
                            "source_type": source_type,
                            "variable_name": declaration.name,
                            "column_name": column["name"],
                            "location": self._location_text(declaration.location),
                        })
                continue
            source_type = declaration.data_type
            mapped, found = datatype_converter.convert_with_status(source_type)
            declaration.data_type = mapped
            if not found:
                warnings.append({
                    "code": "TYPE_MAPPING_NOT_FOUND",
                    "source_type": source_type,
                    "location": self._location_text(declaration.location),
                })
            if getattr(declaration, "initial_value", None):
                declaration.initial_value = statement_converter.expression_converter._map_text(
                    declaration.initial_value
                )
            if getattr(declaration, "query", None):
                declaration.query = statement_converter.expression_converter._map_text(
                    declaration.query
                )

        converted.body = [statement_converter.convert(item) for item in node.body]
        converted.exception_handlers = [
            statement_converter.convert(item) for item in node.exception_handlers
        ]
        warnings.extend(self._unsupported_warnings(converted.body))
        warnings.extend(self._raw_expression_warnings(converted.body))
        converted.header.target_dialect = "postgres"
        expression_converter = statement_converter.expression_converter
        available_functions = function_mappings
        available_operators = operator_mappings
        applied_types = [
            *datatype_converter.applied_mappings,
            *expression_converter.datatype_converter.applied_mappings,
        ]
        applied_types = list({(item["source"], item["target"]): item for item in applied_types}.values())
        applied_operators = list({
            (item["source"], item["target"]): item
            for item in (
                *expression_converter.applied_operator_mappings,
                *statement_converter.applied_operator_mappings,
            )
        }.values())
        applied_mappings = {
            "data_types": applied_types,
            "functions": expression_converter.applied_function_mappings,
            "operators": applied_operators,
            "syntax_rules": ([{"source": key, "target": value} for key, value in syntax_mappings.items()]
                             if syntax_constructs else []),
        }
        changes = [
            {"category": category, **mapping}
            for category, mappings in applied_mappings.items()
            for mapping in mappings
        ]
        unsupported_features = [
            warning
            for warning in warnings
            if warning.get("code") in {
                "STATEMENT_NOT_MAPPED",
                "EXPRESSION_REQUIRES_REVIEW",
                "TYPE_MAPPING_NOT_FOUND",
                "NO_DATA_TYPE_MAPPINGS_FOUND",
                "TABLE_VARIABLE_REQUIRES_REVIEW",
                "DATABASE_MAPPING_REQUIRES_REVIEW",
                "FUNCTION_HANDLER_REQUIRES_REVIEW",
                "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                "OUTPUT_MAPPING_NOT_FOUND",
                "OUTPUT_SEMANTIC_TRANSLATION_FAILED",
            }
        ]
        validation_errors = []
        required_sections_present = all(
            value is not None
            for value in (
                converted.header,
                converted.parameters,
                converted.declarations,
                converted.body,
                converted.exception_handlers,
                converted.metadata,
            )
        )
        if not required_sections_present:
            validation_errors.append("One or more required procedure IR sections are missing.")
        if converted.header.target_dialect != "postgres":
            validation_errors.append("Target IR dialect is not PostgreSQL.")
        validation_status = "failed" if validation_errors else "passed"
        conversion_status = (
            "failed"
            if validation_errors
            else "partial"
            if warnings
            else "mapped"
        )
        converted.metadata = {
            "source": {
                "dialect": node.header.source_dialect,
                "language": node.metadata.get("source_language", "TSQL"),
                "original_sql": node.original_sql,
            },
            "target": {
                "dialect": "postgres",
                "language": "PLPGSQL",
                "procedure_type": converted.header.procedure_type,
            },
            "conversion": {
                "status": conversion_status,
                "pipeline_stage": "ir_conversion",
                "generator_executed": False,
                "message": (
                    "Source IR was successfully mapped to PostgreSQL-target IR. SQL generation has not been performed."
                    if conversion_status == "mapped"
                    else "Source IR was mapped where rules were available. Review the warnings before SQL generation."
                ),
            },
            "conversion_mappings": {
                "available": {
                    "data_types": datatype_mappings,
                    "functions": available_functions,
                    "function_handlers": function_handlers,
                    "operators": available_operators,
                    "compound_assignments": (
                        loaded_mappings.compound_assignment_mappings
                    ),
                    "syntax_rules": syntax_mappings,
                    "syntax_metadata": syntax_metadata,
                },
                "applied": applied_mappings,
            },
            "changes": changes,
            "validation": {
                "status": validation_status,
                "scope": "IR structure and mapping trace; generated SQL was not validated",
                "checks": [
                    {"name": "required_ir_sections", "status": "passed" if required_sections_present else "failed"},
                    {"name": "postgres_target_set", "status": "passed" if converted.header.target_dialect == "postgres" else "failed"},
                ],
                "errors": validation_errors,
            },
            "warnings": warnings,
            "unsupported_features": unsupported_features,
        }
        return converted

    @classmethod
    def _collect_source_types(cls, value) -> set[str]:
        """Collect IR data types and types from embedded T-SQL statements."""
        found: set[str] = set()

        def visit(item):
            if (
                getattr(item, "metadata", {}).get("declaration_kind")
                == "TABLE_VARIABLE"
            ):
                found.update(
                    column["data_type"]
                    for column in item.metadata.get("columns", [])
                )
                return
            if isinstance(item, Statement):
                source_sql = item.original_sql or item.attributes.get("source_sql", "")
                if item.statement_type in {
                    StatementKind.SELECT,
                    StatementKind.INSERT,
                    StatementKind.UPDATE,
                    StatementKind.DELETE,
                    StatementKind.MERGE,
                    StatementKind.TEMPORARY_OBJECT,
                } and source_sql:
                    found.update(extract_tsql_data_types(source_sql))
            if isinstance(item, dict):
                for key, child in item.items():
                    if key == "data_type" and isinstance(child, str):
                        found.add(child)
                    visit(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    visit(child)
            elif is_dataclass(item):
                for field_ in fields(item):
                    child = getattr(item, field_.name)
                    if field_.name == "data_type" and isinstance(child, str):
                        found.add(child)
                    visit(child)

        visit(value)
        return found

    @classmethod
    def _contains_top(cls, value) -> bool:
        if isinstance(value, dict):
            return "top_limit" in value or any(cls._contains_top(child) for child in value.values())
        if isinstance(value, (list, tuple)):
            return any(cls._contains_top(child) for child in value)
        if is_dataclass(value):
            return any(
                field_.name == "top_limit" and getattr(value, field_.name) is not None
                or cls._contains_top(getattr(value, field_.name))
                for field_ in fields(value)
            )
        return False

    @classmethod
    def _collect_query_handler_rules(cls, statements: list[Statement]) -> set[str]:
        """Load syntax-handler mappings for relational AST constructs in a procedure."""
        requested: set[str] = set()
        construct_pattern = re.compile(r"\b(PIVOT|UNPIVOT|TABLESAMPLE)\b", re.IGNORECASE)

        def visit(items):
            for statement in items:
                source_sql = (
                    statement.attributes.get("source_sql")
                    or statement.original_sql
                    or ""
                )
                requested.update(
                    match.group(1).upper()
                    for match in construct_pattern.finditer(source_sql)
                )
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return requested

    @classmethod
    def _collect_set_option_rules(cls, statements: list[Statement]) -> set[str]:
        """Collect database syntax-rule keys used by SET option/directive statements."""
        requested: set[str] = set()
        option_pattern = re.compile(
            r"^\s*SET\s+(?P<option>[A-Za-z_][\w$]*)\s+(?P<state>ON|OFF)\s*;?\s*$",
            re.IGNORECASE,
        )
        directive_pattern = re.compile(
            r"^\s*SET\s+(?P<option>[A-Za-z_][\w$]*)\s+(?P<rest>[^=;]+?)\s*;?\s*$",
            re.IGNORECASE,
        )

        def visit(items):
            for statement in items:
                source_sql = statement.attributes.get("source_sql") or statement.original_sql or ""
                match = option_pattern.fullmatch(source_sql)
                if match:
                    option = match.group("option").upper()
                    state = match.group("state").upper()
                    requested.update({option, f"SET {option}", f"SET {option} {state}"})
                elif statement.statement_type == StatementKind.ASSIGNMENT:
                    directive_match = directive_pattern.fullmatch(source_sql)
                    if directive_match:
                        option = directive_match.group("option").upper()
                        requested.update({option, f"SET {option}"})
                        state_match = re.search(
                            r"\b(ON|OFF)\s*$",
                            directive_match.group("rest"),
                            re.IGNORECASE,
                        )
                        if state_match:
                            state = state_match.group(1).upper()
                            requested.add(f"{option} {state}")
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return requested

    @classmethod
    def _collect_output_constructs(cls, statements: list[Statement]) -> set[str]:
        requested: set[str] = set()

        def visit(items):
            for statement in items:
                if statement.statement_type == StatementKind.OUTPUT:
                    output_kind = statement.attributes.get("output_kind")
                    if output_kind:
                        requested.add(str(output_kind).strip().upper())
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return requested

    @classmethod
    def _unsupported_warnings(cls, statements: list[Statement]) -> list[dict[str, str]]:
        warnings = []
        for statement in statements:
            if (
                statement.statement_type == StatementKind.TEMPORARY_OBJECT
                and re.match(
                    r"\s*(?:CREATE|DROP)\s+TABLE\s+(?:IF\s+EXISTS\s+)?##",
                    str(statement.attributes.get("source_sql", "")),
                    re.IGNORECASE,
                )
            ):
                warnings.append({
                    "code": "GLOBAL_TEMP_TABLE_REQUIRES_REVIEW",
                    "message": (
                        "SQL Server global temporary tables are shared across sessions "
                        "and have session-dependent lifetime; PostgreSQL has no direct equivalent."
                    ),
                    "location": cls._location_text(statement.location),
                })
            if statement.metadata.get("semantic_function_translation_failed"):
                warnings.append({
                    "code": "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                    "statement_type": statement.statement_type.value,
                    "reason": statement.metadata.get("sqlglot_fallback_reason", ""),
                    "location": cls._location_text(statement.location),
                })
            if (
                isinstance(statement, UnsupportedStatement)
                and statement.metadata.get("postgres_sql") is None
            ):
                warnings.append({
                    "code": "STATEMENT_NOT_MAPPED",
                    "statement_type": statement.statement_type.value,
                    "parser_rule": statement.parser_rule or "unknown",
                    "location": cls._location_text(statement.location),
                })
            if statement.statement_type == StatementKind.OUTPUT:
                if statement.metadata.get("output_mapping_missing"):
                    warnings.append({
                        "code": "OUTPUT_MAPPING_NOT_FOUND",
                        "output_kind": statement.attributes.get("output_kind", "unknown"),
                        "location": cls._location_text(statement.location),
                    })
                elif statement.metadata.get("output_translation_error"):
                    warnings.append({
                        "code": "OUTPUT_SEMANTIC_TRANSLATION_FAILED",
                        "output_kind": statement.attributes.get("output_kind", "unknown"),
                        "reason": statement.metadata["output_translation_error"],
                        "location": cls._location_text(statement.location),
                    })
            warnings.extend(cls._unsupported_warnings(statement.body))
            warnings.extend(cls._unsupported_warnings(statement.else_body))
            warnings.extend(
                cls._unsupported_warnings(statement.attributes.get("catch_body", []))
            )
        return warnings

    @classmethod
    def _raw_expression_warnings(cls, statements: list[Statement]) -> list[dict[str, str]]:
        warnings = []
        for statement in statements:
            if statement.metadata.get("postgres_sql") is None:
                warnings.extend(cls._find_raw_expressions(statement.attributes))
            warnings.extend(cls._raw_expression_warnings(statement.body))
            warnings.extend(cls._raw_expression_warnings(statement.else_body))
            warnings.extend(
                cls._raw_expression_warnings(statement.attributes.get("catch_body", []))
            )
        return warnings

    @classmethod
    def _find_raw_expressions(cls, value) -> list[dict[str, str]]:
        from src.ir.expressions import RawExpression

        if isinstance(value, RawExpression) and value.metadata.get("expression_unclassified"):
            return [{
                "code": "EXPRESSION_REQUIRES_REVIEW",
                "source_text": value.source_text,
                "location": cls._location_text(value.location),
            }]
        if isinstance(value, dict):
            if value.get("kind") == "EXPRESSION":
                return [{
                    "code": "EXPRESSION_REQUIRES_REVIEW",
                    "source_text": str(value.get("source_text", "")),
                    "location": "unknown",
                }]
            return [warning for item in value.values() for warning in cls._find_raw_expressions(item)]
        if isinstance(value, (list, tuple)):
            return [warning for item in value for warning in cls._find_raw_expressions(item)]
        if is_dataclass(value):
            return [
                warning
                for item in fields(value)
                for warning in cls._find_raw_expressions(getattr(value, item.name))
            ]
        return []

    @staticmethod
    def _location_text(location) -> str:
        if location is None:
            return "unknown"
        return f"{location.line}:{location.column}"
