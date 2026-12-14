"""Convert common statement nodes into PostgreSQL-target IR nodes."""

import re
from copy import deepcopy
from typing import Any

import sqlglot
from sqlglot import exp

from src.converters.mssql_to_postgres.expression_converter import MSSQLExpressionConverter
from src.converters.mssql_to_postgres.dynamic_sql import (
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
        for handler in ("TRY_CONVERT", "TRY_CAST"):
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
            json_document_variables=self.json_document_variables,
        )

    def convert(self, node: Statement) -> Statement:
        """Translate supported SQL fragments and convert nested IR expressions."""
        converted = deepcopy(node)
        if isinstance(converted, UnsupportedStatement):
            converted.attributes = deepcopy(node.attributes)
            source_sql = node.original_sql or node.attributes.get("source_sql")
            if self._map_throw_statement(node, converted):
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
            mapped_output = self._map_output_statement(node, converted)
            if not mapped_output:
                is_dynamic_sql = (
                    node.statement_type == StatementKind.INSERT
                    and isinstance(node.attributes.get("dynamic_sql_exec"), dict)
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
                                translated = self._translate_embedded_sql(node, converted)
                if translated:
                    # SQLGlot's complete statement is authoritative on this path.
                    # Keep source attributes for IR structure/intention, but don't
                    # run a second syntax rewrite over expressions SQLGlot handled.
                    converted.attributes = deepcopy(node.attributes)
                else:
                    # SQLGlot failed or this is procedural IR, so prepare the
                    # structured expressions for the Python generator fallback.
                    converted.attributes = {
                        key: self._convert_attribute(value)
                        for key, value in node.attributes.items()
                    }
        converted.body = [self.convert(item) for item in node.body]
        converted.else_body = [self.convert(item) for item in node.else_body]
        return converted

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
            try:
                translated_query = transpile_tsql_statement_to_postgres(
                    f"SELECT {message}",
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
                    "conversion_status": "unsupported",
                    "sqlglot_fallback_reason": str(exc),
                }
                return True

            match = re.fullmatch(
                r"\s*SELECT\s+(.+?)\s*;?\s*",
                translated_query,
                re.IGNORECASE | re.DOTALL,
            )
            if match is None:
                return False
            postgres_sql = (
                f"{options['new_error_target']} = {match.group(1).strip()}"
            )

        converted.metadata = {
            **converted.metadata,
            "conversion_status": "mapped_by_database_handler",
            "postgres_sql": postgres_sql,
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

        try:
            postgres_select = transpile_tsql_statement_to_postgres(
                f"SELECT {self._map_operator_text(match.group('value'))}",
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
                f"{target_match.group('operator')} {select_match.group(1).strip()}"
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

        dynamic_context = self.dynamic_sql_contexts.get(source_variable.casefold())
        dynamic_sql = self._translate_dynamic_sql_literal(
            match.group("value"), dynamic_context
        ) if dynamic_context else None
        value = (
            "'" + dynamic_sql.replace("'", "''") + "'"
            if dynamic_sql is not None
            else self._translate_expression_with_handlers(
                rewrite_temp_table_references_in_literals(match.group("value"))
                if dynamic_context
                else match.group("value")
            )
        )
        if dynamic_context and dynamic_context.get("source_column_mapping"):
            value = self._map_dynamic_order_identifiers(
                value, dynamic_context["source_column_mapping"]
            )
        if dynamic_context and dynamic_sql is not None:
            dynamic_context["query_translated"] = True
        converted.metadata = {
            **converted.metadata,
            "postgres_sql": f"{target_variable} := {value}",
        }
        return True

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
            target_columns = context.get("result_columns", [])
            if target_columns:
                source_ast = sqlglot.parse_one(source_query, read="tsql")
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
        except (SQLFragmentTranslationError, sqlglot.errors.ParseError, ValueError) as exc:
            raise ValueError(f"Could not translate sp_executesql query: {exc}") from exc
        for marker, placeholder in markers.items():
            translated = re.sub(rf"\b{re.escape(marker)}\b", placeholder, translated)
        return translated

    def _map_dynamic_order_identifiers(
        self, expression: str, column_mapping: dict[str, str]
    ) -> str:
        """Map source projection names to their INSERT target names in ORDER BY SQL."""
        pattern = re.compile(r"(?i)QUOTE_IDENT\(\s*(?P<variable>[A-Za-z_][\w$]*)\s*\)")

        def replace(match: re.Match[str]) -> str:
            variable = match.group("variable")
            branches = []
            for source_name, target_name in column_mapping.items():
                if source_name != target_name.casefold():
                    source_literal = source_name.replace("'", "''")
                    target_literal = target_name.casefold().replace("'", "''")
                    branches.append(
                        f"WHEN LOWER({variable}) = '{source_literal}' "
                        f"THEN QUOTE_IDENT('{target_literal}')"
                    )
            if not branches:
                return match.group(0)
            return (
                f"(CASE {' '.join(branches)} "
                # Temp-table columns are emitted as unquoted identifiers and
                # PostgreSQL folds them to lowercase. Quote the folded name
                # so values such as HireDate resolve to hiredate at execution.
                f"ELSE QUOTE_IDENT(LOWER({variable})) END)"
            )

        return pattern.sub(replace, expression)

    def _map_set_option(self, source: Statement, converted: Statement) -> bool:
        """Use a database rule for SET options, omitting unsupported/unmapped directives."""
        if source.statement_type != StatementKind.ASSIGNMENT:
            return False
        source_sql = source.attributes.get("source_sql") or source.original_sql or ""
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
        directive_keys: list[str] = [f"SET {option}", option]
        state_match = re.search(
            r"\b(ON|OFF)\s*$",
            directive_match.group("rest"),
            re.IGNORECASE,
        )
        if state_match:
            directive_keys.append(f"{option} {state_match.group(1).upper()}")

        for key in directive_keys:
            if self.syntax_metadata.get(key, {}).get("skip_generation"):
                converted.metadata = {
                    **converted.metadata,
                    "conversion_status": "omitted_unsupported_set_option",
                    "source_set_option": source_sql.strip().rstrip(";"),
                    "skip_generation": True,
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
                remove_select_into=(
                    statement_kind == StatementKind.SELECT
                    and intent == SelectIntent.INTO_TABLE.value
                ),
            )
        except SQLFragmentTranslationError as exc:
            converted.metadata = {
                **converted.metadata,
                "sqlglot_fallback_reason": str(exc),
            }
            if find_mapped_function_calls(
                source.original_sql, self.function_handlers
            ):
                converted.metadata["semantic_function_translation_failed"] = True
            return False

        converted.metadata = {
            **converted.metadata,
            "postgres_sql": postgres_sql,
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
