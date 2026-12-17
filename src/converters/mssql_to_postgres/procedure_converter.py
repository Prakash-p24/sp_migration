"""Convert common MSSQL procedure IR into PostgreSQL-target IR."""

from copy import deepcopy
from dataclasses import fields, is_dataclass
import re

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.dynamic_sql import (
    parse_sp_executesql_parameters,
    split_sql_commas,
)
from src.converters.mssql_to_postgres.function_handlers import REGISTERED_HANDLERS
from src.converters.mssql_to_postgres.statement_handlers import (
    apply_mapping_actions,
    apply_identity_mapping,
    get_identity_mapping_rules,
    get_sequence_value_config,
    match_identity_mapping_rule,
    prepare_mapping_actions,
)
from src.converters.mssql_to_postgres.statement_converter import (
    MSSQLStatementConverter,
    build_variable_name_map,
    build_variable_type_map,
)
from src.converters.mssql_to_postgres.sqlglot_transpiler import extract_tsql_data_types
from src.database.metadata_reader import load_procedure_mappings
from src.ir.expressions import RawExpression
from src.ir.procedure import Procedure, VariableDeclaration
from src.ir.enums import StatementKind
from src.ir.statements import Statement, UnsupportedStatement


_POSTGRES_SHARED_FUNCTIONS = frozenset({"LTRIM", "RTRIM", "COALESCE", "NULLIF"})


def _normalize_default_key(value: str) -> str:
    return " ".join(value.strip().upper().split())


