"""Convert common statement nodes into PostgreSQL-target IR nodes."""

import re
from copy import deepcopy
from typing import Any

import sqlglot
from sqlglot import exp

from src.converters.mssql_to_postgres.function_handlers import (
    identifier_quoting_function,
)
from src.converters.mssql_to_postgres.expression_converter import MSSQLExpressionConverter
from src.converters.mssql_to_postgres.dynamic_sql import (
    bind_dynamic_sql_parameters,
    decode_tsql_string_literal,
    rewrite_temp_table_references_in_literals,
)
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    find_mapped_function_calls,
    rewrite_tsql_operators,
    transpile_tsql_expression_to_postgres,
    transpile_tsql_statement_to_postgres,
)
from src.converters.mssql_to_postgres.statement_handlers import (
    match_identity_mapping_rule,
)
from src.ir.enums import SelectIntent, StatementKind
from src.ir.statements import Statement, UnsupportedStatement


def build_variable_name_map(parameters, declarations) -> dict[str, str]:
    """Map MSSQL variables to PostgreSQL identifiers."""
    result = {}
    used_names = set()
    for item in [*parameters, *declarations]:
        if getattr(item, "metadata", {}).get("generated_by") == "postgres_generator":
            continue
        name = getattr(item, "name", "")
        source_name = name[1:] if name.startswith("@") else name
        if source_name:
            if getattr(item, "metadata", {}).get("declaration_kind") == "TABLE_VARIABLE":
                target_name = source_name.lower()
            else:
                target_name = f"p_{source_name.lower()}"
            base_name = target_name
            suffix = 2
            while target_name in used_names:
                target_name = f"{base_name}_{suffix}"
                suffix += 1
            used_names.add(target_name)
            result[source_name.casefold()] = target_name
    return result


def build_variable_type_map(parameters, declarations, variable_names) -> dict[str, str]:
    """Map translated procedure variables to their declared source SQL types."""
    result: dict[str, str] = {}
    for item in [*parameters, *declarations]:
        if getattr(item, "metadata", {}).get("generated_by") == "postgres_generator":
            continue
        if getattr(item, "metadata", {}).get("declaration_kind") == "TABLE_VARIABLE":
            continue
        name = getattr(item, "name", "")
        source_name = name[1:] if name.startswith("@") else name
        data_type = getattr(item, "data_type", "")
        target_name = variable_names.get(source_name.casefold())
        if target_name and data_type:
            result[target_name.casefold()] = data_type
    return result


