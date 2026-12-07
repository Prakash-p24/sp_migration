"""Convert common statement nodes into PostgreSQL-target IR nodes."""

import re
from copy import deepcopy
from typing import Any

from src.converters.mssql_to_postgres.expression_converter import MSSQLExpressionConverter
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    find_mapped_function_calls,
    rewrite_tsql_operators,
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
    ):
        self.expression_converter = MSSQLExpressionConverter(
            datatype_mappings,
            function_mappings,
            operator_mappings,
        )
        self.datatype_mappings = datatype_mappings or {}
        self.variable_names = variable_names or {}
        self.variable_types = {
            name.casefold(): data_type
            for name, data_type in (variable_types or {}).items()
        }
        self.function_mappings = {
            key.strip().upper().removesuffix("()"): value
            for key, value in (function_mappings or {}).items()
        }
        self.function_handlers = {
            key.strip().upper(): value
            for key, value in (function_handlers or {}).items()
        }
        self.function_handler_options = function_handler_options or {}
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

    def convert(self, node: Statement) -> Statement:
        """Translate supported SQL fragments and convert nested IR expressions."""
        converted = deepcopy(node)
        if isinstance(converted, UnsupportedStatement):
            converted.attributes = deepcopy(node.attributes)
            source_sql = node.original_sql or node.attributes.get("source_sql")
            if source_sql:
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
                mapped_compound_assignment = self._map_compound_assignment(
                    node, converted
                )
                if mapped_compound_assignment:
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
            postgres_sql = transpile_tsql_statement_to_postgres(
                self._map_operator_text(source.original_sql),
                statement_kind.value.lower(),
                variable_names=self.variable_names,
                function_mappings=self.function_mappings,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_mappings=self.datatype_mappings,
                function_handler_options=self.function_handler_options,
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