def _map_typed_default(
    value: str,
    target_type: str,
    expression_converter,
    mappings: dict[str, dict[str, str]],
) -> str:
    """Apply configured defaults for the mapped type, then convert expressions."""
    literal = value.strip()
    while literal.startswith("(") and literal.endswith(")"):
        depth = 0
        wraps_expression = True
        for index, char in enumerate(literal):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(literal) - 1:
                    wraps_expression = False
                    break
        if not wraps_expression or depth != 0:
            break
        literal = literal[1:-1].strip()

    mapped = mappings.get(_normalize_default_key(target_type), {}).get(
        _normalize_default_key(literal)
    )
    return mapped if mapped is not None else expression_converter._map_text(value)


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
        syntax_constructs.update(self._collect_error_handling_constructs(node.body))
        object_id_cleanup_locations = self._collect_temp_object_id_cleanup_locations(
            node.body
        )
        source_sql_for_cleanup = "\n".join(
            statement.original_sql or "" for statement in node.body
        )
        object_id_occurrences = len(
            re.findall(r"\bOBJECT_ID\s*\(", source_sql_for_cleanup, re.IGNORECASE)
        )
        object_id_cleanup_only = bool(object_id_cleanup_locations) and (
            object_id_occurrences == len(object_id_cleanup_locations)
        )
        if any(
            getattr(item, "metadata", {}).get("declaration_kind") == "TABLE_VARIABLE"
            for item in node.declarations
        ):
            syntax_constructs.add("@TABLE_VARIABLE")
        source_functions = {
            item.get("name", "")
            for item in node.metadata.get("source_function_calls", [])
            if item.get("name")
        }
        if object_id_cleanup_only:
            source_functions.discard("OBJECT_ID")
        loaded_mappings = load_procedure_mappings(
            source_dialect,
            target_dialect,
            source_types=self._collect_source_types(node),
            syntax_constructs=syntax_constructs,
            outputs=self._collect_output_constructs(node.body),
            functions=source_functions,
            source_constructs=(
                self._collect_json_mapping_constructs(node.body)
                | self._collect_system_variable_constructs(node.body)
                | self._collect_insert_table_names(node.body)
            ),
            # Scan executable procedure statements for mapped constructs.
            # The outer CREATE/ALTER PROCEDURE header is handled separately;
            # matching it against generic database rules causes false review
            # warnings for the procedure declaration itself.
            source_sql="\n".join(
                statement.original_sql or "" for statement in node.body
            ),
        )
        self._inline_error_number_variables(node)
        if datatype_mappings is None:
            datatype_mappings = loaded_mappings.data_types
        syntax_mappings = loaded_mappings.syntax
        syntax_metadata = loaded_mappings.syntax_metadata
        output_mappings = loaded_mappings.outputs
        function_mappings = loaded_mappings.function_mappings
        function_handlers = loaded_mappings.function_handlers
        handler_required = loaded_mappings.handler_required
        function_handler_options = loaded_mappings.function_handler_options
        context_functions = {"ERROR_LINE", "ERROR_PROCEDURE"} & {
            name.strip().upper().removesuffix("()") for name in source_functions
        }
        context_declaration = None
        if context_functions:
            existing = {
                str(item.name).removeprefix("@").casefold()
                for item in [*node.parameters, *node.declarations]
            }
            context_name = "v_error_context"
            suffix = 2
            while context_name.casefold() in existing:
                context_name = f"v_error_context_{suffix}"
                suffix += 1
            context_declaration = VariableDeclaration(
                name=context_name,
                data_type="TEXT",
                metadata={"generated_by": "mssql_error_diagnostics"},
            )
            for function_name in context_functions:
                function_handler_options.setdefault(function_name, {})[
                    "context_variable"
                ] = context_name
        operator_mappings = loaded_mappings.operator_mappings

        converted = deepcopy(node)
        if context_declaration is not None:
            converted.declarations.append(context_declaration)
        if object_id_cleanup_only:
            self._remove_temp_object_id_cleanup_guards(converted.body)
        rowcount_warnings = self._apply_rowcount_limits(converted.body)
        action_plan = prepare_mapping_actions(
            loaded_mappings.source_mappings,
            converted.parameters,
            converted.declarations,
        )
        converted.declarations.extend(action_plan.declarations)
        json_document_variables = self._prepare_json_document_cache(converted)
        datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
        variable_names = build_variable_name_map(converted.parameters, converted.declarations)
        source_variable_types = build_variable_type_map(
            converted.parameters, converted.declarations, variable_names
        )
        dynamic_sql_contexts = self._collect_dynamic_sql_contexts(converted.body)
        identity_mapping_rules = get_identity_mapping_rules(
            loaded_mappings.source_mappings
        )
        sequence_value_config = get_sequence_value_config(
            loaded_mappings.source_mappings
        )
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
            variable_types=source_variable_types,
            json_document_variables={
                variable_names[source_name.casefold()].casefold(): cache_name
                for source_name, cache_name in json_document_variables.items()
                if source_name.casefold() in variable_names
            },
            dynamic_sql_contexts=dynamic_sql_contexts,
            identity_mapping_rules=identity_mapping_rules,
            sequence_value_config=sequence_value_config,
        )
        warnings: list[dict[str, str]] = [
            *action_plan.warnings,
            *rowcount_warnings,
        ]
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
        identity_assignments = self._collect_identity_assignments(
            node.body, identity_mapping_rules
        )
        identity_functions = {
            source[:-2]
            for source in identity_mapping_rules
            if source.endswith("()")
        }
        for function_call in node.metadata.get("source_function_calls", []):
            function_name = function_call.get("name", "")
            if not function_name or function_name in warned_functions:
                continue
            if object_id_cleanup_only and function_name.strip().upper() == "OBJECT_ID":
                continue
            warned_functions.add(function_name)
            if (
                function_name.strip().upper() in identity_functions
                and f"{function_name.strip().upper()}()" in identity_assignments
            ):
                # This call is handled by the procedure-level INSERT ...
                # RETURNING rewrite, not by the scalar function converter.
                continue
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
            elif (
                function_name not in function_mappings
                and function_name not in function_handlers
                and function_name.strip().upper() not in _POSTGRES_SHARED_FUNCTIONS
            ):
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
                and getattr(item, "metadata", {}).get("generated_by")
                != "database_mapping_action"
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
                parameter.default_value = _map_typed_default(
                    parameter.default_value,
                    parameter.data_type,
                    statement_converter.expression_converter,
                    loaded_mappings.typed_default_mappings,
                )

        for declaration in converted.declarations:
            if not hasattr(declaration, "data_type"):
                continue
            if declaration.metadata.get("generated_by") == "postgres_generator":
                continue
            if declaration.metadata.get("generated_by") == "database_mapping_action":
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
                declaration.initial_value = _map_typed_default(
                    declaration.initial_value,
                    declaration.data_type,
                    statement_converter.expression_converter,
                    loaded_mappings.typed_default_mappings,
                )
            if getattr(declaration, "query", None):
                declaration.query = statement_converter.expression_converter._map_text(
                    declaration.query
                )

        source_body = apply_mapping_actions(converted.body, action_plan, variable_names)
        source_exception_handlers = apply_mapping_actions(
            node.exception_handlers, action_plan, variable_names
        )
        if (
            action_plan.guarded_statement_actions
            and not action_plan.guarded_statement_rewrite_applied
        ):
            warnings.append({
                "code": "DATABASE_MAPPING_REQUIRES_REVIEW",
                "construct": "@@TRANCOUNT",
                "category": "SYSTEM_VARIABLE",
                "message": (
                    "No supported @@TRANCOUNT rollback guard was found in a TRY/CATCH handler; "
                    "manual transaction review is required."
                ),
            })
        converted.body = [statement_converter.convert(item) for item in source_body]
        self._apply_stateful_insert_rewrites(converted.body)
        converted.body, identity_warnings = apply_identity_mapping(
            converted.body,
            loaded_mappings.source_mappings,
            variable_names,
            identity_mapping_rules,
        )
        warnings.extend(identity_warnings)
        converted.exception_handlers = [
            statement_converter.convert(item) for item in source_exception_handlers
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
                    "function_handler_options": function_handler_options,
                    "source_variable_types": source_variable_types,
                    "operators": available_operators,
                    "compound_assignments": (
                        loaded_mappings.compound_assignment_mappings
                    ),
                    "syntax_rules": syntax_mappings,
                    "syntax_metadata": syntax_metadata,
                    "temp_tables": loaded_mappings.temp_table_rules,
                    "source_mappings": loaded_mappings.source_mappings,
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

    @staticmethod
    def _inline_error_number_variables(procedure: Procedure) -> None:
        """Inline catch-local variables initialized from ERROR_NUMBER().

        Keeping ERROR_NUMBER in a procedure-level DECLARE initializer is
        incorrect: SQLSTATE is only meaningful while PostgreSQL is executing
        an EXCEPTION handler. Rewriting the uses in the catch body lets the
        expression converter apply configured SQLSTATE mappings at the point
        where the caught error is available.
        """
        error_number_variables: set[str] = set()

        def collect_catch_declarations(statements):
            for statement in statements:
                if statement.attributes.get("handler_type") == "TRY_CATCH":
                    collect_declarations(statement.attributes.get("catch_body", []))
                collect_catch_declarations(statement.body)
                collect_catch_declarations(statement.else_body)

        def collect_declarations(statements):
            for statement in statements:
                if statement.statement_type == StatementKind.DECLARE:
                    for declaration in statement.attributes.get("declarations", []):
                        if not isinstance(declaration, VariableDeclaration):
                            continue
                        initial_value = str(
                            declaration.initial_value or ""
                        ).strip().rstrip(";")
                        if re.fullmatch(
                            r"ERROR_NUMBER\s*\(\s*\)",
                            initial_value,
                            re.IGNORECASE,
                        ):
                            error_number_variables.add(
                                str(declaration.name).removeprefix("@").casefold()
                            )
                collect_declarations(statement.body)
                collect_declarations(statement.else_body)
                collect_declarations(statement.attributes.get("catch_body", []))

        collect_catch_declarations(procedure.body)
        if not error_number_variables:
            return

        def rewrite_values(value):
            if isinstance(value, Statement):
                rewritten = deepcopy(value)
                rewritten.attributes = rewrite_values(value.attributes)
                rewritten.body = rewrite_values(value.body)
                rewritten.else_body = rewrite_values(value.else_body)
                if value.original_sql:
                    rewritten.original_sql = rewrite_values(value.original_sql)
                rewritten.metadata = rewrite_values(value.metadata)
                return rewritten
            if isinstance(value, RawExpression):
                rewritten = deepcopy(value)
                rewritten.source_text = rewrite_values(value.source_text)
                if value.original_sql:
                    rewritten.original_sql = rewrite_values(value.original_sql)
                return rewritten
            if isinstance(value, str):
                protected = re.split(
                    r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\r\n]*|/\*[\s\S]*?\*/)",
                    value,
                )
                for index in range(0, len(protected), 2):
                    for name in error_number_variables:
                        protected[index] = re.sub(
                            rf"(?<![A-Za-z0-9_$])@?{re.escape(name)}(?![A-Za-z0-9_$])",
                            "ERROR_NUMBER()",
                            protected[index],
                            flags=re.IGNORECASE,
                        )
                return "".join(protected)
            if isinstance(value, list):
                return [rewrite_values(item) for item in value]
            if isinstance(value, dict):
                return {key: rewrite_values(item) for key, item in value.items()}
            return value

        def visit(statements):
            for statement in statements:
                if statement.attributes.get("handler_type") == "TRY_CATCH":
                    statement.attributes["catch_body"] = rewrite_values(
                        statement.attributes.get("catch_body", [])
                    )
                visit(statement.body)
                visit(statement.else_body)
                if statement.attributes.get("handler_type") != "TRY_CATCH":
                    visit(statement.attributes.get("catch_body", []))

        visit(procedure.body)
        procedure.declarations = [
            declaration
            for declaration in procedure.declarations
            if not (
                isinstance(declaration, VariableDeclaration)
                and str(declaration.name).removeprefix("@").casefold()
                in error_number_variables
            )
        ]

    @classmethod
    def _prepare_json_document_cache(cls, procedure: Procedure) -> dict[str, str]:
        """Cache JSON_VALUE's repeated JSON text input as one JSONB local."""
        pattern = re.compile(
            r"\bJSON_VALUE\s*\(\s*@?([A-Za-z_][A-Za-z0-9_$]*)",
            re.IGNORECASE,
        )
        # Reusing a JSONB cache is safe for input parameters only when their
        # value is stable after defaulting. Local JSON variables are commonly
        # assigned inside loops or SELECT ... INTO statements, so a one-time
        # cache can become stale and change JSON_VALUE/JSON_QUERY results.
        parameter_names = {
            (item.name[1:] if item.name.startswith("@") else item.name).casefold()
            for item in procedure.parameters
        }
        assigned_parameter_names: set[str] = set()
        assignment_pattern = re.compile(
            r"\b(?:SET\s+|SELECT\s+)@?([A-Za-z_][A-Za-z0-9_$]*)\s*=",
            re.IGNORECASE,
        )
        target_names = {}
        for item in [*procedure.parameters, *procedure.declarations]:
            source_name = item.name[1:] if item.name.startswith("@") else item.name
            if getattr(item, "metadata", {}).get("declaration_kind") == "TABLE_VARIABLE":
                target_names[source_name.casefold()] = source_name.lower()
            else:
                target_names[source_name.casefold()] = f"p_{source_name.lower()}"
        source_names: list[str] = []

        def visit(item):
            if isinstance(item, Statement):
                for text in (item.original_sql, item.attributes.get("source_sql")):
                    if isinstance(text, str):
                        assigned_parameter_names.update(
                            match.group(1).casefold()
                            for match in assignment_pattern.finditer(text)
                            if match.group(1).casefold() in parameter_names
                        )
                        for match in pattern.finditer(text):
                            name = match.group(1)
                            if (
                                name.casefold() in parameter_names
                                and name.casefold() not in assigned_parameter_names
                                and all(
                                    name.casefold() != value.casefold()
                                    for value in source_names
                                )
                            ):
                                source_names.append(name)
            if isinstance(item, dict):
                for child in item.values():
                    visit(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    visit(child)
            elif is_dataclass(item):
                for field_ in fields(item):
                    if field_.name not in {"original_sql", "metadata"}:
                        visit(getattr(item, field_.name))

        visit(procedure.body)
        source_names = [
            name
            for name in source_names
            if name.casefold() not in assigned_parameter_names
        ]
        result: dict[str, str] = {}
        for index, source_name in enumerate(source_names, start=1):
            cache_name = "v_json" if index == 1 else f"v_json_{index}"
            source_target = target_names[source_name.casefold()]
            procedure.declarations.append(
                VariableDeclaration(
                    name=cache_name,
                    data_type="JSONB",
                    metadata={"generated_by": "postgres_generator"},
                )
            )
            initializer = Statement(
                statement_type=StatementKind.ASSIGNMENT,
                metadata={
                    "postgres_sql": (
                        f"{cache_name} := CASE WHEN PG_INPUT_IS_VALID(CAST({source_target} AS TEXT), 'JSONB') "
                        f"THEN CAST({source_target} AS JSONB) ELSE NULL END"
                    ),
                    "generated_by": "postgres_generator",
                },
            )
            if not cls._insert_json_cache_initializer(
                procedure.body, source_name, initializer
            ):
                target_body = (
                    procedure.body[0].body
                    if len(procedure.body) == 1
                    and procedure.body[0].statement_type == StatementKind.BLOCK
                    else procedure.body
                )
                target_body.insert(0, initializer)
            result[source_name] = cache_name
        return result

    @classmethod
    def _insert_json_cache_initializer(
        cls, statements: list[Statement], source_name: str, initializer: Statement
    ) -> bool:
        """Place cache initialization after the JSON variable's defaulting IF."""
        for index, statement in enumerate(statements):
            if statement.statement_type == StatementKind.BLOCK:
                if cls._insert_json_cache_initializer(
                    statement.body, source_name, initializer
                ):
                    return True
                continue
            if (
                statement.statement_type == StatementKind.IF
                and cls._assigns_variable(statement, source_name)
            ):
                statements.insert(index + 1, initializer)
                return True
            if statement.body and cls._insert_json_cache_initializer(
                statement.body, source_name, initializer
            ):
                return True
        return False

    @classmethod
    def _assigns_variable(cls, item, source_name: str) -> bool:
        """Find a top-level statement that may assign a JSON input default."""
        if isinstance(item, Statement):
            assignment = re.compile(
                rf"\bSET\s+@?{re.escape(source_name)}\s*=",
                re.IGNORECASE,
            )
            if any(
                isinstance(text, str) and assignment.search(text)
                for text in (
                    item.original_sql,
                    item.attributes.get("source_sql"),
                )
            ):
                return True
        if isinstance(item, dict):
            return any(cls._assigns_variable(child, source_name) for child in item.values())
        if isinstance(item, (list, tuple)):
            return any(cls._assigns_variable(child, source_name) for child in item)
        if is_dataclass(item):
            return any(
                cls._assigns_variable(getattr(item, field_.name), source_name)
                for field_ in fields(item)
                if field_.name not in {"original_sql", "metadata"}
            )
        return False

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
        construct_pattern = re.compile(
            r"\b(PIVOT|UNPIVOT|TABLESAMPLE|SYSTEM_TIME)\b", re.IGNORECASE
        )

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
    def _collect_dynamic_sql_contexts(
        cls, statements: list[Statement]
    ) -> dict[str, dict]:
        """Collect dynamic SQL variable signatures and INSERT result columns."""
        contexts: dict[str, dict] = {}

        def visit(items):
            for statement in items:
                executions = []
                if statement.statement_type == StatementKind.INSERT:
                    call = statement.attributes.get("dynamic_sql_exec")
                    if isinstance(call, dict):
                        executions.append((call, statement.attributes.get("columns")))
                if statement.statement_type == StatementKind.DYNAMIC_SQL:
                    call = statement.attributes.get("call")
                    if isinstance(call, dict):
                        executions.append((call, None))
                    variable = statement.attributes.get("dynamic_sql_variable")
                    if variable:
                        contexts.setdefault(str(variable).casefold(), {
                            "variable": str(variable),
                            "parameter_names": [],
                            "parameters": [],
                            "result_columns": [],
                        })

                for call, target_columns in executions:
                    if str(call.get("procedure", "")).split(".")[-1].strip("[]").casefold() != "sp_executesql":
                        continue
                    arguments = call.get("arguments", [])
                    if not isinstance(arguments, list) or not arguments:
                        continue
                    query_match = re.fullmatch(
                        r"\s*@?([A-Za-z_][\w$]*)\s*", str(arguments[0].get("value", ""))
                    )
                    if not query_match:
                        continue
                    variable_name = query_match.group(1)
                    key = variable_name.casefold()
                    context = contexts.setdefault(key, {
                        "variable": variable_name,
                        "parameter_names": [],
                        "parameters": [],
                        "result_columns": [],
                    })
                    definition = (
                        str(arguments[1].get("value", ""))
                        if len(arguments) > 1 and not arguments[1].get("name")
                        else None
                    )
                    parameters = parse_sp_executesql_parameters(definition)
                    for parameter in parameters:
                        name = str(parameter["name"])
                        if name.casefold() not in {
                            item.casefold() for item in context["parameter_names"]
                        }:
                            context["parameter_names"].append(name)
                            context["parameters"].append(parameter)
                    context["call"] = call
                    if target_columns:
                        column_list = str(target_columns).strip()
                        if column_list.startswith("(") and column_list.endswith(")"):
                            column_list = column_list[1:-1]
                        columns = [
                            item.strip().strip("[]\"")
                            for item in split_sql_commas(column_list)
                            if item.strip()
                        ]
                        if not context["result_columns"]:
                            context["result_columns"] = columns

                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return contexts

    @classmethod
    def _collect_json_mapping_constructs(
        cls, value
    ) -> set[str]:
        """Collect JSON mapping keys from parsed IR instead of rescanning SQL."""
        requested: set[str] = set()

        def visit(item):
            if isinstance(item, dict):
                if str(item.get("kind", "")).upper() == "OPENJSON":
                    requested.add("OPENJSON")
                json_output = item.get("json_output")
                if isinstance(json_output, dict):
                    mapping_key = json_output.get("mapping_key")
                    if mapping_key:
                        requested.add(str(mapping_key).strip().upper())
                    requested.update(
                        str(option).strip().upper()
                        for option in json_output.get("option_mappings", [])
                        if option
                    )
                for child in item.values():
                    visit(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    visit(child)
            elif is_dataclass(item):
                for field_ in fields(item):
                    visit(getattr(item, field_.name))

        visit(value)
        return requested

    @classmethod
    def _collect_system_variable_constructs(cls, value) -> set[str]:
        """Collect @@ system-variable mappings directly from parsed procedure IR."""
        requested: set[str] = set()
        pattern = re.compile(r"(?<!@)@@[A-Za-z_][\w$]*")

        def visit(item):
            if isinstance(item, Statement):
                for source in (
                    item.original_sql or "",
                    item.attributes.get("condition", ""),
                    item.attributes.get("source_sql", ""),
                ):
                    requested.update(match.group(0).upper() for match in pattern.finditer(source))
                visit(item.attributes)
                visit(item.body)
                visit(item.else_body)
            elif isinstance(item, dict):
                for child in item.values():
                    visit(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    visit(child)
            elif is_dataclass(item):
                for field_ in fields(item):
                    visit(getattr(item, field_.name))

        visit(value)
        return requested

    @classmethod
    def _collect_insert_table_names(cls, statements) -> set[str]:
        """Request table metadata mappings for every INSERT target in the IR."""
        tables = set()

        def visit(items):
            for statement in items:
                if statement.statement_type == StatementKind.INSERT:
                    table = statement.attributes.get("table")
                    if isinstance(table, str) and table.strip():
                        normalized = re.sub(r'[\[\]"]', "", table)
                        normalized = re.sub(r"\s+", "", normalized).strip(";")
                        tables.add(normalized)
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return tables

    @classmethod
    def _collect_identity_assignments(cls, statements, identity_rules) -> set[str]:
        found = set()
        assignment = re.compile(
            r"(?is)^\s*SET\s+@?[A-Za-z_][\w$]*\s*=\s*(?P<value>.+?)\s*;?\s*$"
        )
        for statement in statements:
            source_sql = str(
                statement.attributes.get("source_sql")
                or statement.original_sql
                or ""
            )
            match = assignment.match(source_sql)
            identity_match = (
                statement.statement_type == StatementKind.ASSIGNMENT
                and match
                and match_identity_mapping_rule(match.group("value"), identity_rules)
            )
            if identity_match:
                found.add(identity_match[0])
            found.update(
                cls._collect_identity_assignments(statement.body, identity_rules)
            )
            found.update(
                cls._collect_identity_assignments(statement.else_body, identity_rules)
            )
            found.update(
                cls._collect_identity_assignments(
                    statement.attributes.get("catch_body", []) or [],
                    identity_rules,
                )
            )
        return found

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
    def _apply_rowcount_limits(
        cls, statements: list[Statement]
    ) -> list[dict[str, str]]:
        """Carry literal SET ROWCOUNT state to following row-producing DML."""
        warnings: list[dict[str, str]] = []
        set_rowcount = re.compile(
            r"^\s*SET\s+ROWCOUNT\s+(?P<value>\d+)\s*;?\s*$",
            re.IGNORECASE,
        )

        def visit(items: list[Statement], current: int | None = None) -> int | None:
            for statement in items:
                source_sql = str(
                    statement.attributes.get("source_sql")
                    or statement.original_sql
                    or ""
                )
                if statement.statement_type == StatementKind.ASSIGNMENT and re.match(
                    r"(?is)^\s*SET\s+ROWCOUNT\b", source_sql
                ):
                    match = set_rowcount.fullmatch(source_sql)
                    if match is None:
                        warnings.append({
                            "code": "ROWCOUNT_REQUIRES_REVIEW",
                            "message": (
                                "Only a literal non-negative SET ROWCOUNT value "
                                "can be safely applied to PostgreSQL statements."
                            ),
                            "location": cls._location_text(statement.location),
                        })
                    else:
                        value = int(match.group("value"))
                        statement.metadata["rowcount_control"] = value
                        statement.metadata["skip_generation"] = True
                        current = value or None
                    continue

                if current is not None and statement.statement_type in {
                    StatementKind.SELECT,
                    StatementKind.INSERT,
                    StatementKind.UPDATE,
                    StatementKind.DELETE,
                }:
                    statement.metadata["rowcount_limit"] = current

                if statement.statement_type == StatementKind.BLOCK:
                    current = visit(statement.body, current)
                elif statement.statement_type in {
                    StatementKind.IF,
                    StatementKind.LOOP,
                }:
                    # A SET ROWCOUNT inside conditional control flow may or may
                    # not affect statements after the control, so only apply
                    # the incoming state inside those branches.
                    visit(statement.body, current)
                    visit(statement.else_body, current)
                    visit(statement.attributes.get("catch_body", []), current)
            return current

        visit(statements)
        return warnings

    @classmethod
    def _apply_stateful_insert_rewrites(cls, statements: list[Statement]) -> None:
        """Apply configured table-scoped state rules to later DML statements."""
        def scope_key(value) -> str:
            if isinstance(value, dict):
                name = value.get("name", "")
                schema = value.get("schema")
                value = f"{schema}.{name}" if schema else name
            if not isinstance(value, str):
                return ""
            return re.sub(r'[\[\]"`\s]', "", value).casefold()

        def visit(items: list[Statement], active: dict) -> dict:
            for statement in items:
                rule = statement.metadata.get("stateful_rewrite")
                if isinstance(rule, dict):
                    name = str(rule.get("name", "")).strip()
                    scope = scope_key(rule.get("scope_value"))
                    scope_kind = str(rule.get("scope", "")).casefold()
                    state = str(rule.get("state", "")).upper()
                    key = (name, scope)
                    if name and scope_kind == "table" and scope:
                        if state == "ON":
                            active[key] = rule
                        elif state == "OFF":
                            active.pop(key, None)
                    continue

                if statement.statement_type == StatementKind.INSERT:
                    target = scope_key(statement.attributes.get("table"))
                    for (_, scope), rule in active.items():
                        if (
                            target
                            and target == scope
                            and str(rule.get("target_statement", "")).upper()
                            == statement.statement_type.value
                        ):
                            clause = rule.get("target_clause")
                            if isinstance(clause, str) and clause.strip():
                                statement.attributes["insert_clause"] = clause.strip()

                if statement.statement_type == StatementKind.BLOCK:
                    active = visit(statement.body, active)
                elif statement.statement_type == StatementKind.IF:
                    then_state = visit(statement.body, active.copy())
                    else_state = visit(statement.else_body, active.copy())
                    active = {
                        key: value
                        for key, value in then_state.items()
                        if else_state.get(key) == value
                    }
                elif statement.statement_type == StatementKind.LOOP:
                    visit(statement.body, active.copy())
                    visit(statement.else_body, active.copy())
                else:
                    catch_body = statement.attributes.get("catch_body", [])
                    if catch_body:
                        visit(catch_body, active.copy())
            return active

        visit(statements, {})

    @classmethod
    def _collect_temp_object_id_cleanup_locations(
        cls, statements: list[Statement]
    ) -> list[str]:
        """Find OBJECT_ID guards whose only purpose is dropping the matching #temp."""
        locations: list[str] = []

        def is_matching_cleanup(statement: Statement) -> bool:
            if statement.statement_type != StatementKind.IF:
                return False
            condition = str(statement.attributes.get("condition", ""))
            match = re.search(
                r"\bOBJECT_ID\s*\(\s*['\"]tempdb\s*\.\s*\.\s*#([\w$]+)['\"]\s*\)\s*IS\s+NOT\s+NULL\b",
                condition,
                re.IGNORECASE,
            )
            if not match or statement.else_body:
                return False
            expected_name = match.group(1).casefold()
            body = statement.body
            while len(body) == 1 and body[0].statement_type == StatementKind.BLOCK:
                body = body[0].body
            if len(body) != 1 or body[0].statement_type != StatementKind.TEMPORARY_OBJECT:
                return False
            source_sql = str(body[0].attributes.get("source_sql", ""))
            drop = re.fullmatch(
                r"\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#([\w$]+)\s*;?\s*",
                source_sql,
                re.IGNORECASE,
            )
            return bool(drop and drop.group(1).casefold() == expected_name)

        def visit(items):
            for statement in items:
                if is_matching_cleanup(statement):
                    locations.append(cls._location_text(statement.location))
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return locations

    @classmethod
    def _remove_temp_object_id_cleanup_guards(
        cls, statements: list[Statement]
    ) -> None:
        """Remove matching temp cleanup guards handled by PostgreSQL ON COMMIT DROP."""
        def is_matching_cleanup(statement: Statement) -> bool:
            return cls._collect_temp_object_id_cleanup_locations([statement]) == [
                cls._location_text(statement.location)
            ] and statement.statement_type == StatementKind.IF

        def visit(items):
            kept = []
            for statement in items:
                if is_matching_cleanup(statement):
                    continue
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))
                kept.append(statement)
            items[:] = kept

        visit(statements)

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
    def _collect_error_handling_constructs(
        cls, statements: list[Statement]
    ) -> set[str]:
        """Collect database mapping keys for TRY/CATCH and THROW statements."""
        requested: set[str] = set()

        def visit(items):
            for statement in items:
                if statement.attributes.get("handler_type") == "TRY_CATCH":
                    requested.add("TRY...CATCH")
                if getattr(statement, "parser_rule", None) == "Throw_statementContext":
                    requested.add("THROW")
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return requested

    @classmethod
    def _unsupported_warnings(cls, statements: list[Statement]) -> list[dict[str, str]]:
        warnings = []
        for statement in statements:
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