class MSSQLStatementConverter:
    """Convert common statements and procedural output nodes."""

    def __init__(
        self,
        datatype_mappings: dict[str, str] | None = None,
        variable_names: dict[str, str] | None = None,
        syntax_mappings: dict[str, str] | None = None,
        function_mappings: dict[str, str] | None = None,
        function_handlers: dict[str, str] | None = None,
        function_handler_options: dict[str, dict[str, Any]] | None = None,
        output_mappings: dict[str, dict[str, str]] | None = None,
        operator_mappings: dict[str, str] | None = None,
        compound_assignment_mappings: dict[str, str] | None = None,
        syntax_metadata: dict[str, dict[str, Any]] | None = None,
        variable_types: dict[str, str] | None = None,
        json_document_variables: dict[str, str] | None = None,
        dynamic_sql_contexts: dict[str, dict[str, Any]] | None = None,
        identity_mapping_rules: dict[str, dict[str, Any]] | None = None,
        sequence_value_config: dict[str, Any] | None = None,
        tvp_sources: dict[str, str] | None = None,
    ):
        self.datatype_mappings = datatype_mappings or {}
        self.variable_names = variable_names or {}
        self.variable_types = {
            name.casefold(): data_type
            for name, data_type in (variable_types or {}).items()
        }
        self.json_document_variables = {
            name.casefold(): cache_name
            for name, cache_name in (json_document_variables or {}).items()
        }
        self.dynamic_sql_contexts = {
            name.casefold(): context
            for name, context in (dynamic_sql_contexts or {}).items()
        }
        self.identity_mapping_rules = identity_mapping_rules or {}
        self.sequence_value_config = sequence_value_config
        self.openxml_handles: dict[str, str] = {}
        self.consumed_openxml_handles: set[str] = set()
        self.tvp_sources = {
            name.casefold(): expr
            for name, expr in (tvp_sources or {}).items()
        }
        self.function_mappings = {
            key.strip().upper().removesuffix("()"): value
            for key, value in (function_mappings or {}).items()
        }
        self.function_handlers = {
            key.strip().upper(): value
            for key, value in (function_handlers or {}).items()
        }
        self.function_handler_options = deepcopy(function_handler_options or {})
        if "FORMAT" in self.function_handler_options:
            self.function_handler_options["FORMAT"].setdefault(
                "variable_types", self.variable_types
            )
        for handler in ("TRY_CONVERT", "TRY_CAST", "HASHBYTES"):
            if handler in self.function_handler_options:
                self.function_handler_options[handler].setdefault(
                    "variable_types", self.variable_types
                )
                self.function_handler_options[handler].setdefault(
                    "source_variable_types", self.variable_types
                )
        self.output_mappings = {
            key.strip().upper(): value
            for key, value in (output_mappings or {}).items()
        }
        self.operator_mappings = {
            source.strip().upper(): target
            for source, target in (operator_mappings or {}).items()
        }
        self.compound_assignment_mappings = {
            source.strip().upper(): target
            for source, target in (compound_assignment_mappings or {}).items()
        }
        self.applied_operator_mappings: list[dict[str, str]] = []
        self.syntax_mappings = {
            key.strip().upper(): value for key, value in (syntax_mappings or {}).items()
        }
        self.syntax_metadata = {
            key.strip().upper(): dict(value)
            for key, value in (syntax_metadata or {}).items()
            if isinstance(value, dict)
        }
        self.syntax_handlers = {
            key: metadata["handler_name"].strip()
            for key, metadata in self.syntax_metadata.items()
            if isinstance(metadata.get("handler_name"), str)
            and metadata["handler_name"].strip()
        }
        self.syntax_handler_options = {
            key: metadata["handler_options"]
            for key, metadata in self.syntax_metadata.items()
            if isinstance(metadata.get("handler_options"), dict)
        }
        self.expression_converter = MSSQLExpressionConverter(
            datatype_mappings,
            function_mappings,
            operator_mappings,
            function_handlers=self.function_handlers,
            expression_translator=self._translate_expression_with_handlers,
        )

    def _translate_expression_with_handlers(self, expression: str) -> str:
        """Run handler-bearing procedural expressions through SQLGlot."""
        return transpile_tsql_expression_to_postgres(
            self._map_operator_text(expression),
            variable_names=self.variable_names,
            function_handlers=self.function_handlers,
            datatype_mappings=self.datatype_mappings,
            function_handler_options=self.function_handler_options,
            function_mappings=self.function_mappings,
            variable_types=self.variable_types,
            syntax_handlers=self.syntax_handlers,
            syntax_handler_options=self.syntax_handler_options,
            json_document_variables=self.json_document_variables,
            sequence_value_config=self.sequence_value_config,
            tvp_sources=self.tvp_sources,
            openxml_handles=dict(self.openxml_handles),
        )

    def convert(self, node: Statement) -> Statement:
        """Translate supported SQL fragments and convert nested IR expressions."""
        converted = deepcopy(node)
        if isinstance(converted, UnsupportedStatement):
            converted.attributes = deepcopy(node.attributes)
            source_sql = node.original_sql or node.attributes.get("source_sql")
            if self._map_throw_statement(node, converted) or self._map_raiserror_statement(node, converted):
                pass
            elif source_sql:
                try:
                    postgres_sql = transpile_tsql_statement_to_postgres(
                        self._map_operator_text(source_sql),
                        variable_names=self.variable_names,
                        function_mappings=self.function_mappings,
                        variable_types=self.variable_types,
                        function_handlers=self.function_handlers,
                        datatype_mappings=self.datatype_mappings,
                        function_handler_options=self.function_handler_options,
                        syntax_handlers=self.syntax_handlers,
                        syntax_handler_options=self.syntax_handler_options,
                        json_document_variables=self.json_document_variables,
                        tvp_sources=self.tvp_sources,
                    )
                except SQLFragmentTranslationError as exc:
                    converted.metadata = {
                        **converted.metadata,
                        "conversion_status": "unsupported",
                        "sqlglot_fallback_reason": str(exc),
                    }
                else:
                    converted.metadata = {
                        **converted.metadata,
                        "conversion_status": "mapped_by_sqlglot",
                        "postgres_sql": postgres_sql,
                    }
            else:
                converted.metadata = {
                    **converted.metadata,
                    "conversion_status": "unsupported",
                }
        else:
            if node.metadata.get("omitted_tx_metadata_comment"):
                converted.attributes = deepcopy(node.attributes)
                converted.metadata = {
                    **converted.metadata,
                    "conversion_status": "mapped_by_transaction_metadata_handler",
                    "postgres_sql": "",
                }
                return converted
            if node.metadata.get("skip_sqlglot_for_folded_catch_select"):
                converted.attributes = deepcopy(node.attributes)
                converted.body = [self.convert(item) for item in node.body]
                converted.else_body = [self.convert(item) for item in node.else_body]
                return converted
            mapped_output = self._map_output_statement(node, converted)
            if not mapped_output:
                is_dynamic_sql = (
                    node.statement_type == StatementKind.INSERT
                    and (
                        isinstance(node.attributes.get("dynamic_sql_exec"), dict)
                        or isinstance(node.attributes.get("exec_call"), dict)
                    )
                ) or (
                    node.statement_type == StatementKind.DYNAMIC_SQL
                    and (node.attributes.get("dynamic_sql_variable")
                         or isinstance(node.attributes.get("call"), dict))
                )
                if is_dynamic_sql:
                    converted.attributes = deepcopy(node.attributes)
                    variable = converted.attributes.get("dynamic_sql_variable")
                    context = self.dynamic_sql_contexts.get(
                        str(variable).casefold()
                    ) if variable else None
                    if context:
                        converted.attributes["dynamic_sql_context"] = context
                    translated = True
                else:
                    mapped_compound_assignment = self._map_compound_assignment(
                        node, converted
                    )
                    if mapped_compound_assignment:
                        converted.attributes = deepcopy(node.attributes)
                        translated = True
                    else:
                        mapped_assignment = self._map_variable_assignment(
                            node, converted
                        )
                        if mapped_assignment:
                            converted.attributes = deepcopy(node.attributes)
                            translated = True
                        else:
                            mapped_set_option = self._map_set_option(node, converted)
                            if mapped_set_option:
                                converted.attributes = deepcopy(node.attributes)
                                translated = True
                            else:
                                mapped_xml_doc_call = self._map_openxml_document_call(
                                    node, converted
                                )
                                if mapped_xml_doc_call:
                                    converted.attributes = deepcopy(node.attributes)
                                    translated = True
                                else:
                                    translated = self._translate_embedded_sql(node, converted)
                if translated:
                    # SQLGlot's complete statement is authoritative on this path.
                    # Keep source attributes for IR structure/intention, but don't
                    # run a second syntax rewrite over expressions SQLGlot handled.
                    dynamic_context = converted.attributes.get(
                        "dynamic_sql_context"
                    )
                    converted.attributes = deepcopy(node.attributes)
                    if dynamic_context is not None:
                        converted.attributes["dynamic_sql_context"] = dynamic_context
                else:
                    # SQLGlot failed or this is procedural IR, so prepare the
                    # structured expressions for the Python generator fallback.
                    try:
                        converted.attributes = {
                            key: self._convert_attribute(value)
                            for key, value in node.attributes.items()
                        }
                        if node.statement_type in {StatementKind.IF, StatementKind.LOOP}:
                            condition = node.attributes.get("condition")
                            if isinstance(condition, str) and condition.strip():
                                try:
                                    converted.attributes["condition"] = (
                                        self._translate_expression_with_handlers(condition)
                                    )
                                except SQLFragmentTranslationError:
                                    # Keep the existing expression-converter result
                                    # if SQLGlot cannot safely parse this condition.
                                    pass
                    except SQLFragmentTranslationError as exc:
                        converted.attributes = deepcopy(node.attributes)
                        converted.metadata = {
                            **converted.metadata,
                            "conversion_status": "unsupported",
                            "semantic_function_translation_failed": True,
                            "sqlglot_fallback_reason": str(exc),
                        }
        converted.body = [self.convert(item) for item in node.body]
        converted.else_body = [self.convert(item) for item in node.else_body]
        return converted

    def _translate_scalar_fragment(self, fragment: str, converted: Statement) -> str | None:
        """Translate a single scalar T-SQL expression fragment via SELECT wrapper."""
        try:
            translated_query = transpile_tsql_statement_to_postgres(
                f"SELECT {fragment}",
                "select",
                variable_names=self.variable_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
                syntax_handlers=self.syntax_handlers,
                syntax_handler_options=self.syntax_handler_options,
                json_document_variables=self.json_document_variables,
                openxml_handles=dict(self.openxml_handles),
            )
        except SQLFragmentTranslationError as exc:
            converted.metadata = {
                **converted.metadata,
                "conversion_status": "unsupported",
                "sqlglot_fallback_reason": str(exc),
            }
            return None

        match = re.fullmatch(
            r"\s*SELECT\s+(.+?)\s*;?\s*",
            translated_query,
            re.IGNORECASE | re.DOTALL,
        )
        return match.group(1).strip() if match else None

    def _map_throw_statement(
        self, source: Statement, converted: Statement
    ) -> bool:
        """Translate SQL Server THROW using its database mapping metadata."""
        if getattr(source, "parser_rule", None) != "Throw_statementContext":
            return False

        rule = self.syntax_metadata.get("THROW", {})
        options = rule.get("handler_options", {})
        handler_name = rule.get("handler_name")
        if (
            not isinstance(handler_name, str)
            or handler_name.casefold() != "throw_handler"
            or self.syntax_mappings.get("THROW")
            != "RAISE EXCEPTION USING MESSAGE / RAISE"
            or not isinstance(options, dict)
            or options.get("new_error_target") != "RAISE EXCEPTION USING MESSAGE"
            or options.get("rethrow_target") != "RAISE"
            or options.get("message_only") is not True
        ):
            return False

        if source.attributes.get("throw_is_rethrow"):
            postgres_sql = "RAISE"
        else:
            message = source.attributes.get("throw_message")
            if not isinstance(message, str) or not message.strip():
                return False
            translated = self._translate_scalar_fragment(message, converted)
            if translated is None:
                return converted.metadata.get("conversion_status") == "unsupported"
            postgres_sql = f"{options['new_error_target']} = {translated}"

        converted.metadata = {
            **converted.metadata,
            "conversion_status": "mapped_by_database_handler",
            "postgres_sql": postgres_sql,
        }
        return True

    def _map_raiserror_statement(
        self, source: Statement, converted: Statement
    ) -> bool:
        """Translate SQL Server RAISERROR using its database mapping metadata."""
        if getattr(source, "parser_rule", None) != "Raiseerror_statementContext":
            return False

        rule = self.syntax_metadata.get("RAISERROR", {})
        options = rule.get("handler_options", {})
        handler_name = rule.get("handler_name")
        if (
            not isinstance(handler_name, str)
            or handler_name.casefold() != "raiserror_handler"
            or not isinstance(options, dict)
        ):
            return False

        exception_target = options.get("exception_target")
        notice_target = options.get("notice_target")
        placeholder = options.get("message_placeholder")
        spec_pattern = options.get("printf_specifier_pattern")
        if (
            not isinstance(exception_target, str)
            or not isinstance(notice_target, str)
            or not isinstance(placeholder, str)
            or not isinstance(spec_pattern, str)
        ):
            return False

        attrs = source.attributes
        if attrs.get("raiserror_is_legacy") or attrs.get("raiserror_is_msg_id"):
            return False
        unsupported_with = {
            str(item).upper() for item in options.get("unsupported_with_options", [])
        }
        if any(str(opt).upper() in unsupported_with for opt in attrs.get("raiserror_with_options", [])):
            return False

        severity_raw = str(attrs.get("raiserror_severity") or "").strip()
        unavailable_severity = bool(source.metadata.get("raiserror_unavailable_severity")) or bool(
            re.fullmatch(r"(?:ERROR_SEVERITY|ERROR_STATE)\s*\(\s*\)", severity_raw, re.IGNORECASE)
        )
        notice_max = int(options.get("notice_max_severity", 10))
        exc_min = int(options.get("exception_min_severity", 11))
        exc_max = int(options.get("exception_max_severity", 18))
        dynamic_severity_expr: str | None = None
        if unavailable_severity:
            target_cmd = exception_target.strip()
            raises_exception = True
        elif re.fullmatch(r"\d+", severity_raw):
            severity = int(severity_raw)
            if severity <= notice_max:
                target_cmd = notice_target.strip()
                raises_exception = False
            elif exc_min <= severity <= exc_max:
                target_cmd = exception_target.strip()
                raises_exception = True
            else:
                return False
        else:
            if not severity_raw:
                return False
            dynamic_severity_expr = self._translate_scalar_fragment(severity_raw, converted)
            if dynamic_severity_expr is None:
                return converted.metadata.get("conversion_status") == "unsupported"
            target_cmd = exception_target.strip()
            raises_exception = True

        raw_args = attrs.get("raiserror_args", [])
        arg_unavailable_map = source.metadata.get("raiserror_arg_unavailable_map") or {}
        catch_error_number_in_args = bool(source.metadata.get("raiserror_catch_error_number"))
        used_sqlstate_for_error_number = False
        translated_args: list[str] = []
        for idx, arg in enumerate(raw_args):
            arg_text = str(arg).strip()
            if idx in arg_unavailable_map or re.fullmatch(
                r"(?:ERROR_SEVERITY|ERROR_STATE)\s*\(\s*\)", arg_text, re.IGNORECASE
            ):
                translated_args.append("'UNSUPPORTED_IN_POSTGRESQL'")
                continue
            if catch_error_number_in_args and re.fullmatch(
                r"ERROR_NUMBER\s*\(\s*\)", arg_text, re.IGNORECASE
            ):
                translated_args.append("SQLSTATE")
                used_sqlstate_for_error_number = True
                continue
            translated_arg = self._translate_scalar_fragment(arg_text, converted)
            if translated_arg is None:
                return converted.metadata.get("conversion_status") == "unsupported"
            translated_args.append(translated_arg)

        msg = str(attrs.get("raiserror_message") or "").strip()
        if not msg:
            return False
        if msg.upper().startswith("N'") and msg.endswith("'"):
            msg_body = msg[2:-1].replace("''", "'")
            is_literal = True
        elif msg.startswith("'") and msg.endswith("'"):
            msg_body = msg[1:-1].replace("''", "'")
            is_literal = True
        else:
            msg_body = ""
            is_literal = False

        if is_literal:
            placeholder_count = 0
            combined = re.compile(rf"%%|{spec_pattern}|%")

            def _replace_token(match_obj: re.Match[str]) -> str:
                nonlocal placeholder_count
                token = match_obj.group(0)
                if token == "%%":
                    return "%%"
                if token == "%":
                    return "%%"
                placeholder_count += 1
                return placeholder

            pg_format = combined.sub(_replace_token, msg_body)
            if placeholder_count != len(translated_args):
                return False
            escaped_format = pg_format.replace("'", "''")
            payload = (
                f"'{escaped_format}', {', '.join(translated_args)}"
                if translated_args
                else f"'{escaped_format}'"
            )
        else:
            if translated_args:
                return False
            translated_msg = self._translate_scalar_fragment(msg, converted)
            if translated_msg is None:
                return converted.metadata.get("conversion_status") == "unsupported"
            payload = f"'{placeholder}', {translated_msg}"

        if dynamic_severity_expr is not None:
            postgres_sql = (
                f"IF ({dynamic_severity_expr}) IS NULL "
                f"OR (({dynamic_severity_expr}) BETWEEN {exc_min} AND {exc_max}) THEN\n"
                f"    {exception_target.strip()} {payload};\n"
                f"ELSE\n"
                f"    {notice_target.strip()} {payload};\n"
                f"END IF"
            )
        else:
            postgres_sql = f"{target_cmd} {payload}"

        diagnostic_notes: list[str] = []
        if unavailable_severity:
            diagnostic_notes.append(
                "ERROR_SEVERITY() has no PostgreSQL equivalent; defaulting to RAISE EXCEPTION"
            )
        if used_sqlstate_for_error_number:
            diagnostic_notes.append(
                "using PostgreSQL SQLSTATE because integer ERROR_NUMBER() has no exact equivalent"
            )
        converted.metadata = {
            **converted.metadata,
            "conversion_status": "mapped_by_database_handler",
            "postgres_sql": postgres_sql,
            "raiserror_raises_exception": raises_exception,
            "raiserror_dynamic_severity": dynamic_severity_expr is not None,
            **(
                {"raiserror_diagnostic_comment": "-- Note: " + "; ".join(diagnostic_notes) + "."}
                if diagnostic_notes
                else {}
            ),
        }
        return True

    def _map_output_statement(self, source: Statement, converted: Statement) -> bool:
        if source.statement_type != StatementKind.OUTPUT:
            return False

        output_kind = str(source.attributes.get("output_kind", "")).upper()
        mapping = self.output_mappings.get(output_kind)
        converted.attributes = deepcopy(source.attributes)
        if mapping is None:
            converted.metadata = {
                **converted.metadata,
                "output_mapping_missing": True,
            }
            return True

        message = str(source.attributes.get("message", "")).strip()
        try:
            postgres_select = transpile_tsql_statement_to_postgres(
                f"SELECT {self._map_operator_text(message)}",
                "select",
                variable_names=self.variable_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
                json_document_variables=self.json_document_variables,
            )
        except SQLFragmentTranslationError as exc:
            converted.metadata = {
                **converted.metadata,
                "output_translation_error": str(exc),
                "output_mapping": mapping,
            }
            return True

        select_match = re.match(r"(?is)^\s*SELECT\s+(.*)$", postgres_select)
        if select_match is None:
            converted.metadata = {
                **converted.metadata,
                "output_translation_error": (
                    "Could not extract the translated PRINT expression."
                ),
                "output_mapping": mapping,
            }
            return True
        converted.attributes["postgres_message"] = select_match.group(1).strip()
        converted.metadata = {
            **converted.metadata,
            "output_mapping": mapping,
        }
        return True

    def _map_compound_assignment(
        self, source: Statement, converted: Statement
    ) -> bool:
        if source.statement_type != StatementKind.ASSIGNMENT:
            return False
        source_sql = source.attributes.get("source_sql") or source.original_sql or ""
        match = re.fullmatch(
            r"\s*SET\s+@?(?P<variable>[A-Za-z_][\w$]*)\s*"
            r"(?P<operator>[!<>=~^&#|+*/%-]+)\s*(?P<value>.+?)\s*;?\s*",
            source_sql,
            re.IGNORECASE | re.DOTALL,
        )
        if match is None:
            return False

        source_operator = match.group("operator").upper()
        if source_operator == "=" or not source_operator.endswith("="):
            return False
        target_template = self.compound_assignment_mappings.get(source_operator)
        if target_template is None:
            return False

        target_match = re.fullmatch(
            r"\s*x\s*:=\s*x\s*(?P<operator>[!<>=~^&#|+*/%-]+)\s*value\s*",
            target_template,
            re.IGNORECASE,
        )
        if target_match is None:
            raise ValueError(
                f"Invalid database compound-assignment mapping for "
                f"{source_operator!r}: {target_template!r}."
            )

        source_variable = match.group("variable")
        target_variable = self.variable_names.get(source_variable.casefold())
        if target_variable is None:
            raise ValueError(
                f"MSSQL variable @{source_variable} is not declared as a procedure "
                "parameter or local variable in the IR."
            )

        dynamic_context = self.dynamic_sql_contexts.get(source_variable.casefold())
        target_operator = target_match.group("operator")
        value_expression = match.group("value")
        if dynamic_context and source_operator == "+=":
            # T-SQL uses + for string concatenation; PostgreSQL uses ||.
            target_operator = "||"
            fragment = decode_tsql_string_literal(value_expression)
            if fragment is not None:
                fragment = self._bind_dynamic_fragment(fragment, dynamic_context)
                value_expression = "'" + fragment.replace("'", "''") + "'"

        try:
            postgres_select = transpile_tsql_statement_to_postgres(
                f"SELECT {self._map_operator_text(value_expression)}",
                "select",
                variable_names=self.variable_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
                json_document_variables=self.json_document_variables,
            )
        except SQLFragmentTranslationError as exc:
            raise ValueError(
                f"Could not translate the right-hand expression of "
                f"compound assignment {source_operator!r}: {exc}"
            ) from exc

        select_match = re.match(r"(?is)^\s*SELECT\s+(.*)$", postgres_select)
        if select_match is None:
            raise ValueError(
                "Could not extract the translated compound-assignment expression."
            )

        converted.metadata = {
            **converted.metadata,
            "postgres_sql": (
                f"{target_variable} := {target_variable} "
                f"{target_operator} {select_match.group(1).strip()}"
            ),
        }
        applied_mapping = {
            "source": source_operator,
            "target": target_template,
        }
        if applied_mapping not in self.applied_operator_mappings:
            self.applied_operator_mappings.append(applied_mapping)
        return True

    def _map_variable_assignment(
        self, source: Statement, converted: Statement
    ) -> bool:
        """Translate a simple SET assignment's RHS as an expression, not a statement."""
        if source.statement_type != StatementKind.ASSIGNMENT:
            return False

        if isinstance(source.attributes.get("json_subquery"), Statement):
            # The generator has a dedicated renderer for SET ... = (SELECT ... FOR JSON).
            return True

        source_sql = source.attributes.get("source_sql") or source.original_sql or ""
        match = re.fullmatch(
            r"\s*SET\s+@?(?P<variable>[A-Za-z_][\w$]*)\s*=\s*"
            r"(?P<value>.+?)\s*;?\s*",
            source_sql,
            re.IGNORECASE | re.DOTALL,
        )
        if match is None:
            return False

        source_variable = match.group("variable")
        target_variable = self.variable_names.get(source_variable.casefold())
        if target_variable is None and source_variable.casefold() in {
            name.casefold() for name in self.variable_names.values()
        }:
            target_variable = source_variable
        if target_variable is None:
            raise ValueError(
                f"MSSQL variable @{source_variable} is not declared as a procedure "
                "parameter or local variable in the IR."
            )

        if match_identity_mapping_rule(
            match.group("value"), self.identity_mapping_rules
        ):
            # These identity expressions need the preceding INSERT and its
            # table metadata, so the procedure-level identity rewrite handles
            # them after all statements have been converted.
            converted.metadata = {
                **converted.metadata,
                "conversion_status": "pending_identity_assignment_rewrite",
            }
            return True

        dynamic_context = self.dynamic_sql_contexts.get(source_variable.casefold())
        if dynamic_context:
            variable_ref = rf"@?{re.escape(source_variable)}"
            literal = r"N?'(?:''|[^'])*'"
            append_match = re.fullmatch(
                rf"\s*(?:(?P<literal>{literal})\s*\+\s*{variable_ref}|"
                rf"{variable_ref}\s*\+\s*(?P<append>{literal}))\s*",
                match.group("value"),
                re.IGNORECASE | re.DOTALL,
            )
            if append_match:
                prefix = append_match.group("literal")
                suffix = append_match.group("append")
                source_literal = prefix or suffix
                fragment = decode_tsql_string_literal(source_literal)
                if fragment is not None:
                    fragment = self._bind_dynamic_fragment(fragment, dynamic_context)
                    translated_literal = "'" + fragment.replace("'", "''") + "'"
                    value = (
                        f"{translated_literal} || {target_variable}"
                        if prefix
                        else f"{target_variable} || {translated_literal}"
                    )
                    converted.metadata = {
                        **converted.metadata,
                        "postgres_sql": f"{target_variable} := {value}",
                    }
                    return True
        dynamic_sql = self._translate_dynamic_sql_literal(
            match.group("value"), dynamic_context
        ) if dynamic_context else None
        if dynamic_sql is not None:
            value = "'" + dynamic_sql.replace("'", "''") + "'"
        else:
            try:
                value = self._translate_expression_with_handlers(
                    rewrite_temp_table_references_in_literals(match.group("value"))
                    if dynamic_context
                    else match.group("value")
                )
            except SQLFragmentTranslationError:
                return False
        if dynamic_context:
            value = self._map_dynamic_identifiers(
                value, dynamic_context.get("source_column_mapping", {})
            )
        if dynamic_context and dynamic_sql is not None:
            dynamic_context["query_translated"] = True
        converted.metadata = {
            **converted.metadata,
            "postgres_sql": f"{target_variable} := {value}",
        }
        return True

    @staticmethod
    def _bind_dynamic_fragment(fragment: str, context: dict[str, Any]) -> str:
        parameters = context.get("parameters", [])
        if not parameters:
            parameters = [
                {"name": name, "output": False}
                for name in context.get("parameter_names", [])
            ]
        return bind_dynamic_sql_parameters(fragment, parameters)

    def _translate_dynamic_sql_literal(
        self, value: str, context: dict[str, Any]
    ) -> str | None:
        """Translate a literal sp_executesql query and bind its declared parameters."""
        source_query = decode_tsql_string_literal(value)
        if source_query is None:
            return None
        parameters = context.get("parameters", [])
        if not parameters:
            parameters = [
                {"name": name, "output": False}
                for name in context.get("parameter_names", [])
            ]
        input_parameters = [
            item for item in parameters if not item.get("output")
        ]
        output_parameters = [
            item for item in parameters if item.get("output")
        ]
        if len(output_parameters) == 1:
            output_name = str(output_parameters[0]["name"])
            assignment = re.match(
                rf"(?is)^\s*SELECT\s+@{re.escape(output_name)}\s*=\s*(?P<query>[\s\S]+?)\s*;?\s*$",
                source_query,
            )
            if assignment:
                source_query = "SELECT " + assignment.group("query").strip().rstrip(";")
                context["assigned_output_parameter"] = output_name
        marker_prefix = "__sp_dyn_bind_"
        while marker_prefix.casefold() in source_query.casefold():
            marker_prefix += "x"
        local_names = dict(self.variable_names)
        markers = {}
        for index, parameter in enumerate(input_parameters, 1):
            name = str(parameter["name"])
            marker = f"{marker_prefix}{index}__"
            local_names[name.casefold()] = marker
            markers[marker] = f"${index}"
        try:
            source_to_target = {}
            source_ast = sqlglot.parse_one(source_query, read="tsql")
            context["query_returns_rows"] = isinstance(
                source_ast, exp.Select
            ) or bool(source_ast.args.get("returning"))
            target_columns = context.get("result_columns", [])
            if target_columns:
                if isinstance(source_ast, exp.Select) and len(source_ast.expressions) == len(target_columns):
                    for projection, target_column in zip(source_ast.expressions, target_columns):
                        source_name = projection.alias_or_name
                        if source_name:
                            source_to_target[str(source_name).casefold()] = str(target_column)
            translated = transpile_tsql_statement_to_postgres(
                source_query,
                "select",
                variable_names=local_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
                json_document_variables=self.json_document_variables,
                syntax_handlers=self.syntax_handlers,
                syntax_handler_options=self.syntax_handler_options,
            )
            if context.get("result_columns"):
                parsed = sqlglot.parse_one(translated, read="postgres")
                columns = context["result_columns"]
                projections = parsed.expressions if isinstance(parsed, exp.Select) else []
                if len(projections) != len(columns):
                    raise ValueError(
                        "INSERT ... EXEC target column count does not match the dynamic SELECT projection count."
                    )
                parsed.set(
                    "expressions",
                    [
                        # The generated record references use unquoted PostgreSQL
                        # identifiers, which fold to lowercase. Keep aliases
                        # unquoted for consistent record-field lookup.
                        exp.alias_(projection.copy(), column, quoted=False)
                        for projection, column in zip(projections, columns)
                    ],
                )
                translated = parsed.sql(dialect="postgres")
                if source_to_target:
                    for other_context in self.dynamic_sql_contexts.values():
                        other_context.setdefault("source_column_mapping", {}).update(
                            source_to_target
                        )
            translated_ast = sqlglot.parse_one(translated, read="postgres")
            source_command = re.match(
                r"(?is)^\s*(SELECT|INSERT|UPDATE|DELETE|MERGE)\b", source_query
            )
            if source_command and source_command.group(1).upper() == "SELECT":
                context["query_returns_rows"] = True
            elif source_command and source_command.group(1).upper() in {
                "INSERT", "UPDATE", "DELETE", "MERGE"
            }:
                context["query_returns_rows"] = bool(
                    translated_ast.args.get("returning")
                )
            else:
                context["query_returns_rows"] = isinstance(
                    translated_ast, exp.Select
                ) or bool(translated_ast.args.get("returning"))
        except (SQLFragmentTranslationError, sqlglot.errors.ParseError, ValueError) as exc:
            raise ValueError(f"Could not translate sp_executesql query: {exc}") from exc
        for marker, placeholder in markers.items():
            translated = re.sub(rf"\b{re.escape(marker)}\b", placeholder, translated)
        context["translated_query"] = translated
        return translated

    def _map_dynamic_identifiers(
        self, expression: str, column_mapping: dict[str, str]
    ) -> str:
        """Map dynamic quoted identifiers to generated PostgreSQL identifiers."""
        identifier_quoter = identifier_quoting_function(
            self.function_handler_options.get("QUOTENAME")
        )
        pattern = re.compile(
            rf"(?i){re.escape(identifier_quoter)}"
            r"\(\s*(?P<variable>[A-Za-z_][\w$]*)\s*\)"
        )

        def replace(match: re.Match[str]) -> str:
            variable = match.group("variable")
            branches = []
            for source_name, target_name in column_mapping.items():
                if source_name != target_name.casefold():
                    source_literal = source_name.replace("'", "''")
                    target_literal = target_name.casefold().replace("'", "''")
                    branches.append(
                        f"WHEN LOWER({variable}) = '{source_literal}' "
                        f"THEN {identifier_quoter}('{target_literal}')"
                    )
            # Generated PostgreSQL identifiers are unquoted and fold to
            # lowercase. Fold dynamic source names before quoting them so
            # values such as Salary resolve to salary at execution.
            if not branches:
                return f"{identifier_quoter}(LOWER({variable}))"
            return (
                f"(CASE {' '.join(branches)} ELSE "
                f"{identifier_quoter}(LOWER({variable})) END)"
            )

        return pattern.sub(replace, expression)

    def _map_set_option(self, source: Statement, converted: Statement) -> bool:
        """Use a database rule for SET options, omitting unsupported/unmapped directives."""
        if source.statement_type != StatementKind.ASSIGNMENT:
            return False
        source_sql = source.attributes.get("source_sql") or source.original_sql or ""
        if re.fullmatch(
            r"\s*SET\s+ROWCOUNT\s+\d+\s*;?\s*",
            source_sql,
            re.IGNORECASE,
        ):
            converted.metadata = {
                **converted.metadata,
                "conversion_status": "mapped_rowcount_control",
                "skip_generation": True,
            }
            return True
        match = re.fullmatch(
            r"\s*SET\s+(?P<option>[A-Za-z_][\w$]*)\s+(?P<state>ON|OFF)\s*;?\s*",
            source_sql,
            re.IGNORECASE,
        )
        if match:
            option = match.group("option").upper()
            state = match.group("state").upper()
            candidate_keys = (f"SET {option} {state}", f"SET {option}", option)
            matched_key = next(
                (
                    key
                    for key in candidate_keys
                    if key in self.syntax_mappings or key in self.syntax_metadata
                ),
                None,
            )
            mapping = (
                self.syntax_mappings.get(matched_key)
                if matched_key is not None
                else None
            )
            rule_metadata = (
                self.syntax_metadata.get(matched_key, {})
                if matched_key is not None
                else {}
            )
            if (
                rule_metadata.get("skip_generation")
                or mapping is None
                or not mapping.strip()
            ):
                converted.metadata = {
                    **converted.metadata,
                    "conversion_status": (
                        "omitted_unsupported_set_option"
                        if rule_metadata.get("skip_generation")
                        else "omitted_unmapped_set_option"
                    ),
                    "source_set_option": source_sql.strip().rstrip(";"),
                    "skip_generation": True,
                }
                return True

            converted.metadata = {
                **converted.metadata,
                "conversion_status": "mapped_set_option",
                "postgres_sql": mapping.strip().rstrip(";"),
            }
            return True

        directive_match = re.fullmatch(
            r"\s*SET\s+(?P<option>[A-Za-z_][\w$]*)\s+(?P<rest>[^=;]+?)\s*;?\s*",
            source_sql,
            re.IGNORECASE,
        )
        if not directive_match:
            return False

        option = directive_match.group("option").upper()
        normalized_directive = " ".join(source_sql.strip().rstrip(";").split())
        normalized_tokens = normalized_directive.upper().split()
        directive_keys: list[str] = [
            " ".join(normalized_tokens[:idx])
            for idx in range(len(normalized_tokens), 1, -1)
        ]
        directive_keys.append(option)
        state_match = re.search(
            r"\b(ON|OFF)\s*$",
            directive_match.group("rest"),
            re.IGNORECASE,
        )
        if state_match:
            directive_keys.append(f"{option} {state_match.group(1).upper()}")
        directive_keys = list(dict.fromkeys(directive_keys))

        for key in directive_keys:
            rule_metadata = self.syntax_metadata.get(key, {})
            if rule_metadata.get("skip_generation"):
                metadata = {
                    **converted.metadata,
                    "conversion_status": "omitted_unsupported_set_option",
                    "source_set_option": source_sql.strip().rstrip(";"),
                    "skip_generation": True,
                }
                stateful_rewrite = rule_metadata.get("stateful_rewrite")
                if isinstance(stateful_rewrite, dict) and state_match:
                    metadata["stateful_rewrite"] = {
                        **stateful_rewrite,
                        "state": state_match.group(1).upper(),
                        "scope_value": directive_match.group("rest")[:state_match.start()].strip(),
                    }
                converted.metadata = {
                    **metadata,
                }
                return True

            handler_options = rule_metadata.get("handler_options", {})
            value_mappings = (
                handler_options.get("value_mappings")
                if isinstance(handler_options, dict)
                else None
            )
            target_template = (
                handler_options.get("target_template")
                if isinstance(handler_options, dict)
                else None
            )
            if isinstance(target_template, str) and isinstance(value_mappings, dict):
                prefix = " ".join(
                    str(handler_options.get("directive_prefix") or key).split()
                ).upper()
                if normalized_directive.upper().startswith(prefix):
                    remainder = normalized_directive[len(prefix):].strip()
                else:
                    remainder = directive_match.group("rest").strip()
                remainder_key = " ".join(remainder.split()).upper()
                normalized_values = {
                    " ".join(str(k).split()).upper(): str(v).strip()
                    for k, v in value_mappings.items()
                }
                mapped_value = normalized_values.get(remainder_key)
                if mapped_value is not None:
                    converted.metadata = {
                        **converted.metadata,
                        "conversion_status": "mapped_set_option",
                        "postgres_sql": target_template.format(
                            value=mapped_value
                        ).strip().rstrip(";"),
                        "set_directive_rule": key,
                        "set_directive_options": dict(handler_options),
                    }
                else:
                    converted.metadata = {
                        **converted.metadata,
                        "conversion_status": "unmapped_set_option_value",
                        "set_directive_rule": key,
                        "set_directive_options": dict(handler_options),
                    }
                return True

        return False

    def _map_openxml_document_call(
        self, source: Statement, converted: Statement
    ) -> bool:
        """Bind or retire SQL Server sp_xml_preparedocument / sp_xml_removedocument handles."""
        if source.statement_type != StatementKind.CALL:
            return False
        call = source.attributes.get("call")
        if not isinstance(call, dict):
            return False
        proc_name = (
            str(call.get("procedure") or "")
            .split(".")[-1]
            .strip("[]\"` ")
            .casefold()
        )
        openxml_opts = (
            self.syntax_metadata.get("OPENXML", {}).get("handler_options", {})
            if isinstance(self.syntax_metadata.get("OPENXML"), dict)
            else {}
        )
        prepare_proc = str(
            openxml_opts.get("prepare_procedure") or "sp_xml_preparedocument"
        ).casefold()
        remove_proc = str(
            openxml_opts.get("remove_procedure") or "sp_xml_removedocument"
        ).casefold()
        arguments = call.get("arguments") or []

        if proc_name == prepare_proc:
            rule = self.syntax_metadata.get("SP_XML_PREPAREDOCUMENT", {})
            opts = rule.get("handler_options", {}) if isinstance(rule, dict) else {}
            if (
                str(rule.get("handler_name") or "").casefold()
                != "xml_prepare_document_handler"
                or not isinstance(opts, dict)
                or not opts.get("skip_generation")
            ):
                return False
            handle_val = None
            xml_val = None
            ns_val = None
            positional = []
            for arg in arguments:
                if not isinstance(arg, dict):
                    continue
                name = str(arg.get("name") or "").lstrip("@").casefold()
                val = str(arg.get("value") or "").strip()
                if not name:
                    positional.append(val)
                elif name in {"hdoc", "idoc"}:
                    handle_val = val
                elif name in {"xmltext", "xmldoc", "doc"}:
                    xml_val = val
                elif name in {"xpath_namespaces", "namespaces"}:
                    ns_val = val
            if handle_val is None and len(positional) >= 1:
                handle_val = positional[0]
            if xml_val is None and len(positional) >= 2:
                xml_val = positional[1]
            if ns_val is None and len(positional) >= 3:
                ns_val = positional[2]
            if ns_val is not None:
                converted.metadata = {
                    **converted.metadata,
                    "semantic_function_translation_failed": True,
                    "sqlglot_fallback_reason": (
                        "sp_xml_preparedocument with xpath_namespaces requires manual XMLNAMESPACES mapping."
                    ),
                }
                return True
            if not handle_val or not xml_val:
                return False
            handle_key = handle_val.lstrip("@").strip("[]\" ").casefold()
            self.openxml_handles[handle_key] = xml_val
            self.consumed_openxml_handles.add(handle_key)
            converted.metadata = {
                **converted.metadata,
                "skip_generation": True,
                "postgres_sql": "",
                "conversion_status": "mapped_by_xml_document_handler",
            }
            return True

        if proc_name == remove_proc:
            rule = self.syntax_metadata.get("SP_XML_REMOVEDOCUMENT", {})
            opts = rule.get("handler_options", {}) if isinstance(rule, dict) else {}
            if (
                str(rule.get("handler_name") or "").casefold()
                != "xml_remove_document_handler"
                or not isinstance(opts, dict)
                or not opts.get("skip_generation")
            ):
                return False
            if arguments and isinstance(arguments[0], dict):
                handle_val = str(arguments[0].get("value") or "").strip()
                handle_key = handle_val.lstrip("@").strip("[]\" ").casefold()
                self.openxml_handles.pop(handle_key, None)
            converted.metadata = {
                **converted.metadata,
                "skip_generation": True,
                "postgres_sql": "",
                "conversion_status": "mapped_by_xml_document_handler",
            }
            return True

        return False

    def _translate_embedded_sql(self, source: Statement, converted: Statement) -> bool:
        """Translate a DML statement fragment, never the enclosing procedure."""
        statement_kind = source.statement_type
        if statement_kind not in {
            StatementKind.SELECT,
            StatementKind.INSERT,
            StatementKind.UPDATE,
            StatementKind.DELETE,
            StatementKind.MERGE,
        } or not source.original_sql:
            return False

        if (
            statement_kind == StatementKind.INSERT
            and isinstance(source.attributes.get("source_query"), Statement)
        ):
            return False
        if statement_kind == StatementKind.SELECT and self._has_openjson_source(
            source.attributes
        ):
            return False

        intent = source.intent or source.attributes.get("intent")
        if (
            statement_kind == StatementKind.SELECT
            and intent in {
                SelectIntent.VARIABLE_ASSIGNMENT.value,
            }
        ):
            # Variable assignment has PL/pgSQL target semantics and is rendered
            # from its structured IR. SELECT INTO table uses the complete-query
            # translator so CTEs and other query structure remain in scope.
            return False

        try:
            source_sql = source.original_sql
            source_sql = source.attributes.get("source_sql_without_output", source_sql)
            output_into = source.attributes.get("output_into")
            if statement_kind == StatementKind.UPDATE and isinstance(output_into, dict):
                source_sql = output_into.get("source_sql_without_output", source_sql)
            postgres_sql = transpile_tsql_statement_to_postgres(
                self._map_operator_text(source_sql),
                statement_kind.value.lower(),
                variable_names=self.variable_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
                json_document_variables=self.json_document_variables,
                syntax_handlers=self.syntax_handlers,
                syntax_handler_options=self.syntax_handler_options,
                sequence_value_config=self.sequence_value_config,
                tvp_sources=self.tvp_sources,
                openxml_handles=dict(self.openxml_handles),
                remove_select_into=(
                    statement_kind == StatementKind.SELECT
                    and intent == SelectIntent.INTO_TABLE.value
                ),
            )
            dml_output = source.attributes.get("dml_output")
            update_output_returning = None
            if dml_output:
                returning = []
                for output_item in dml_output:
                    if isinstance(output_item, dict):
                        expression = str(output_item.get("expression", ""))
                        alias = str(output_item.get("alias") or "").strip()
                    else:
                        expression = str(output_item)
                        alias = ""
                    if statement_kind == StatementKind.UPDATE:
                        expression = re.sub(
                            r"(?i)\bDELETED\s*\.\s*", "old_row.", expression
                        )
                        expression = re.sub(
                            r"(?i)\bINSERTED\s*\.\s*", "new_row.", expression
                        )
                    elif statement_kind in {StatementKind.DELETE, StatementKind.INSERT}:
                        row_alias = (
                            "DELETED" if statement_kind == StatementKind.DELETE
                            else "INSERTED"
                        )
                        invalid_alias = "INSERTED" if row_alias == "DELETED" else "DELETED"
                        if re.search(rf"(?i)\b{invalid_alias}\s*\.", expression):
                            raise SQLFragmentTranslationError(
                                f"{statement_kind.value} OUTPUT cannot reference {invalid_alias} rows."
                            )
                        expression = re.sub(
                            rf"(?i)\b{row_alias}\s*\.\s*", "", expression
                        )
                    else:
                        raise SQLFragmentTranslationError(
                            f"OUTPUT is not supported for {statement_kind.value}."
                        )
                    translated_expression = self._translate_expression_with_handlers(
                        expression
                    )
                    if alias:
                        alias_projection = sqlglot.parse_one(
                            f"SELECT 1 {alias}", read="tsql"
                        ).expressions[0]
                        alias_node = alias_projection.args.get("alias")
                        if alias_node is None:
                            raise SQLFragmentTranslationError(
                                f"Could not translate OUTPUT alias {alias!r}."
                            )
                        translated_expression += (
                            " AS " + alias_node.sql(dialect="postgres")
                        )
                    returning.append(translated_expression)
                if statement_kind == StatementKind.UPDATE:
                    update_output_returning = returning
                else:
                    postgres_sql += " RETURNING " + ", ".join(returning)
        except SQLFragmentTranslationError as exc:
            # A CTE is part of the DELETE statement's meaning, but it is not
            # represented by the DELETE IR fields (table/where). Falling back
            # to those fields would emit a query that references an undefined
            # CTE name. Fail conversion instead of silently dropping it.
            if (
                statement_kind == StatementKind.DELETE
                and source.attributes.get("has_cte")
            ):
                raise SQLFragmentTranslationError(
                    "Could not translate DELETE with a CTE; refusing to omit the CTE. "
                    f"Source: {source.original_sql}"
                ) from exc
            converted.metadata = {
                **converted.metadata,
                "sqlglot_fallback_reason": str(exc),
            }
            if (
                find_mapped_function_calls(source.original_sql, self.function_handlers)
                or re.search(
                    r"\bNEXT\s+VALUE\s+FOR\b|\bOPENXML\s*\(|\.(?:nodes|value)\s*\(",
                    source.original_sql or "",
                    re.IGNORECASE,
                )
            ):
                converted.metadata["semantic_function_translation_failed"] = True
            return False

        converted.metadata = {
            **converted.metadata,
            "postgres_sql": postgres_sql,
            **(
                {"dml_output_returning": update_output_returning}
                if update_output_returning is not None
                else {}
            ),
        }
        return True

    @staticmethod
    def _has_openjson_source(attributes: dict) -> bool:
        tables = [attributes.get("from")]
        tables.extend(
            join.get("table")
            for join in attributes.get("joins", [])
            if isinstance(join, dict)
        )
        return any(
            isinstance(table, dict)
            and str(table.get("kind", "")).upper() == "OPENJSON"
            for table in tables
        )

    def _map_operator_text(self, sql: str) -> str:
        sql_mappings = self.operator_mappings
        native_xor = (
            {"^": "#"}
            if self.operator_mappings.get("^") == "#"
            else {}
        )
        if native_xor:
            # SQLGlot understands T-SQL XOR and renders PostgreSQL's # itself.
            sql_mappings = {
                source: target
                for source, target in self.operator_mappings.items()
                if source != "^"
            }
        mapped_sql, applied = rewrite_tsql_operators(sql, sql_mappings)
        if native_xor:
            _, xor_mappings = rewrite_tsql_operators(sql, native_xor)
            applied.extend(xor_mappings)
        for mapping in applied:
            if mapping not in self.applied_operator_mappings:
                self.applied_operator_mappings.append(mapping)
        return mapped_sql

    def _convert_attribute(self, value):
        if isinstance(value, Statement):
            return self.convert(value)
        if isinstance(value, list):
            return [self._convert_attribute(item) for item in value]
        if isinstance(value, dict):
            return {key: self._convert_attribute(item) for key, item in value.items()}
        return self.expression_converter.convert(value)
