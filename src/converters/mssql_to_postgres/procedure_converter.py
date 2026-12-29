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
    apply_declaration_replacements,
    apply_mapping_actions,
    apply_identity_mapping,
    get_identity_mapping_rules,
    get_sequence_value_config,
    handle_unsupported_transaction_metadata,
    match_identity_mapping_rule,
    prepare_mapping_actions,
    remove_xact_state_catch_guards,
    statement_produces_result_cursor,
)
from src.converters.mssql_to_postgres.statement_converter import (
    MSSQLStatementConverter,
    build_variable_name_map,
    build_variable_type_map,
)
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    extract_openxml_with_types,
    extract_tsql_data_types,
)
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
        syntax_constructs.update(self._collect_transaction_constructs(node.body))
        if any(
            getattr(parameter, "metadata", {}).get("parameter_kind")
            == "TABLE_VALUED_PARAMETER"
            for parameter in node.parameters
        ):
            syntax_constructs.add("TABLE-VALUED PARAMETER (TVP)")
        object_id_cleanup_locations = self._collect_temp_object_id_cleanup_locations(
            node.body
        )
        executable_source_sql = self._collect_executable_source_sql(node.body)
        object_id_occurrences = len(
            re.findall(r"\bOBJECT_ID\s*\(", executable_source_sql, re.IGNORECASE)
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
                | self._collect_tvp_type_constructs(
                    node.parameters, default_schema=node.header.schema
                )
            ),
            # Scan executable procedure statements for mapped constructs.
            # The outer CREATE/ALTER PROCEDURE header is handled separately;
            # matching it against generic database rules causes false review
            # warnings for the procedure declaration itself.
            source_sql=executable_source_sql,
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
            statements=converted.body,
            exception_handlers=node.exception_handlers,
        )
        converted.declarations = [
            *action_plan.declarations,
            *converted.declarations,
        ]
        json_document_variables = self._prepare_json_document_cache(converted)
        datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
        variable_names = build_variable_name_map(converted.parameters, converted.declarations)
        if context_declaration is not None:
            mapped_context_name = variable_names[context_name.casefold()]
            for function_name in context_functions:
                function_handler_options.setdefault(function_name, {})[
                    "context_variable"
                ] = mapped_context_name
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
            *(
                parameter
                for parameter in converted.parameters
                if getattr(parameter, "metadata", {}).get("parameter_kind")
                != "TABLE_VALUED_PARAMETER"
            ),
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

        tvp_rule = syntax_metadata.get("TABLE-VALUED PARAMETER (TVP)", {})
        tvp_opts = (
            tvp_rule.get("handler_options", {})
            if isinstance(tvp_rule, dict)
            else {}
        )
        inline_tvp_defs = node.metadata.get("table_type_definitions", {})
        if not isinstance(inline_tvp_defs, dict):
            inline_tvp_defs = {}
        db_tvp_defs = loaded_mappings.source_mappings.get("TABLE_VALUED", {})
        if not isinstance(db_tvp_defs, dict):
            db_tvp_defs = {}
        normalized_db_tvp_defs = {
            re.sub(r'[\[\]"\s]', "", key).casefold(): mapping
            for key, mapping in db_tvp_defs.items()
        }

        resolved_tvp_defs: dict[str, dict] = {}
        missing_tvp_col_types: set[str] = set()
        for parameter in converted.parameters:
            if parameter.metadata.get("parameter_kind") != "TABLE_VALUED_PARAMETER":
                continue
            type_schema = str(
                parameter.data_type_metadata.get("type_schema") or ""
            ).strip().strip('[]"')
            base_type = parameter.data_type.strip().strip('[]"')
            raw_qualified = f"{type_schema}.{base_type}" if type_schema else base_type
            lookup_keys = [raw_qualified.casefold()]
            if not type_schema:
                if converted.header.schema:
                    lookup_keys.append(
                        f"{converted.header.schema.strip().strip('[]\"')}.{base_type}".casefold()
                    )
                lookup_keys.append(f"dbo.{base_type}".casefold())
            else:
                lookup_keys.append(base_type.casefold())

            source_def = None
            for key in lookup_keys:
                if key in inline_tvp_defs:
                    source_def = inline_tvp_defs[key]
                    break
            if source_def is None:
                for key in lookup_keys:
                    db_entry = normalized_db_tvp_defs.get(key)
                    if isinstance(db_entry, dict):
                        db_meta = db_entry.get("metadata", {})
                        if isinstance(db_meta, dict) and isinstance(db_meta.get("columns"), list):
                            source_def = {
                                "schema": type_schema or None,
                                "name": base_type,
                                "columns": db_meta["columns"],
                                "target": db_entry.get("target"),
                            }
                            break
            if source_def is None or not source_def.get("columns"):
                warnings.append({
                    "code": "TVP_TYPE_METADATA_NOT_FOUND",
                    "source_type": raw_qualified,
                    "parameter_name": parameter.name,
                    "message": (
                        f"Table-valued parameter @{parameter.name} references user-defined "
                        f"table type '{raw_qualified}', which has no CREATE TYPE ... AS TABLE "
                        "definition or TABLE_VALUED column metadata configured."
                    ),
                    "location": self._location_text(parameter.location),
                })
                continue
            if source_def.get("unsupported_features"):
                warnings.append({
                    "code": "TVP_TYPE_METADATA_NOT_FOUND",
                    "source_type": raw_qualified,
                    "parameter_name": parameter.name,
                    "message": "; ".join(str(x) for x in source_def["unsupported_features"]),
                    "location": self._location_text(parameter.location),
                })
                continue

            resolved_tvp_defs[parameter.name.casefold()] = source_def
            for col in source_def["columns"]:
                col_type = str(col.get("data_type") or "").strip()
                if col_type:
                    missing_tvp_col_types.add(col_type)

        if missing_tvp_col_types:
            extra_mappings = load_procedure_mappings(
                source_dialect,
                target_dialect,
                source_types=missing_tvp_col_types,
                syntax_constructs=(),
                outputs=(),
                functions=(),
                source_sql="",
            )
            if extra_mappings.data_types:
                datatype_mappings = {
                    **extra_mappings.data_types,
                    **datatype_mappings,
                }
                datatype_converter = MSSQLDataTypeConverter(datatype_mappings)
                statement_converter.datatype_mappings = datatype_mappings
                statement_converter.expression_converter.datatype_converter = (
                    MSSQLDataTypeConverter(datatype_mappings)
                )

        tvp_sources: dict[str, dict[str, object]] = {}
        alias_prefix = str(tvp_opts.get("alias_prefix") or "_tvp_")
        for parameter in converted.parameters:
            if (
                parameter.metadata.get("parameter_kind") == "TABLE_VALUED_PARAMETER"
                and isinstance(tvp_rule, dict)
                and tvp_rule.get("auto_convert")
                and isinstance(tvp_opts, dict)
            ):
                source_def = resolved_tvp_defs.get(parameter.name.casefold())
                if source_def is None:
                    continue
                base_type = str(source_def.get("name") or parameter.data_type).strip().strip('[]"')
                type_schema = str(
                    parameter.data_type_metadata.get("type_schema")
                    or source_def.get("schema")
                    or ""
                ).strip().strip('[]"')
                if tvp_opts.get("lowercase_type_name", True):
                    base_type = base_type.lower()
                    type_schema = type_schema.lower() if type_schema else ""
                qualified_type = (
                    f"{type_schema}.{base_type}" if type_schema else base_type
                )
                converted_columns: list[dict[str, object]] = []
                for col in source_def["columns"]:
                    col_name = str(col.get("name") or "").strip()
                    col_quoted = bool(col.get("quoted")) or col_name.startswith(("[", '"'))
                    clean_col = col_name.strip('[]"')
                    pg_col = clean_col if col_quoted else clean_col.lower()
                    col_source_type = str(col.get("data_type") or "").strip()
                    mapped_col_type, col_found = datatype_converter.convert_with_status(
                        col_source_type
                    )
                    if not col_found:
                        warnings.append({
                            "code": "TYPE_MAPPING_NOT_FOUND",
                            "source_type": col_source_type,
                            "parameter_name": parameter.name,
                            "column_name": clean_col,
                            "location": self._location_text(parameter.location),
                        })
                    converted_columns.append({
                        "name": clean_col,
                        "pg_name": pg_col,
                        "quoted": col_quoted,
                        "data_type": mapped_col_type,
                    })

                type_template = str(
                    tvp_opts.get("parameter_type_template") or "{target_type}[]"
                )
                from_template = str(
                    tvp_opts.get("from_source_template")
                    or "UNNEST({target_variable})"
                )
                parameter.data_type = type_template.format(
                    target_type=qualified_type
                )
                parameter.metadata = {
                    **parameter.metadata,
                    "tvp_type_definition": {
                        "schema": type_schema or None,
                        "name": base_type,
                        "qualified_type": qualified_type,
                        "columns": converted_columns,
                    },
                }
                source_name = parameter.name.removeprefix("@").casefold()
                target_var = variable_names.get(
                    source_name, f"p_{source_name}"
                )
                tvp_sources[target_var.casefold()] = {
                    "expression": from_template.format(target_variable=target_var),
                    "default_alias": f"{alias_prefix}{source_name}",
                    "columns": [
                        {"name": c["pg_name"], "quoted": c["quoted"]}
                        for c in converted_columns
                    ],
                }
                continue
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
        statement_converter.tvp_sources = tvp_sources

        self._hoist_catch_diagnostic_assignments(
            converted.body, converted.declarations
        )
        apply_declaration_replacements(converted.declarations, action_plan)
        for declaration in converted.declarations:
            if not hasattr(declaration, "data_type"):
                continue
            if declaration.metadata.get("generated_by") in {
                "postgres_generator",
                "database_mapping_action",
                "mssql_error_diagnostics",
            }:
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
                if (
                    not re.search(
                        r"\bXACT_STATE\s*\(",
                        declaration.initial_value,
                        re.IGNORECASE,
                    )
                    and not re.search(
                        r"(?<![\w$@#])@@TRANCOUNT(?![\w$])",
                        declaration.initial_value,
                        re.IGNORECASE,
                    )
                ):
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

        source_body = apply_mapping_actions(
            converted.body,
            action_plan,
            variable_names,
        )
        source_body, xact_guard_removed = remove_xact_state_catch_guards(source_body)
        source_exception_handlers = apply_mapping_actions(
            node.exception_handlers, action_plan, variable_names
        )
        source_exception_handlers, _ = remove_xact_state_catch_guards(
            source_exception_handlers
        )
        tx_metadata_report = handle_unsupported_transaction_metadata(
            source_body, converted.declarations
        )
        if tx_metadata_report.get("has_trancount_metadata"):
            warnings.append({
                "code": "TRANCOUNT_SEMANTIC_DIFFERENCE",
                "construct": "@@TRANCOUNT",
                "category": "TRANSACTION",
                "message": (
                    "SQL Server @@TRANCOUNT has no PostgreSQL equivalent (no NULL or fake "
                    "counter values were generated); unsupported transaction metadata was "
                    "omitted or explicitly flagged."
                ),
            })

        if xact_guard_removed:
            # All pure CATCH rollback guards on XACT_STATE() were resolved structurally;
            # drop function-call warning unless another non-guard XACT_STATE() remains.
            converted.metadata = deepcopy(converted.metadata)
        if tx_metadata_report.get("has_catch_xact_state_metadata"):
            warnings.append({
                "code": "XACT_STATE_SEMANTIC_DIFFERENCE",
                "construct": "XACT_STATE()",
                "category": "ERROR_HANDLING",
                "message": (
                    "SQL Server XACT_STATE() has no PostgreSQL equivalent (no NULL or fake "
                    "transaction state values were generated); unsupported transaction metadata "
                    "was omitted or explicitly flagged."
                ),
            })
        if tx_metadata_report.get("has_error_line"):
            warnings.append({
                "code": "ERROR_LINE_SEMANTIC_DIFFERENCE",
                "construct": "ERROR_LINE()",
                "category": "ERROR_HANDLING",
                "message": (
                    "PostgreSQL PG_EXCEPTION_CONTEXT reports the PL/pgSQL runtime line "
                    "(pg_context_line) rather than the original SQL Server ERROR_LINE()."
                ),
            })
        if tx_metadata_report.get("has_catch_error_number"):
            warnings.append({
                "code": "ERROR_NUMBER_SEMANTIC_DIFFERENCE",
                "construct": "ERROR_NUMBER()",
                "category": "ERROR_HANDLING",
                "message": (
                    "PostgreSQL has no SQL Server integer ERROR_NUMBER(); authentic "
                    "RETURNED_SQLSTATE is preserved in pg_sqlstate without hardcoded CASE mappings."
                ),
            })
        if tx_metadata_report.get("has_error_severity"):
            warnings.append({
                "code": "ERROR_SEVERITY_SEMANTIC_DIFFERENCE",
                "construct": "ERROR_SEVERITY()",
                "category": "ERROR_HANDLING",
                "message": (
                    "SQL Server ERROR_SEVERITY() has no PostgreSQL equivalent (no NULL "
                    "placeholder was generated); re-raised CATCH errors use RAISE EXCEPTION."
                ),
            })
        if tx_metadata_report.get("has_error_state"):
            warnings.append({
                "code": "ERROR_STATE_SEMANTIC_DIFFERENCE",
                "construct": "ERROR_STATE()",
                "category": "ERROR_HANDLING",
                "message": (
                    "SQL Server ERROR_STATE() has no PostgreSQL equivalent (no NULL "
                    "placeholder was generated)."
                ),
            })
        for guard_source in action_plan.unapplied_required_guards:
            warnings.append({
                "code": "DATABASE_MAPPING_REQUIRES_REVIEW",
                "construct": guard_source,
                "category": "SYSTEM_VARIABLE",
                "message": (
                    f"No supported {guard_source} rollback guard was found in a TRY/CATCH handler; "
                    "manual transaction review is required."
                ),
            })
        converted.body = [statement_converter.convert(item) for item in source_body]
        self._prune_unused_openxml_handle_declarations(
            converted, statement_converter.consumed_openxml_handles
        )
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
        transaction_context, transaction_warnings = (
            self._analyze_and_annotate_transactions(
                converted,
                syntax_metadata=syntax_metadata,
                depth_trackers=action_plan.transaction_depth_trackers,
                variable_names=variable_names,
            )
        )
        warnings.extend(transaction_warnings)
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
                "TVP_TYPE_METADATA_NOT_FOUND",
                "NO_DATA_TYPE_MAPPINGS_FOUND",
                "TABLE_VARIABLE_REQUIRES_REVIEW",
                "DATABASE_MAPPING_REQUIRES_REVIEW",
                "FUNCTION_HANDLER_REQUIRES_REVIEW",
                "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                "OUTPUT_MAPPING_NOT_FOUND",
                "OUTPUT_SEMANTIC_TRANSLATION_FAILED",
                "TRANSACTION_CONTEXT_INCOMPATIBLE",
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
            "transaction_context": transaction_context,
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
                if value.statement_type == StatementKind.DECLARE:
                    rewritten.attributes = deepcopy(value.attributes)
                else:
                    rewritten.attributes = rewrite_values(value.attributes)
                rewritten.body = rewrite_values(value.body)
                rewritten.else_body = rewrite_values(value.else_body)
                if value.original_sql and value.statement_type != StatementKind.DECLARE:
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
                            rf"(?<![A-Za-z0-9_$])@{re.escape(name)}(?![A-Za-z0-9_$])",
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
    def _hoist_catch_diagnostic_assignments(
        cls,
        statements: list[Statement],
        declarations: list[VariableDeclaration],
    ) -> None:
        """Move CATCH-local diagnostic/TRANCOUNT initializers from DECLARE into catch_body."""
        diag_pattern = re.compile(
            r"\b(?:ERROR_MESSAGE|ERROR_LINE|ERROR_PROCEDURE|ERROR_SEVERITY|ERROR_STATE|XACT_STATE)\s*\(\s*\)"
            r"|(?<![\w$@#])@@TRANCOUNT(?![\w$])",
            re.IGNORECASE,
        )
        cleared_names: set[str] = set()

        def rewrite_catch_list(items: list[Statement]) -> list[Statement]:
            rewritten: list[Statement] = []
            for item in items:
                if item.statement_type == StatementKind.DECLARE:
                    decls = item.attributes.get("declarations", [])
                    deferred: list[Statement] = []
                    for decl in decls:
                        if not isinstance(decl, VariableDeclaration):
                            continue
                        init_val = getattr(decl, "initial_value", None)
                        if isinstance(init_val, str) and diag_pattern.search(init_val):
                            clean = str(decl.name).removeprefix("@").strip()
                            expr = init_val.strip().rstrip(";")
                            deferred.append(
                                Statement(
                                    statement_type=StatementKind.ASSIGNMENT,
                                    attributes={
                                        "source_sql": f"SET @{clean} = {expr};"
                                    },
                                    original_sql=f"SET @{clean} = {expr};",
                                    location=decl.location,
                                )
                            )
                            decl.initial_value = None
                            cleared_names.add(clean.casefold())
                    rewritten.append(item)
                    rewritten.extend(deferred)
                    continue
                if item.body:
                    item.body = rewrite_catch_list(item.body)
                if item.else_body:
                    item.else_body = rewrite_catch_list(item.else_body)
                rewritten.append(item)
            return rewritten

        def visit(items: list[Statement]) -> None:
            for statement in items:
                if statement.attributes.get("handler_type") == "TRY_CATCH":
                    catch_body = statement.attributes.get("catch_body", [])
                    statement.attributes["catch_body"] = rewrite_catch_list(catch_body)
                visit(statement.body)
                visit(statement.else_body)
                if statement.attributes.get("handler_type") != "TRY_CATCH":
                    visit(statement.attributes.get("catch_body", []))

        visit(statements)
        if cleared_names:
            for decl in declarations:
                if (
                    isinstance(decl, VariableDeclaration)
                    and str(decl.name).removeprefix("@").casefold() in cleared_names
                ):
                    decl.initial_value = None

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

    @staticmethod
    def _collect_tvp_type_constructs(
        parameters, default_schema: str | None = None
    ) -> set[str]:
        """Collect TABLE_VALUED type lookup names for READONLY parameters."""
        constructs: set[str] = set()
        clean_default_schema = (
            str(default_schema).strip().strip('[]"') if default_schema else ""
        )
        for parameter in parameters or ():
            if getattr(parameter, "metadata", {}).get("parameter_kind") != "TABLE_VALUED_PARAMETER":
                continue
            base_type = str(getattr(parameter, "data_type", "") or "").strip().strip('[]"')
            type_schema = str(
                getattr(parameter, "data_type_metadata", {}).get("type_schema") or ""
            ).strip().strip('[]"')
            if base_type:
                constructs.add(base_type)
            if type_schema and base_type:
                constructs.add(f"{type_schema}.{base_type}")
            elif base_type:
                if clean_default_schema:
                    constructs.add(f"{clean_default_schema}.{base_type}")
                constructs.add(f"dbo.{base_type}")
        return constructs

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
            if (
                getattr(item, "metadata", {}).get("parameter_kind")
                == "TABLE_VALUED_PARAMETER"
            ):
                return
            if hasattr(item, "metadata") and isinstance(getattr(item, "metadata", None), dict):
                inline_tvps = item.metadata.get("table_type_definitions")
                if isinstance(inline_tvps, dict):
                    for tvp_def in inline_tvps.values():
                        if isinstance(tvp_def, dict):
                            found.update(
                                str(col["data_type"])
                                for col in tvp_def.get("columns", [])
                                if isinstance(col, dict) and col.get("data_type")
                            )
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
                    if re.search(r"\bOPENXML\s*\(", source_sql, re.IGNORECASE):
                        found.update(extract_openxml_with_types(source_sql))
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
    def _prune_unused_openxml_handle_declarations(
        cls, procedure: Procedure, consumed_handles: set[str]
    ) -> None:
        """Drop consumed OPENXML integer handle variables no longer used in target SQL."""
        if not consumed_handles:
            return

        remaining_sql_parts: list[str] = []

        def collect_remaining(statements: list[Statement]) -> None:
            for statement in statements:
                if statement.metadata.get("skip_generation"):
                    continue
                if statement.statement_type == StatementKind.DECLARE:
                    continue
                pg_sql = statement.metadata.get("postgres_sql")
                if isinstance(pg_sql, str) and pg_sql.strip():
                    remaining_sql_parts.append(pg_sql)
                else:
                    if statement.original_sql and not statement.body:
                        remaining_sql_parts.append(statement.original_sql)
                    for attr_val in statement.attributes.values():
                        if isinstance(attr_val, str):
                            remaining_sql_parts.append(attr_val)
                collect_remaining(statement.body)
                collect_remaining(statement.else_body)
                collect_remaining(statement.attributes.get("catch_body", []))

        collect_remaining(procedure.body)
        collect_remaining(procedure.exception_handlers)
        remaining_blob = "\n".join(remaining_sql_parts)

        unused: set[str] = set()
        for handle_key in consumed_handles:
            pat = re.compile(
                rf"(?<![\w$])(?:@{re.escape(handle_key)}|p_{re.escape(handle_key)})(?![\w$])",
                re.IGNORECASE,
            )
            if not pat.search(remaining_blob):
                unused.add(handle_key)

        if not unused:
            return

        procedure.declarations = [
            decl
            for decl in procedure.declarations
            if str(getattr(decl, "name", "")).lstrip("@").casefold() not in unused
        ]

        def mark_declare_skipped(statements: list[Statement]) -> None:
            for statement in statements:
                if statement.statement_type == StatementKind.DECLARE:
                    decls = statement.attributes.get("declarations") or []
                    kept = [
                        d
                        for d in decls
                        if str(getattr(d, "name", "")).lstrip("@").casefold() not in unused
                    ]
                    if decls and not kept:
                        statement.metadata["skip_generation"] = True
                        statement.metadata["postgres_sql"] = ""
                    elif len(kept) != len(decls):
                        statement.attributes["declarations"] = kept
                mark_declare_skipped(statement.body)
                mark_declare_skipped(statement.else_body)
                mark_declare_skipped(statement.attributes.get("catch_body", []))

        mark_declare_skipped(procedure.body)
        mark_declare_skipped(procedure.exception_handlers)

    @classmethod
    def _collect_query_handler_rules(cls, statements: list[Statement]) -> set[str]:
        """Load syntax-handler mappings for relational AST constructs in a procedure."""
        requested: set[str] = set()
        construct_pattern = re.compile(
            r"\b(PIVOT|UNPIVOT|TABLESAMPLE|SYSTEM_TIME|OPENXML|SP_XML_PREPAREDOCUMENT|SP_XML_REMOVEDOCUMENT)\b",
            re.IGNORECASE,
        )
        xml_method_pattern = re.compile(r"\.(nodes|value)\s*\(", re.IGNORECASE)

        def visit(items):
            for statement in items:
                if (
                    statement.statement_type == StatementKind.INSERT
                    and isinstance(statement.attributes.get("exec_call"), dict)
                ):
                    requested.add("INSERT EXEC")
                if statement.statement_type == StatementKind.CALL and isinstance(
                    statement.attributes.get("call"), dict
                ):
                    proc = (
                        str(statement.attributes["call"].get("procedure") or "")
                        .split(".")[-1]
                        .strip("[]\"` ")
                        .upper()
                    )
                    if proc in {"SP_XML_PREPAREDOCUMENT", "SP_XML_REMOVEDOCUMENT"}:
                        requested.add(proc)
                source_sql = (
                    statement.attributes.get("source_sql")
                    or statement.original_sql
                    or ""
                )
                requested.update(
                    match.group(1).upper()
                    for match in construct_pattern.finditer(source_sql)
                )
                requested.update(
                    f"XML.{match.group(1).upper()}()"
                    for match in xml_method_pattern.finditer(source_sql)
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
                        normalized_tokens = " ".join(
                            source_sql.strip().rstrip(";").upper().split()
                        ).split()
                        requested.add(option)
                        for idx in range(2, len(normalized_tokens) + 1):
                            requested.add(" ".join(normalized_tokens[:idx]))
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
    def _collect_transaction_constructs(
        cls, statements: list[Statement]
    ) -> set[str]:
        """Collect TRANSACTION DB mapping keys directly from IR nodes."""
        key_map = {
            "BEGIN": "BEGIN TRANSACTION",
            "COMMIT": "COMMIT TRANSACTION",
            "ROLLBACK": "ROLLBACK TRANSACTION",
            "SAVEPOINT": "SAVE TRANSACTION",
        }
        requested: set[str] = set()

        def visit(items):
            for statement in items:
                if statement.statement_type == StatementKind.TRANSACTION:
                    requested.add("NESTED TRANSACTION")
                    action = str(
                        statement.attributes.get("tx_action", "")
                    ).upper()
                    tx_name = statement.attributes.get("tx_name")
                    if action == "ROLLBACK" and tx_name:
                        requested.add("ROLLBACK TO SAVEPOINT")
                    if not action:
                        sql = str(
                            statement.attributes.get("source_sql")
                            or statement.original_sql
                            or ""
                        ).upper()
                        for tok, name in (
                            ("SAVE", "SAVE TRANSACTION"),
                            ("BEGIN", "BEGIN TRANSACTION"),
                            ("COMMIT", "COMMIT TRANSACTION"),
                            ("ROLLBACK", "ROLLBACK TRANSACTION"),
                        ):
                            if re.match(rf"\s*{tok}\b", sql):
                                requested.add(name)
                                if tok == "ROLLBACK" and re.match(
                                    r"\s*ROLLBACK\s+(?:TRAN(?:SACTION)?\s+)?[A-Za-z_][\w$]*",
                                    sql,
                                ):
                                    requested.add("ROLLBACK TO SAVEPOINT")
                                break
                    elif action in key_map:
                        requested.add(key_map[action])
                visit(statement.body)
                visit(statement.else_body)
                visit(statement.attributes.get("catch_body", []))

        visit(statements)
        return requested

    @classmethod
    def _analyze_and_annotate_transactions(
        cls,
        procedure: Procedure,
        *,
        syntax_metadata: dict[str, dict[str, object]] | None = None,
        depth_trackers: list[dict[str, str]] | None = None,
        variable_names: dict[str, str] | None = None,
    ) -> tuple[dict[str, object], list[dict[str, str]]]:
        """Analyze transaction ownership, nesting, subtransactions, and cursor conflicts."""
        tx_metadata = syntax_metadata or {}
        nested_meta = tx_metadata.get("NESTED TRANSACTION", {})
        nested_opts = (
            nested_meta.get("handler_options", {})
            if isinstance(nested_meta, dict)
            else {}
        )
        nested_supported = bool(
            nested_opts.get("supported", True)
            if isinstance(nested_opts, dict)
            else True
        )
        savepoint_meta = tx_metadata.get("SAVE TRANSACTION", {})
        savepoint_opts = (
            savepoint_meta.get("handler_options", {})
            if isinstance(savepoint_meta, dict)
            else {}
        )
        rollback_sp_meta = tx_metadata.get("ROLLBACK TO SAVEPOINT", {})
        rollback_sp_opts = (
            rollback_sp_meta.get("handler_options", {})
            if isinstance(rollback_sp_meta, dict)
            else {}
        )
        savepoint_supported = bool(
            savepoint_opts.get("supported", False)
            if isinstance(savepoint_opts, dict)
            else False
        )
        rollback_sp_supported = bool(
            rollback_sp_opts.get("supported", savepoint_supported)
            if isinstance(rollback_sp_opts, dict)
            else savepoint_supported
        )
        savepoint_reason_code = str(
            (savepoint_opts or {}).get("reason_code")
            or "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL"
        )
        savepoint_sqlstate_prefix = str(
            (savepoint_opts or {}).get("sqlstate_prefix")
            or (rollback_sp_opts or {}).get("sqlstate_prefix")
            or "PS"
        ).upper()
        rollback_opts = (tx_metadata.get("ROLLBACK TRANSACTION") or {}).get(
            "handler_options", {}
        )
        subtx_sqlstate = str(
            (rollback_opts or {}).get("subtransaction_sqlstate") or "PTX01"
        )

        tracker_meta: dict[str, str] | None = None
        if depth_trackers:
            first_tracker = depth_trackers[0]
            raw_var = first_tracker["variable_name"]
            target_var = (
                variable_names.get(raw_var.casefold(), raw_var.lower())
                if variable_names
                else raw_var.lower()
            )
            tracker_meta = {
                "variable": target_var,
                "increment_sql": first_tracker["increment_template"].format(
                    target_variable=target_var
                ),
                "decrement_sql": first_tracker["decrement_template"].format(
                    target_variable=target_var
                ),
                "reset_sql": first_tracker["reset_template"].format(
                    target_variable=target_var
                ),
            }
        procedure_type = (procedure.header.procedure_type or "PROCEDURE").upper()
        semantic_warnings: list[dict[str, str]] = []

        def _suppress_catch_cursors_before_throw(stmts: list[Statement]) -> None:
            for item in stmts:
                if (
                    item.statement_type == StatementKind.EXCEPTION
                    and item.attributes.get("handler_type") == "TRY_CATCH"
                ):
                    c_body = item.attributes.get("catch_body", [])
                    first_throw = None
                    for c in reversed(c_body):
                        if (
                            c.statement_type == StatementKind.EXCEPTION
                            and getattr(c, "parser_rule", None)
                            in {"Throw_statementContext", "Raiseerror_statementContext"}
                        ):
                            first_throw = c
                        elif first_throw is not None:
                            folded_selects = first_throw.metadata.setdefault(
                                "catch_diagnostic_selects", []
                            )
                            for inner in cls._walk_statements([c]):
                                if (
                                    inner.statement_type == StatementKind.SELECT
                                    and (inner.intent or inner.attributes.get("intent"))
                                    == "RESULT_SET"
                                    and not inner.metadata.get(
                                        "catch_before_throw_diagnostic_folded"
                                    )
                                ):
                                    inner.metadata[
                                        "catch_before_throw_diagnostic_folded"
                                    ] = True
                                    folded_selects.insert(0, inner)
                                    semantic_warnings.append({
                                        "code": "CATCH_DIAGNOSTIC_PROPAGATED_IN_EXCEPTION",
                                        "construct": "SELECT / THROW",
                                        "category": "TRANSACTION",
                                        "message": (
                                            "Diagnostic SELECT inside CATCH before THROW/RAISERROR "
                                            "cannot return a REFCURSOR across an uncaught RAISE in PostgreSQL; "
                                            "error metadata is propagated via exception DETAIL instead of PERFORM."
                                        ),
                                        "location": cls._location_text(inner.location),
                                    })
                    _suppress_catch_cursors_before_throw(c_body)
                if item.body:
                    _suppress_catch_cursors_before_throw(item.body)
                if item.else_body:
                    _suppress_catch_cursors_before_throw(item.else_body)

        _suppress_catch_cursors_before_throw(procedure.body)
        result_cursor_count = cls._count_result_cursors(procedure.body)
        has_result_cursors = result_cursor_count > 0
        has_output_parameters = any(
            param.mode.upper() in {"OUT", "INOUT"} for param in procedure.parameters
        ) or any(
            stmt.statement_type == StatementKind.SELECT
            and (stmt.intent or stmt.attributes.get("intent"))
            == "SCALAR_RESULT"
            for stmt in cls._walk_statements(procedure.body)
        )

        tx_statements: list[Statement] = []
        issues: list[dict[str, str]] = []
        seen_issue_keys: set[tuple[str, str]] = set()

        def add_issue(reason_code: str, construct: str, message: str, location=None) -> None:
            loc = cls._location_text(location)
            key = (reason_code, loc)
            if key in seen_issue_keys:
                return
            seen_issue_keys.add(key)
            issues.append({
                "code": "TRANSACTION_CONTEXT_INCOMPATIBLE",
                "reason_code": reason_code,
                "construct": construct,
                "category": "TRANSACTION",
                "message": message,
                "location": loc,
            })

        def statement_raises_exception(stmt: Statement) -> bool:
            if stmt.statement_type == StatementKind.EXCEPTION:
                rule = getattr(stmt, "parser_rule", None)
                if rule == "Throw_statementContext":
                    return True
                if rule == "Raiseerror_statementContext":
                    return bool(
                        stmt.metadata.get("raiserror_raises_exception", False)
                        and not stmt.metadata.get("raiserror_dynamic_severity", False)
                    )
            if stmt.statement_type == StatementKind.BLOCK and stmt.body:
                return any(statement_raises_exception(child) for child in stmt.body)
            return False

        def statement_terminates(stmt: Statement) -> bool:
            if stmt.statement_type == StatementKind.RETURN:
                return True
            if (
                stmt.statement_type == StatementKind.EXCEPTION
                and getattr(stmt, "parser_rule", None)
                in {"Throw_statementContext", "Raiseerror_statementContext"}
            ):
                return True
            if stmt.statement_type == StatementKind.BLOCK and stmt.body:
                return any(statement_terminates(child) for child in stmt.body)
            return False

        def branch_terminates(stmts: list[Statement]) -> bool:
            return any(statement_terminates(stmt) for stmt in stmts)

        def block_contains_dml(stmts: list[Statement]) -> bool:
            dml_kinds = {
                StatementKind.INSERT,
                StatementKind.UPDATE,
                StatementKind.DELETE,
                StatementKind.MERGE,
            }
            for item in cls._walk_statements(stmts):
                if item.statement_type in dml_kinds:
                    return True
            return False

        def block_ends_with_throw_or_raise(stmts: list[Statement]) -> bool:
            flattened = []
            for item in stmts:
                if item.statement_type == StatementKind.BLOCK:
                    flattened.extend(item.body)
                else:
                    flattened.append(item)
            # Trailing RETURN after an unconditional THROW/RAISERROR is unreachable;
            # strip trailing RETURN/TRANSACTION wrappers before checking propagation.
            while flattened and flattened[-1].statement_type == StatementKind.RETURN:
                flattened.pop()
            for item in reversed(flattened):
                if (
                    item.statement_type == StatementKind.EXCEPTION
                    and (
                        getattr(item, "parser_rule", None) == "Throw_statementContext"
                        or (
                            getattr(item, "parser_rule", None) == "Raiseerror_statementContext"
                            and item.metadata.get("raiserror_raises_exception", True)
                        )
                    )
                ):
                    return True
                if item.statement_type == StatementKind.IF:
                    if branch_terminates(item.body) or branch_terminates(item.else_body):
                        return True
                if item.statement_type != StatementKind.TRANSACTION:
                    break
            return False

        protected_re = re.compile(
            r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\r\n]*|/\*[\s\S]*?\*/)"
        )

        def has_remaining_xact_state(value) -> list[Statement]:
            matches: list[Statement] = []
            pattern = re.compile(r"\bXACT_STATE\s*\(", re.IGNORECASE)
            container_kinds = {
                StatementKind.BLOCK,
                StatementKind.EXCEPTION,
                StatementKind.IF,
                StatementKind.LOOP,
            }
            for stmt in cls._walk_statements(value):
                if stmt.statement_type == StatementKind.DECLARE:
                    continue
                if (
                    stmt.metadata.get("omitted_tx_metadata_comment")
                    or stmt.metadata.get("skip_sqlglot_for_folded_catch_select")
                ):
                    continue
                if stmt.statement_type in {StatementKind.IF, StatementKind.LOOP}:
                    cond = stmt.attributes.get("condition", "")
                    if isinstance(cond, str) and pattern.search(
                        " ".join(protected_re.split(cond)[::2])
                    ):
                        matches.append(stmt)
                    continue
                if stmt.statement_type in container_kinds and getattr(
                    stmt, "parser_rule", None
                ) not in {"Throw_statementContext", "Raiseerror_statementContext"}:
                    continue
                for text in (
                    stmt.attributes.get("source_sql", ""),
                    stmt.original_sql or "",
                ):
                    if isinstance(text, str) and pattern.search(
                        " ".join(protected_re.split(text)[::2])
                    ):
                        matches.append(stmt)
                        break
            return matches

        remaining_xact_stmts = has_remaining_xact_state(procedure.body)
        xact_state_declarations = list(procedure.declarations)
        xact_state_declarations.extend(
            declaration
            for statement in cls._walk_statements(procedure.body)
            if statement.statement_type == StatementKind.DECLARE
            for declaration in statement.attributes.get("declarations", [])
            if isinstance(declaration, VariableDeclaration)
        )
        for decl in xact_state_declarations:
            init_val = getattr(decl, "initial_value", None)
            if isinstance(init_val, str) and re.search(
                r"\bXACT_STATE\s*\(", init_val, re.IGNORECASE
            ):
                add_issue(
                    "XACT_STATE_UNSUPPORTED",
                    "XACT_STATE()",
                    "XACT_STATE() tri-state transaction status in variable declarations is unsupported in PostgreSQL.",
                    decl.location,
                )
        for xstmt in remaining_xact_stmts:
            add_issue(
                "XACT_STATE_UNSUPPORTED",
                "XACT_STATE()",
                "XACT_STATE() cannot be safely translated outside a pure CATCH rollback guard in PostgreSQL.",
                xstmt.location,
            )

        remaining_trancount_stmts: list[Statement] = []
        trancount_call_re = re.compile(r"(?<![\w$@#])@@TRANCOUNT(?![\w$])", re.IGNORECASE)
        def _has_unquoted_trancount(val) -> bool:
            if not isinstance(val, str):
                return False
            parts = protected_re.split(val)
            return any(trancount_call_re.search(parts[i]) for i in range(0, len(parts), 2))

        for stmt in cls._walk_statements(procedure.body):
            if stmt.statement_type == StatementKind.DECLARE:
                continue
            if (
                stmt.metadata.get("omitted_tx_metadata_comment")
                or stmt.metadata.get("skip_sqlglot_for_folded_catch_select")
            ):
                continue
            if stmt.statement_type in {StatementKind.IF, StatementKind.LOOP}:
                if _has_unquoted_trancount(stmt.attributes.get("condition", "")):
                    remaining_trancount_stmts.append(stmt)
                continue
            if stmt.statement_type in {StatementKind.BLOCK, StatementKind.EXCEPTION}:
                continue
            for text_val in (
                stmt.attributes.get("source_sql", ""),
                stmt.original_sql or "",
                stmt.metadata.get("postgres_sql", ""),
            ):
                if _has_unquoted_trancount(text_val):
                    remaining_trancount_stmts.append(stmt)
                    break
        for tstmt in remaining_trancount_stmts:
            add_issue(
                "TRANCOUNT_CONTROL_FLOW_UNSUPPORTED",
                "@@TRANCOUNT",
                "SQL Server @@TRANCOUNT control-flow or arithmetic logic cannot be safely translated because PostgreSQL does not track SQL Server transaction depth.",
                tstmt.location,
            )

        error_call_re = re.compile(r"(?<![\w$@#])@@ERROR(?![\w$])", re.IGNORECASE)

        def _has_unquoted_error_ref(val) -> bool:
            if not isinstance(val, str):
                return False
            parts = protected_re.split(val)
            return any(error_call_re.search(parts[i]) for i in range(0, len(parts), 2))

        for decl in xact_state_declarations:
            for val in (getattr(decl, "initial_value", None), getattr(decl, "query", None)):
                if _has_unquoted_error_ref(val):
                    add_issue(
                        "ERROR_STATUS_UNSUPPORTED",
                        "@@ERROR",
                        (
                            "SQL Server @@ERROR integer codes or variable declarations cannot be safely "
                            "translated to PostgreSQL; only zero/non-zero IF @@ERROR checks immediately "
                            "following an executable statement are supported."
                        ),
                        decl.location,
                    )
                    break

        for stmt in cls._walk_statements(procedure.body):
            if stmt.statement_type == StatementKind.DECLARE:
                continue
            if stmt.statement_type in {StatementKind.IF, StatementKind.LOOP}:
                if _has_unquoted_error_ref(stmt.attributes.get("condition", "")):
                    add_issue(
                        "ERROR_STATUS_UNSUPPORTED",
                        "@@ERROR",
                        (
                            "SQL Server @@ERROR integer codes or unguarded IF conditions cannot be safely "
                            "translated to PostgreSQL; only zero/non-zero IF @@ERROR checks immediately "
                            "following an executable statement are supported."
                        ),
                        stmt.location,
                    )
                continue
            if stmt.statement_type in {StatementKind.BLOCK, StatementKind.EXCEPTION}:
                continue
            for text_val in (
                stmt.attributes.get("source_sql", ""),
                stmt.original_sql or "",
                stmt.metadata.get("postgres_sql", ""),
            ):
                if _has_unquoted_error_ref(text_val):
                    add_issue(
                        "ERROR_STATUS_UNSUPPORTED",
                        "@@ERROR",
                        (
                            "SQL Server @@ERROR integer codes or assignments cannot be safely translated "
                            "to PostgreSQL; only zero/non-zero IF @@ERROR checks immediately following an "
                            "executable statement are supported."
                        ),
                        stmt.location,
                    )
                    break

        state = {
            "max_depth": 0,
            "nested": False,
            "savepoints": [],
        }

        def tx_action_of(stmt: Statement) -> tuple[str, str | None, bool]:
            action = str(stmt.attributes.get("tx_action", "")).upper()
            name = stmt.attributes.get("tx_name")
            distributed = bool(stmt.attributes.get("distributed"))
            if not action:
                normalized = re.sub(
                    r"\s+",
                    " ",
                    str(stmt.attributes.get("source_sql") or stmt.original_sql or "")
                    .strip()
                    .rstrip(";"),
                ).upper()
                if normalized.startswith("SAVE"):
                    action = "SAVEPOINT"
                elif normalized.startswith("BEGIN"):
                    action = "BEGIN"
                elif normalized.startswith("COMMIT"):
                    action = "COMMIT"
                elif normalized.startswith("ROLLBACK"):
                    action = "ROLLBACK"
                parts = re.fullmatch(
                    r"(?:BEGIN|COMMIT|ROLLBACK|SAVE)(?: TRAN(?:SACTION)?)?(?: (\w+))?",
                    normalized,
                )
                if parts and parts.group(1) and name is None:
                    name = parts.group(1)
            return action, name, distributed

        def walk_scope(
            stmts: list[Statement],
            depth: int,
            in_subtx: bool,
            in_catch: bool,
            outer_dml_seen: bool,
            in_savepoint_subtx: bool = False,
        ) -> tuple[int, bool]:
            cur_depth = depth
            cur_dml = outer_dml_seen
            for idx, stmt in enumerate(stmts):
                trailing = stmts[idx + 1 :]
                if stmt.statement_type == StatementKind.TRANSACTION:
                    tx_statements.append(stmt)
                    if tracker_meta is not None:
                        stmt.metadata["transaction_depth_tracker"] = tracker_meta
                    action, name, distributed = tx_action_of(stmt)
                    if distributed:
                        add_issue(
                            "DISTRIBUTED_TRANSACTION_UNSUPPORTED",
                            "BEGIN DISTRIBUTED TRANSACTION",
                            "Distributed transactions cannot be controlled inside a PostgreSQL procedure.",
                            stmt.location,
                        )
                        stmt.metadata["transaction_action"] = "incompatible"
                        continue
                    if action == "SAVEPOINT" or (action == "ROLLBACK" and name):
                        sp_name = name or "savepoint"
                        if sp_name not in state["savepoints"]:
                            state["savepoints"].append(sp_name)
                        tx_action = stmt.metadata.get("transaction_action")
                        if tx_action not in {
                            "begin_savepoint_subtx",
                            "omit_unused_savepoint",
                            "raise_savepoint_rollback",
                            "incompatible",
                        }:
                            add_issue(
                                savepoint_reason_code,
                                str(stmt.attributes.get("source_sql") or "SAVE TRANSACTION"),
                                "PostgreSQL PL/pgSQL procedures do not support SQL SAVEPOINT or ROLLBACK TO SAVEPOINT; use BEGIN ... EXCEPTION subtransactions.",
                                stmt.location,
                            )
                            stmt.metadata["transaction_action"] = "incompatible"
                        continue
                    if action == "BEGIN":
                        if cur_depth >= 1:
                            state["nested"] = True
                            if nested_supported:
                                stmt.metadata["transaction_action"] = "comment_nested_begin"
                            else:
                                add_issue(
                                    "NESTED_TRANSACTION_UNSUPPORTED",
                                    "BEGIN TRANSACTION",
                                    "SQL Server nested transactions (@@TRANCOUNT > 1) cannot be mapped to flat COMMIT in PostgreSQL.",
                                    stmt.location,
                                )
                                stmt.metadata["transaction_action"] = "incompatible"
                        else:
                            stmt.metadata["transaction_action"] = "comment_begin"
                        cur_depth += 1
                        state["max_depth"] = max(state["max_depth"], cur_depth)
                    elif action == "COMMIT":
                        if in_subtx and not in_catch:
                            trailing_work = any(
                                item.statement_type
                                not in {StatementKind.RETURN, StatementKind.DECLARE}
                                for item in trailing
                            )
                            if cur_depth >= 2 and nested_supported and not in_savepoint_subtx:
                                stmt.metadata["transaction_action"] = "omit_nested_commit"
                            elif in_savepoint_subtx:
                                add_issue(
                                    "SUBTRANSACTION_COMMIT_UNSUPPORTED",
                                    "COMMIT TRANSACTION",
                                    "PostgreSQL forbids COMMIT inside a savepoint BEGIN ... EXCEPTION subtransaction.",
                                    stmt.location,
                                )
                                stmt.metadata["transaction_action"] = "incompatible"
                            elif trailing_work and not has_result_cursors:
                                add_issue(
                                    "SUBTRANSACTION_COMMIT_UNSUPPORTED",
                                    "COMMIT TRANSACTION",
                                    "PostgreSQL forbids COMMIT inside a BEGIN ... EXCEPTION subtransaction before subsequent statements in the same TRY block.",
                                    stmt.location,
                                )
                                stmt.metadata["transaction_action"] = "incompatible"
                            else:
                                stmt.metadata["transaction_action"] = (
                                    "omit_caller_owned_commit"
                                    if has_result_cursors
                                    else "defer_subtx_commit"
                                )
                        elif in_catch:
                            add_issue(
                                "SUBTRANSACTION_COMMIT_UNSUPPORTED",
                                "COMMIT TRANSACTION",
                                "PostgreSQL forbids COMMIT inside an EXCEPTION handler.",
                                stmt.location,
                            )
                            stmt.metadata["transaction_action"] = "incompatible"
                        elif tracker_meta is not None:
                            stmt.metadata["transaction_action"] = "pending_dynamic_commit"
                        elif cur_depth >= 2 and nested_supported:
                            stmt.metadata["transaction_action"] = "omit_nested_commit"
                        else:
                            stmt.metadata["transaction_action"] = "pending_commit"
                        cur_depth = max(0, cur_depth - 1)
                    elif action == "ROLLBACK":
                        if in_catch:
                            stmt.metadata["transaction_action"] = "omit_exception_rollback"
                        elif in_subtx:
                            if any(statement_raises_exception(prev) for prev in stmts[:idx]):
                                stmt.metadata["transaction_action"] = "omit_unreachable_rollback"
                            else:
                                add_issue(
                                    "SUBTRANSACTION_TERMINATION_UNSUPPORTED",
                                    "ROLLBACK TRANSACTION",
                                    "PostgreSQL forbids explicit ROLLBACK inside a BEGIN ... EXCEPTION TRY subtransaction block.",
                                    stmt.location,
                                )
                                stmt.metadata["transaction_action"] = "incompatible"
                        else:
                            if branch_terminates(trailing):
                                stmt.metadata["transaction_action"] = "pending_rollback"
                                stmt.metadata["branch_has_propagation"] = any(
                                    item.statement_type == StatementKind.EXCEPTION
                                    and getattr(item, "parser_rule", None)
                                    in {"Throw_statementContext", "Raiseerror_statementContext"}
                                    for item in trailing
                                )
                            else:
                                stmt.metadata["transaction_action"] = "pending_rollback"
                                stmt.metadata["branch_has_propagation"] = False
                        cur_depth = 0
                elif stmt.statement_type == StatementKind.EXCEPTION and stmt.attributes.get("handler_type") == "TRY_CATCH":
                    try_body = stmt.body
                    catch_body = stmt.attributes.get("catch_body", [])
                    try_had_dml = cur_dml or block_contains_dml(try_body)
                    d_after_try, _ = walk_scope(
                        try_body, cur_depth, True, in_catch, cur_dml
                    )
                    had_catch_rollback = bool(stmt.metadata.get("catch_had_rollback")) or any(
                        child.statement_type == StatementKind.TRANSACTION
                        and tx_action_of(child)[0] == "ROLLBACK"
                        for child in cls._walk_statements(catch_body)
                    )
                    walk_scope(catch_body, cur_depth, True, True, cur_dml)
                    propagates = block_ends_with_throw_or_raise(catch_body)
                    if cur_dml and had_catch_rollback and not propagates:
                        add_issue(
                            "SUBTRANSACTION_ROLLBACK_SCOPE_MISMATCH",
                            "ROLLBACK TRANSACTION",
                            "ROLLBACK in CATCH cannot roll back DML executed prior to the BEGIN TRY block without propagating an exception in PostgreSQL.",
                            stmt.location,
                        )
                    has_try_deferred_commit = any(
                        child.statement_type == StatementKind.TRANSACTION
                        and child.metadata.get("transaction_action") == "defer_subtx_commit"
                        for child in try_body
                    )
                    if has_try_deferred_commit and not in_subtx and trailing:
                        if propagates:
                            stmt.metadata["emit_post_try_commit"] = True
                        elif any(
                            item.statement_type
                            not in {StatementKind.RETURN, StatementKind.DECLARE}
                            for item in trailing
                        ):
                            add_issue(
                                "SUBTRANSACTION_COMMIT_UNSUPPORTED",
                                "COMMIT TRANSACTION",
                                "Statements after END CATCH cannot preserve transactional boundary when CATCH swallows exceptions after TRY COMMIT.",
                                stmt.location,
                            )
                    cur_depth = d_after_try
                    cur_dml = try_had_dml
                elif (
                    stmt.statement_type == StatementKind.EXCEPTION
                    and stmt.attributes.get("handler_type") == "TX_SUBTRANSACTION"
                ):
                    cur_depth, cur_dml = walk_scope(
                        stmt.body,
                        cur_depth,
                        True,
                        in_catch,
                        cur_dml,
                        bool(stmt.attributes.get("savepoint_name")),
                    )
                elif (
                    stmt.statement_type == StatementKind.EXCEPTION
                    and stmt.attributes.get("handler_type") == "ERROR_STATUS_GUARD"
                ):
                    catch_body = stmt.attributes.get("catch_body", [])
                    had_dml = cur_dml or block_contains_dml(stmt.body)
                    d_after_guard, _ = walk_scope(
                        stmt.body, cur_depth, True, in_catch, cur_dml
                    )
                    walk_scope(catch_body, cur_depth, True, True, cur_dml)
                    if (
                        cur_dml
                        and stmt.metadata.get("guard_had_rollback")
                        and not block_ends_with_throw_or_raise(catch_body)
                    ):
                        add_issue(
                            "SUBTRANSACTION_ROLLBACK_SCOPE_MISMATCH",
                            "ROLLBACK TRANSACTION",
                            "ROLLBACK in @@ERROR handler cannot roll back DML executed prior to the guarded block without propagating an exception in PostgreSQL.",
                            stmt.location,
                        )
                    cur_depth = d_after_guard
                    cur_dml = had_dml
                elif stmt.statement_type == StatementKind.IF:
                    d_then, dml_then = walk_scope(
                        stmt.body, cur_depth, in_subtx, in_catch, cur_dml
                    )
                    d_else, dml_else = walk_scope(
                        stmt.else_body, cur_depth, in_subtx, in_catch, cur_dml
                    )
                    if stmt.else_body:
                        then_term = branch_terminates(stmt.body)
                        else_term = branch_terminates(stmt.else_body)
                        if then_term and not else_term:
                            cur_depth = d_else
                        elif else_term and not then_term:
                            cur_depth = d_then
                        else:
                            cur_depth = max(d_then, d_else)
                    elif not branch_terminates(stmt.body):
                        cur_depth = d_then
                    cur_dml = dml_then or dml_else
                else:
                    if (
                        stmt.statement_type == StatementKind.ASSIGNMENT
                        and isinstance(stmt.metadata.get("set_directive_options"), dict)
                    ):
                        directive_opts = stmt.metadata["set_directive_options"]
                        source_directive = str(
                            stmt.attributes.get("source_sql")
                            or stmt.original_sql
                            or "SET"
                        ).strip().rstrip(";")
                        if stmt.metadata.get("conversion_status") == "unmapped_set_option_value":
                            tx_statements.append(stmt)
                            add_issue(
                                "SET_DIRECTIVE_VALUE_UNSUPPORTED",
                                source_directive,
                                (
                                    f"Unsupported option value in {stmt.metadata.get('set_directive_rule', 'SET directive')} "
                                    "for PostgreSQL."
                                ),
                                stmt.location,
                            )
                        elif directive_opts.get("requires_clean_transaction"):
                            tx_statements.append(stmt)
                            if has_result_cursors:
                                add_issue(
                                    "ISOLATION_LEVEL_CURSOR_CONFLICT",
                                    source_directive,
                                    (
                                        f"{source_directive} cannot commit an implicit transaction inside a "
                                        "REF CURSOR procedure without breaking caller transaction ownership."
                                    ),
                                    stmt.location,
                                )
                            elif in_subtx or in_catch:
                                add_issue(
                                    "ISOLATION_LEVEL_SUBTRANSACTION_UNSUPPORTED",
                                    source_directive,
                                    (
                                        f"PostgreSQL forbids committing an implicit transaction for {source_directive} "
                                        "inside a BEGIN ... EXCEPTION subtransaction."
                                    ),
                                    stmt.location,
                                )
                            elif cur_dml:
                                add_issue(
                                    "ISOLATION_LEVEL_AFTER_DML_UNSUPPORTED",
                                    source_directive,
                                    (
                                        f"{source_directive} after prior DML cannot execute cleanly in PostgreSQL "
                                        "without committing earlier statements."
                                    ),
                                    stmt.location,
                                )
                            elif procedure_type == "PROCEDURE":
                                pre_statements = directive_opts.get(
                                    "pre_statements_when_allowed"
                                )
                                if isinstance(pre_statements, list) and pre_statements:
                                    stmt.metadata["postgres_prefix_statements"] = [
                                        str(item) for item in pre_statements
                                    ]
                    if stmt.statement_type in {
                        StatementKind.INSERT,
                        StatementKind.UPDATE,
                        StatementKind.DELETE,
                        StatementKind.MERGE,
                    }:
                        cur_dml = True
                    cur_depth, cur_dml = walk_scope(
                        stmt.body, cur_depth, in_subtx, in_catch, cur_dml
                    )
            return cur_depth, cur_dml

        if savepoint_supported and rollback_sp_supported:
            cls._resolve_savepoints(
                procedure.body,
                tx_action_of=tx_action_of,
                sqlstate_prefix=savepoint_sqlstate_prefix,
                reason_code=savepoint_reason_code,
                add_issue=add_issue,
            )

        walk_scope(procedure.body, 0, False, False, False)

        has_transactions = bool(
            tx_statements
            or remaining_xact_stmts
            or issues
            or any(
                s.metadata.get("catch_had_rollback")
                or s.metadata.get("guard_had_rollback")
                for s in cls._walk_statements(procedure.body)
            )
        )

        if not has_transactions:
            return {
                "ownership": "none",
                "procedure_type": procedure_type,
                "has_transactions": False,
                "has_result_cursors": has_result_cursors,
                "result_cursor_count": result_cursor_count,
                "has_output_parameters": has_output_parameters,
                "max_transaction_depth": 0,
                "has_nested_transactions": False,
                "has_savepoints": False,
                "savepoints": [],
                "issues": [],
            }, []

        if procedure_type != "PROCEDURE" and (tx_statements or remaining_xact_stmts):
            add_issue(
                "TRANSACTION_NOT_ALLOWED_IN_FUNCTION",
                "CREATE FUNCTION",
                "PostgreSQL functions cannot execute transaction control (COMMIT/ROLLBACK).",
                procedure.location,
            )

        if issues:
            ownership = "incompatible"
        elif has_result_cursors:
            ownership = "caller_owned"
        else:
            ownership = "procedure_managed"

        def _wrap_cursor_subtx_rollbacks(stmts: list[Statement], had_prior_dml: bool = False) -> bool:
            """Wrap pre-cursor transaction spans in a subtransaction when ROLLBACK occurs without THROW."""
            dml_seen_before = had_prior_dml
            i = 0
            while i < len(stmts):
                st = stmts[i]
                if st.statement_type == StatementKind.BLOCK and st.body:
                    if _wrap_cursor_subtx_rollbacks(st.body, dml_seen_before):
                        return True
                elif (
                    st.statement_type == StatementKind.TRANSACTION
                    and tx_action_of(st)[0] == "BEGIN"
                    and not dml_seen_before
                ):
                    # Scan forward in stmts from i until the end of this tx unit before any cursor opens.
                    end_idx = None
                    last_rollback_idx = None
                    valid_span = True
                    return_actions: set[str] = set()

                    def _collect_pending_rollbacks(items):
                        nonlocal valid_span
                        found_pending = False
                        for idx_inner, inner in enumerate(items):
                            if inner.statement_type == StatementKind.TRANSACTION:
                                act = inner.metadata.get("transaction_action")
                                if act == "pending_rollback" and not inner.metadata.get("branch_has_propagation"):
                                    found_pending = True
                                    # Check remaining sibling statements after this ROLLBACK in its branch.
                                    tail = items[idx_inner + 1 :]
                                    non_trivial = [
                                        t for t in tail
                                        if t.statement_type not in {StatementKind.RETURN, StatementKind.DECLARE}
                                        and not t.metadata.get("skip_generation")
                                    ]
                                    if non_trivial:
                                        valid_span = False
                                    has_ret = any(t.statement_type == StatementKind.RETURN for t in tail)
                                    return_actions.add("RETURN" if has_ret else "NULL")
                            if inner.body and _collect_pending_rollbacks(inner.body):
                                found_pending = True
                            if inner.else_body and _collect_pending_rollbacks(inner.else_body):
                                found_pending = True
                        return found_pending

                    for j in range(i, len(stmts)):
                        cand = stmts[j]
                        if any(statement_produces_result_cursor(x) for x in cls._walk_statements([cand])):
                            break
                        if _collect_pending_rollbacks([cand]) or (
                            cand.statement_type == StatementKind.TRANSACTION
                            and tx_action_of(cand)[0] == "COMMIT"
                        ):
                            end_idx = j
                            if _collect_pending_rollbacks([cand]):
                                last_rollback_idx = j
                        elif (
                            cand.statement_type == StatementKind.IF
                            and any(
                                child.statement_type == StatementKind.TRANSACTION
                                and tx_action_of(child)[0] in {"COMMIT", "ROLLBACK"}
                                for child in cls._walk_statements([cand])
                            )
                        ):
                            end_idx = j

                    if (
                        last_rollback_idx is not None
                        and end_idx is not None
                        and valid_span
                        and len(return_actions) == 1
                    ):
                        span = stmts[i : end_idx + 1]
                        for item in cls._walk_statements(span):
                            if item.statement_type == StatementKind.TRANSACTION:
                                act = item.metadata.get("transaction_action")
                                if act == "pending_rollback" and not item.metadata.get("branch_has_propagation"):
                                    item.metadata["transaction_action"] = "raise_subtx_rollback"
                                elif act in {"pending_commit", "pending_dynamic_commit", "defer_subtx_commit"}:
                                    item.metadata["transaction_action"] = "omit_caller_owned_commit"
                        # Mark any trailing RETURN inside the ROLLBACK branch as handled by exception block.
                        def _skip_rollback_returns(items):
                            for idx_inner, inner in enumerate(items):
                                if (
                                    inner.statement_type == StatementKind.TRANSACTION
                                    and inner.metadata.get("transaction_action") == "raise_subtx_rollback"
                                ):
                                    for tail in items[idx_inner + 1 :]:
                                        if tail.statement_type == StatementKind.RETURN:
                                            tail.metadata["skip_generation"] = True
                                if inner.body:
                                    _skip_rollback_returns(inner.body)
                                if inner.else_body:
                                    _skip_rollback_returns(inner.else_body)
                        _skip_rollback_returns(span)
                        wrapper = Statement(
                            statement_type=StatementKind.EXCEPTION,
                            attributes={
                                "handler_type": "TX_SUBTRANSACTION",
                                "sqlstate": subtx_sqlstate,
                                "rollback_handler_action": next(iter(return_actions)),
                            },
                            body=span,
                            location=span[0].location,
                            metadata=(
                                {"transaction_depth_tracker": tracker_meta}
                                if tracker_meta is not None
                                else {}
                            ),
                        )
                        stmts[i : end_idx + 1] = [wrapper]
                        return True
                if block_contains_dml([st]):
                    dml_seen_before = True
                i += 1
            return False

        # Resolve final pending actions for COMMIT / ROLLBACK and caller-owned propagation.
        if ownership == "caller_owned":
            _wrap_cursor_subtx_rollbacks(procedure.body)
            for stmt in cls._walk_statements(procedure.body):
                if stmt.statement_type == StatementKind.TRANSACTION:
                    action = stmt.metadata.get("transaction_action")
                    if action in {"pending_commit", "pending_dynamic_commit"}:
                        stmt.metadata["transaction_action"] = "omit_caller_owned_commit"
                    elif action == "pending_rollback":
                        if stmt.metadata.get("branch_has_propagation"):
                            stmt.metadata["transaction_action"] = "omit_with_propagation"
                        else:
                            add_issue(
                                "ROLLBACK_WITHOUT_ERROR_PROPAGATION_IN_CURSOR_PROC",
                                str(stmt.attributes.get("source_sql") or "ROLLBACK"),
                                "ROLLBACK without THROW/RAISERROR in a REF CURSOR procedure cannot roll back the caller transaction in PostgreSQL without propagating an exception.",
                                stmt.location,
                            )
                            stmt.metadata["transaction_action"] = "incompatible"
                elif stmt.statement_type == StatementKind.EXCEPTION and stmt.attributes.get("handler_type") == "TRY_CATCH":
                    catch_body = stmt.attributes.get("catch_body", [])
                    had_catch_rollback = bool(stmt.metadata.get("catch_had_rollback")) or any(
                        child.statement_type == StatementKind.TRANSACTION
                        and child.metadata.get("transaction_action") == "omit_exception_rollback"
                        for child in cls._walk_statements(catch_body)
                    )
                    if had_catch_rollback and not block_ends_with_throw_or_raise(catch_body):
                        stmt.metadata["propagate_caller_rollback"] = True
            if issues:
                ownership = "incompatible"
        elif ownership == "procedure_managed":
            for stmt in cls._walk_statements(procedure.body):
                if stmt.statement_type == StatementKind.TRANSACTION:
                    action = stmt.metadata.get("transaction_action")
                    if action == "pending_commit":
                        stmt.metadata["transaction_action"] = "commit"
                    elif action == "pending_dynamic_commit":
                        stmt.metadata["transaction_action"] = "dynamic_commit"
                    elif action == "pending_rollback":
                        stmt.metadata["transaction_action"] = "rollback"

        return {
            "ownership": ownership,
            "procedure_type": procedure_type,
            "has_transactions": has_transactions,
            "has_result_cursors": has_result_cursors,
            "result_cursor_count": result_cursor_count,
            "has_output_parameters": has_output_parameters,
            "max_transaction_depth": state["max_depth"],
            "has_nested_transactions": state["nested"],
            "has_savepoints": bool(state["savepoints"]),
            "savepoints": state["savepoints"],
            "issues": issues,
        }, [*issues, *semantic_warnings]

    @classmethod
    def _resolve_savepoints(
        cls,
        statements: list[Statement],
        *,
        tx_action_of,
        sqlstate_prefix: str,
        reason_code: str,
        add_issue,
    ) -> None:
        """Analyze SAVE/ROLLBACK savepoint spans and wrap valid ones as TX_SUBTRANSACTION."""
        prefix = re.sub(r"[^0-9A-Z]", "", (sqlstate_prefix or "PS").upper())
        if len(prefix) < 2 or prefix.startswith("00"):
            prefix = "PS"
        prefix = prefix[:2]
        seq = [1]

        def alloc_sqlstate() -> str:
            code = f"{prefix}{seq[0]:03d}"
            seq[0] += 1
            return code

        def is_ignorable(stmt: Statement) -> bool:
            if stmt.statement_type == StatementKind.DECLARE:
                return True
            if stmt.metadata.get("skip_generation"):
                return True
            if stmt.statement_type == StatementKind.TRANSACTION:
                return stmt.metadata.get("transaction_action") in {
                    "omit_unused_savepoint",
                    "begin_savepoint_subtx",
                }
            if stmt.statement_type == StatementKind.BLOCK:
                return all(is_ignorable(child) for child in stmt.body)
            return False

        def is_pure_rollback_container(stmt: Statement) -> bool:
            if stmt.statement_type == StatementKind.TRANSACTION:
                action, name, _ = tx_action_of(stmt)
                return (
                    (action == "ROLLBACK" and bool(name))
                    or stmt.metadata.get("transaction_action") == "raise_savepoint_rollback"
                )
            if stmt.statement_type == StatementKind.IF:
                has_rb = False
                for branch in (stmt.body, stmt.else_body):
                    for child in branch:
                        if is_pure_rollback_container(child):
                            has_rb = True
                        elif not is_ignorable(child):
                            return False
                return has_rb
            if stmt.statement_type == StatementKind.BLOCK:
                return bool(stmt.body) and all(
                    is_pure_rollback_container(child) or is_ignorable(child)
                    for child in stmt.body
                ) and any(is_pure_rollback_container(child) for child in stmt.body)
            return False

        def collect_branch_rollbacks(stmt: Statement) -> list[tuple[Statement, str, bool]]:
            """Collect unresolved named ROLLBACKs reachable in BLOCK/IF without crossing LOOP/TRY."""
            found: list[tuple[Statement, str, bool]] = []
            if stmt.statement_type == StatementKind.TRANSACTION:
                if not stmt.metadata.get("transaction_action"):
                    action, name, _ = tx_action_of(stmt)
                    if action == "ROLLBACK" and name:
                        found.append((stmt, name, False))
                return found
            if stmt.statement_type in {StatementKind.BLOCK, StatementKind.IF}:
                branches = (
                    (stmt.body,)
                    if stmt.statement_type == StatementKind.BLOCK
                    else (stmt.body, stmt.else_body)
                )
                for branch in branches:
                    for b_idx, child in enumerate(branch):
                        child_hits = collect_branch_rollbacks(child)
                        if not child_hits:
                            continue
                        tail = branch[b_idx + 1 :]
                        trailing_work = any(not is_ignorable(item) for item in tail)
                        for rb_stmt, rb_name, bad_trail in child_hits:
                            found.append((rb_stmt, rb_name, bad_trail or trailing_work))
            return found

        def flag_unresolved_cross_boundary(items: list[Statement], boundary_label: str) -> None:
            for item in cls._walk_statements(items):
                if item.statement_type == StatementKind.TRANSACTION and not item.metadata.get("transaction_action"):
                    action, name, _ = tx_action_of(item)
                    if action == "ROLLBACK" and name:
                        add_issue(
                            reason_code,
                            str(item.attributes.get("source_sql") or f"ROLLBACK TRANSACTION {name}"),
                            f"ROLLBACK TRANSACTION {name} crosses a {boundary_label} boundary and cannot map cleanly to a PL/pgSQL BEGIN ... EXCEPTION subtransaction.",
                            item.location,
                        )
                        item.metadata["transaction_action"] = "incompatible"

        def resolve_block(stmts: list[Statement], outer_keys: set[str]) -> None:
            active: dict[str, dict] = {}
            finished: list[dict] = []

            def finalize_entry(entry: dict) -> None:
                if not entry["rollbacks"]:
                    entry["save_stmt"].metadata["transaction_action"] = "omit_unused_savepoint"
                    entry["save_stmt"].metadata["savepoint_name"] = entry["name"]
                else:
                    finished.append(entry)

            for idx, stmt in enumerate(stmts):
                visible_keys = outer_keys | set(active.keys())
                if stmt.statement_type == StatementKind.BLOCK:
                    resolve_block(stmt.body, visible_keys)
                elif stmt.statement_type == StatementKind.IF:
                    resolve_block(stmt.body, visible_keys)
                    resolve_block(stmt.else_body, visible_keys)
                elif stmt.statement_type == StatementKind.LOOP:
                    resolve_block(stmt.body, set())
                    flag_unresolved_cross_boundary(stmt.body, "loop")
                elif (
                    stmt.statement_type == StatementKind.EXCEPTION
                    and stmt.attributes.get("handler_type") == "TRY_CATCH"
                ):
                    resolve_block(stmt.body, set())
                    catch_body = stmt.attributes.get("catch_body", [])
                    resolve_block(catch_body, set())
                    flag_unresolved_cross_boundary(stmt.body, "TRY/CATCH")
                    flag_unresolved_cross_boundary(catch_body, "TRY/CATCH")

                if stmt.statement_type == StatementKind.TRANSACTION:
                    action, name, _ = tx_action_of(stmt)
                    if action == "SAVEPOINT":
                        if not name:
                            add_issue(
                                reason_code,
                                str(stmt.attributes.get("source_sql") or "SAVE TRANSACTION"),
                                "Savepoint statement requires an explicit savepoint identifier.",
                                stmt.location,
                            )
                            stmt.metadata["transaction_action"] = "incompatible"
                            continue
                        key = name.casefold()
                        if key in active:
                            finalize_entry(active.pop(key))
                        active[key] = {
                            "name": name,
                            "save_idx": idx,
                            "save_stmt": stmt,
                            "sqlstate": alloc_sqlstate(),
                            "rollbacks": [],
                        }
                        continue

                hits = collect_branch_rollbacks(stmt)
                for rb_stmt, rb_name, bad_trail in hits:
                    key = rb_name.casefold()
                    if key not in active:
                        if key in outer_keys and stmt.statement_type != StatementKind.EXCEPTION:
                            # Defined in an enclosing BLOCK/IF scope; keep unresolved so outer block matches it.
                            if bad_trail:
                                add_issue(
                                    reason_code,
                                    str(rb_stmt.attributes.get("source_sql") or f"ROLLBACK TRANSACTION {rb_name}"),
                                    f"Conditional branch contains statements after ROLLBACK TRANSACTION {rb_name} that would be skipped by a PL/pgSQL subtransaction raise.",
                                    rb_stmt.location,
                                )
                                rb_stmt.metadata["transaction_action"] = "incompatible"
                            continue
                        add_issue(
                            reason_code,
                            str(rb_stmt.attributes.get("source_sql") or f"ROLLBACK TRANSACTION {rb_name}"),
                            f"ROLLBACK TRANSACTION {rb_name} has no matching preceding SAVE TRANSACTION in the same lexical scope.",
                            rb_stmt.location,
                        )
                        rb_stmt.metadata["transaction_action"] = "incompatible"
                        continue
                    if bad_trail:
                        add_issue(
                            reason_code,
                            str(rb_stmt.attributes.get("source_sql") or f"ROLLBACK TRANSACTION {rb_name}"),
                            f"Conditional branch contains statements after ROLLBACK TRANSACTION {rb_name} that would be skipped by a PL/pgSQL subtransaction raise.",
                            rb_stmt.location,
                        )
                        rb_stmt.metadata["transaction_action"] = "incompatible"
                        continue
                    entry = active[key]
                    is_uncond = stmt is rb_stmt
                    entry["rollbacks"].append((idx, is_uncond, rb_stmt))
                    if is_uncond:
                        inner_keys = [
                            k
                            for k, other in active.items()
                            if other["save_idx"] > entry["save_idx"]
                        ]
                        for k in inner_keys:
                            finalize_entry(active.pop(k))

            for key in list(active.keys()):
                finalize_entry(active.pop(key))

            if not finished:
                return

            segments: list[dict] = []
            for entry in finished:
                rollbacks = entry["rollbacks"]
                invalid_repeat = any(
                    not is_uncond for _, is_uncond, _ in rollbacks[:-1]
                )
                if invalid_repeat:
                    add_issue(
                        reason_code,
                        str(entry["save_stmt"].attributes.get("source_sql") or f"SAVE TRANSACTION {entry['name']}"),
                        f"Conditional repeated rollback to savepoint {entry['name']} cannot preserve prior partial work across segments in PL/pgSQL.",
                        entry["save_stmt"].location,
                    )
                    entry["save_stmt"].metadata["transaction_action"] = "incompatible"
                    for _, _, rb_stmt in rollbacks:
                        rb_stmt.metadata["transaction_action"] = "incompatible"
                    continue

                entry["save_stmt"].metadata["transaction_action"] = "begin_savepoint_subtx"
                entry["save_stmt"].metadata["savepoint_name"] = entry["name"]
                entry["save_stmt"].metadata["savepoint_sqlstate"] = entry["sqlstate"]
                for rb_num, (rb_idx, is_uncond, rb_stmt) in enumerate(rollbacks):
                    rb_stmt.metadata["transaction_action"] = "raise_savepoint_rollback"
                    rb_stmt.metadata["savepoint_name"] = entry["name"]
                    rb_stmt.metadata["savepoint_sqlstate"] = entry["sqlstate"]
                    seg_start = (
                        entry["save_idx"]
                        if rb_num == 0
                        else rollbacks[rb_num - 1][0] + 1
                    )
                    segments.append({
                        "name": entry["name"],
                        "sqlstate": entry["sqlstate"],
                        "start": seg_start,
                        "end": rb_idx,
                        "rollbacks": [(rb_idx, is_uncond, rb_stmt)],
                    })

            if not segments:
                return

            changed = True
            while changed:
                changed = False
                for outer in segments:
                    for inner in segments:
                        if outer is inner:
                            continue
                        if (
                            outer["start"] < inner["start"]
                            and inner["start"] <= outer["end"] < inner["end"]
                            and any(
                                inner["start"] <= rb_i <= inner["end"]
                                for rb_i, _, _ in outer["rollbacks"]
                            )
                        ):
                            outer["end"] = inner["end"]
                            changed = True

            for i, left in enumerate(segments):
                for right in segments[i + 1 :]:
                    l_s, l_e = left["start"], left["end"]
                    r_s, r_e = right["start"], right["end"]
                    if (l_s < r_s <= l_e < r_e) or (r_s < l_s <= r_e < l_e):
                        add_issue(
                            reason_code,
                            f"SAVE TRANSACTION {left['name']}",
                            f"Overlapping non-nested rollbacks between savepoints {left['name']} and {right['name']} cannot be mapped to PL/pgSQL subtransactions.",
                            stmts[l_s].location,
                        )
                        return

            for seg in segments:
                s, e = seg["start"], seg["end"]
                if any(
                    statement_produces_result_cursor(node)
                    for node in cls._walk_statements(stmts[s : e + 1])
                ):
                    add_issue(
                        reason_code,
                        f"SAVE TRANSACTION {seg['name']}",
                        f"Opening a REF CURSOR inside savepoint {seg['name']} subtransaction that may roll back is unsafe in PostgreSQL.",
                        stmts[s].location,
                    )
                    return
                for rb_idx, is_uncond, rb_stmt in seg["rollbacks"]:
                    if not is_uncond and any(
                        not (is_ignorable(post) or is_pure_rollback_container(post))
                        for post in stmts[rb_idx + 1 : e + 1]
                    ):
                        add_issue(
                            reason_code,
                            str(rb_stmt.attributes.get("source_sql") or f"ROLLBACK TRANSACTION {seg['name']}"),
                            f"Statements follow conditional ROLLBACK TRANSACTION {seg['name']} inside an enclosing savepoint span and would be bypassed in PL/pgSQL.",
                            rb_stmt.location,
                        )
                        return

            segments_sorted = sorted(
                segments, key=lambda item: (item["start"], -item["end"])
            )

            def build_wrapped(lo: int, hi: int, pool: list[dict]) -> list[Statement]:
                top = [
                    seg
                    for seg in pool
                    if seg["start"] >= lo
                    and seg["end"] <= hi
                    and not any(
                        other is not seg
                        and other["start"] >= lo
                        and other["end"] <= hi
                        and other["start"] <= seg["start"]
                        and seg["end"] <= other["end"]
                        for other in pool
                    )
                ]
                out: list[Statement] = []
                cursor = lo
                for seg in top:
                    if cursor < seg["start"]:
                        out.extend(stmts[cursor : seg["start"]])
                    children_pool = [
                        other
                        for other in pool
                        if other is not seg
                        and seg["start"] <= other["start"]
                        and other["end"] <= seg["end"]
                    ]
                    wrapped_body = build_wrapped(seg["start"], seg["end"], children_pool)
                    out.append(
                        Statement(
                            statement_type=StatementKind.EXCEPTION,
                            attributes={
                                "handler_type": "TX_SUBTRANSACTION",
                                "sqlstate": seg["sqlstate"],
                                "savepoint_name": seg["name"],
                                "rollback_handler_action": "NULL",
                            },
                            body=wrapped_body,
                            location=wrapped_body[0].location if wrapped_body else None,
                        )
                    )
                    cursor = seg["end"] + 1
                if cursor <= hi:
                    out.extend(stmts[cursor : hi + 1])
                return out

            stmts[:] = build_wrapped(0, len(stmts) - 1, segments_sorted)

        resolve_block(statements, set())

    @classmethod
    def _count_result_cursors(cls, statements: list[Statement]) -> int:
        """Count statements that allocate/open REF CURSOR outputs."""
        dynamic_results: dict[str, set[bool]] = {}
        assign_pattern = re.compile(
            r"(?is)^\s*(?P<variable>[A-Za-z_][\w$]*)\s*:=\s*'(?P<query>(?:''|[^'])*)'\s*;?\s*$"
        )
        for statement in cls._walk_statements(statements):
            if statement.statement_type != StatementKind.ASSIGNMENT:
                continue
            sql = statement.metadata.get("postgres_sql")
            if isinstance(sql, str):
                m = assign_pattern.fullmatch(sql)
                if m:
                    q = m.group("query").replace("''", "'").lstrip()
                    is_row_query = bool(re.match(r"^(?:SELECT|WITH)\b", q, re.IGNORECASE))
                    dynamic_results.setdefault(m.group("variable").casefold(), set()).add(is_row_query)
        known_dynamic = {
            var: next(iter(vals)) for var, vals in dynamic_results.items() if len(vals) == 1
        }
        count = 0
        for statement in cls._walk_statements(statements):
            dyn_var = statement.attributes.get("dynamic_sql_variable")
            dyn_ctx = statement.attributes.get("dynamic_sql_context")
            dyn_rows = (
                dyn_ctx.get("query_returns_rows")
                if isinstance(dyn_ctx, dict) and isinstance(dyn_ctx.get("query_returns_rows"), bool)
                else known_dynamic.get(f"p_{str(dyn_var).lower()}")
                if isinstance(dyn_var, str)
                else None
            )
            if statement_produces_result_cursor(statement, dyn_rows):
                count += 1
        return count

    @classmethod
    def _walk_statements(cls, statements: list[Statement]):
        for statement in statements:
            yield statement
            yield from cls._walk_statements(statement.body)
            yield from cls._walk_statements(statement.else_body)
            yield from cls._walk_statements(statement.attributes.get("catch_body", []))

    @classmethod
    def _collect_executable_source_sql(cls, statements: list[Statement]) -> str:
        """Collect leaf statement SQL and branch conditions without container duplication."""
        chunks: list[str] = []

        def visit(items: list[Statement]) -> None:
            for statement in items:
                if statement.statement_type == StatementKind.IF:
                    condition = str(statement.attributes.get("condition") or "").strip()
                    if condition:
                        chunks.append(condition)
                    visit(statement.body)
                    visit(statement.else_body)
                elif statement.statement_type == StatementKind.LOOP:
                    condition = str(statement.attributes.get("condition") or "").strip()
                    if condition:
                        chunks.append(condition)
                    visit(statement.body)
                elif statement.statement_type == StatementKind.BLOCK and statement.body:
                    visit(statement.body)
                elif (
                    statement.statement_type == StatementKind.EXCEPTION
                    and statement.attributes.get("handler_type") == "TRY_CATCH"
                ):
                    visit(statement.body)
                    visit(statement.attributes.get("catch_body", []))
                else:
                    sql = str(
                        statement.original_sql
                        or statement.attributes.get("source_sql")
                        or ""
                    ).strip()
                    if sql:
                        chunks.append(sql)

        visit(statements)
        return "\n".join(chunks)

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
                if getattr(statement, "parser_rule", None) == "Raiseerror_statementContext":
                    requested.add("RAISERROR")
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
                reason = statement.metadata.get("sqlglot_fallback_reason", "")
                if "XACT_STATE" not in reason.upper():
                    warnings.append({
                        "code": "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                        "statement_type": statement.statement_type.value,
                        "reason": reason,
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
                attrs_without_catch = {
                    key: value
                    for key, value in statement.attributes.items()
                    if key != "catch_body"
                }
                warnings.extend(cls._find_raw_expressions(attrs_without_catch))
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
