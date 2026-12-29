"""Convert PostgreSQL common statement IR nodes into MSSQL-target statement IR."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

import sqlglot
from sqlglot import exp

from src.converters.postgres_to_mssql.control_flow_converter import (
    PostgreSQLControlFlowConverter,
)
from src.converters.postgres_to_mssql.datatype_converter import PostgreSQLDataTypeConverter
from src.converters.postgres_to_mssql.dynamic_sql import (
    convert_pg_execute_to_tsql,
    split_sql_commas,
)
from src.converters.postgres_to_mssql.expression_converter import (
    PostgreSQLExpressionConverter,
)
from src.converters.postgres_to_mssql.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    transpile_postgres_expression_to_tsql,
    transpile_postgres_statement_to_tsql,
)
from src.converters.postgres_to_mssql.statement_handlers import (
    convert_dml_returning_into,
    convert_get_diagnostics,
    convert_raise_statement,
    convert_select_into_statement,
    convert_temp_table_or_ddl,
)
from src.ir.enums import StatementKind
from src.ir.expressions import RawExpression
from src.ir.procedure import VariableDeclaration
from src.ir.statements import Statement, UnsupportedStatement


_SQL_STATEMENT_KINDS = {
    StatementKind.SELECT,
    StatementKind.INSERT,
    StatementKind.UPDATE,
    StatementKind.DELETE,
    StatementKind.MERGE,
}


def normalize_postgres_variable_name(name: str) -> str:
    """Remove the conventional PostgreSQL ``p_`` parameter prefix."""
    clean_name = str(name or "").strip().strip('"')
    return re.sub(r"(?i)^p_", "", clean_name, count=1)


def build_variable_name_map(parameters, declarations) -> dict[str, str]:
    """Map PostgreSQL parameter/variable names to unique T-SQL `@variable` names."""
    result: dict[str, str] = {}
    used: set[str] = set()
    for item in [*parameters, *declarations]:
        name = str(getattr(item, "name", "") or "").strip().strip('"')
        if not name:
            continue
        target_name = normalize_postgres_variable_name(name)
        clean = re.sub(r"[^A-Za-z0-9_$]", "_", target_name)
        if not clean or clean[0].isdigit():
            clean = "v_" + clean
        candidate = "@" + clean
        base = candidate
        suffix = 2
        while candidate.casefold() in used and name.casefold() not in result:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate.casefold())
        result[name.casefold()] = candidate
    return result


def build_variable_type_map(
    parameters,
    declarations,
    datatype_converter: PostgreSQLDataTypeConverter,
) -> dict[str, str]:
    """Map PostgreSQL variable names (casefolded) to converted MSSQL data types."""
    result: dict[str, str] = {}
    for item in [*parameters, *declarations]:
        if getattr(item, "metadata", {}).get("declaration_kind") == "TABLE_VARIABLE":
            continue
        name = str(getattr(item, "name", "") or "").strip().strip('"')
        raw_type = getattr(item, "data_type", None)
        if not name or not raw_type:
            continue
        mapped, found = datatype_converter.convert_with_status(raw_type)
        result[name.casefold()] = mapped if found else str(raw_type)
    return result


class PostgreSQLStatementConverter:
    """Convert PostgreSQL statement IR trees into MSSQL-target IR trees."""

    def __init__(
        self,
        *,
        datatype_converter: PostgreSQLDataTypeConverter,
        variable_names: dict[str, str],
        variable_types: dict[str, str],
        parameter_modes: dict[str, str] | None = None,
        function_mappings: dict[str, str] | None = None,
        function_handlers: dict[str, str] | None = None,
        function_handler_options: dict[str, dict[str, Any]] | None = None,
        time_zone_rules: dict[str, dict[str, Any]] | None = None,
        output_mappings: dict[str, dict[str, str]] | None = None,
        operator_mappings: dict[str, str] | None = None,
        warnings: list[dict[str, str]] | None = None,
        generated_declarations: list | None = None,
        temp_table_names: set[str] | None = None,
        temp_table_rules: dict[str, dict[str, Any]] | None = None,
        control_flow_mappings: dict[str, dict[str, dict]] | None = None,
        integer_data_type: str | None = None,
        cursor_output_parameters: set[str] | None = None,
    ):
        self.datatype_converter = datatype_converter
        self.variable_names = variable_names
        self.variable_types = variable_types
        self.parameter_modes = parameter_modes or {}
        self.function_mappings = function_mappings or {}
        self.function_handlers = function_handlers or {}
        self.function_handler_options = function_handler_options or {}
        self.time_zone_rules = time_zone_rules or {}
        self.output_mappings = {
            key.strip().upper(): value
            for key, value in (output_mappings or {}).items()
        }
        self.operator_mappings = operator_mappings or {}
        self.warnings = warnings if warnings is not None else []
        self.generated_declarations = (
            generated_declarations if generated_declarations is not None else []
        )
        self.temp_table_names = (
            temp_table_names if temp_table_names is not None else set()
        )
        self.temp_table_rules = temp_table_rules or {}
        self.temp_table_lifecycle: dict[str, str] = {}
        self.control_flow_mappings = control_flow_mappings or {}
        self._temp_counter = [0]
        self._needs_discard_var = False

        self.expression_converter = PostgreSQLExpressionConverter(
            datatype_converter=self.datatype_converter,
            variable_names=self.variable_names,
            function_mappings=self.function_mappings,
            function_handlers=self.function_handlers,
            function_handler_options=self.function_handler_options,
            operator_mappings=self.operator_mappings,
            expression_translator=self._translate_expression,
        )
        self.control_flow_converter = PostgreSQLControlFlowConverter(
            variable_names=self.variable_names,
            variable_types=self.variable_types,
            generated_declarations=self.generated_declarations,
            translate_expression=lambda expr: self._translate_expression(expr, False),
            translate_sql=lambda sql, kind: self._translate_sql(
                sql, None, feature=kind, warn_on_error=False
            ),
            convert_statement_fn=self._convert_statement_with_context,
            mapping_rules=self.control_flow_mappings,
            integer_data_type=integer_data_type,
        )
        self.cursor_output_parameters = (
            cursor_output_parameters if cursor_output_parameters is not None else set()
        )

    def finalize_generated_declarations(self) -> None:
        """Append any auxiliary variables needed by converted statements (e.g. PERFORM discard)."""
        if self._needs_discard_var and "__pg_discard" not in self.variable_names:
            self.variable_names["__pg_discard"] = "@__pg_discard"
            self.generated_declarations.append(
                VariableDeclaration(
                    name="__pg_discard",
                    data_type="SQL_VARIANT",
                    metadata={"generated_by": "postgres_to_mssql_converter"},
                )
            )

    def build_temp_table_cleanup_statements(self) -> list[Statement]:
        """Build procedure-end temp-table cleanup from database rule templates."""
        if not self.temp_table_lifecycle:
            return []
        rule = next(
            (
                candidate["reverse_temp_table"]
                for candidate in self.temp_table_rules.values()
                if isinstance(candidate, dict)
                and isinstance(candidate.get("reverse_temp_table"), dict)
            ),
            {},
        )
        cleanup_template = str(rule.get("cleanup_template", "")).strip()
        comment_template = str(rule.get("cleanup_comment_template", "")).strip()
        if not cleanup_template:
            self.warnings.append(
                self._warning(
                    "POSTGRES_TEMP_TABLE_CLEANUP_MAPPING_MISSING",
                    "A database temp-table cleanup template is required for PostgreSQL temporary tables converted to T-SQL.",
                    None,
                )
            )
            return []

        statements = []
        for source_name, on_commit in self.temp_table_lifecycle.items():
            target_name = f"#{source_name}"
            try:
                cleanup_sql = cleanup_template.format(table_name=target_name)
                if on_commit != "DROP" and comment_template:
                    comment = comment_template.format(table_name=target_name)
                    cleanup_sql = f"{comment}\n{cleanup_sql}"
            except (KeyError, ValueError) as exc:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_TEMP_TABLE_CLEANUP_MAPPING_INVALID",
                        f"The database temp-table cleanup template is invalid: {exc}",
                        None,
                    )
                )
                return []
            statements.append(
                Statement(
                    statement_type=StatementKind.TEMPORARY_OBJECT,
                    metadata={"mssql_sql": cleanup_sql},
                    attributes={"generated_by": "database_temp_table_cleanup"},
                )
            )
        return statements

    def convert_sequence(
        self,
        statements: list[Statement],
        *,
        inside_exception_handler: bool = False,
        last_found_source: str = "DML",
    ) -> list[Statement]:
        result: list[Statement] = []
        current_found_source = last_found_source
        for stmt in statements:
            if isinstance(stmt, UnsupportedStatement):
                converted = self._convert_unsupported(
                    stmt, inside_exception_handler, current_found_source
                )
                result.append(converted)
                continue

            if stmt.statement_type == StatementKind.LOOP:
                loop_type = str(stmt.attributes.get("loop_type", "")).upper()
                if loop_type == "FOR":
                    expanded = self.control_flow_converter.convert_for_loop(
                        stmt,
                        inside_exception_handler,
                        current_found_source,
                        self.warnings,
                    )
                    if expanded is not None:
                        result.extend(expanded)
                        current_found_source = "CURSOR"
                        continue

            converted = self._convert_statement_with_context(
                stmt, inside_exception_handler, current_found_source
            )
            result.append(converted)
            if stmt.statement_type == StatementKind.CURSOR:
                current_found_source = "CURSOR"
            elif stmt.statement_type in _SQL_STATEMENT_KINDS:
                current_found_source = "DML"
        return result

    def _convert_statement_with_context(
        self,
        statement: Statement,
        inside_exception_handler: bool,
        last_found_source: str,
    ) -> Statement:
        if isinstance(statement, UnsupportedStatement):
            return self._convert_unsupported(
                statement, inside_exception_handler, last_found_source
            )

        converted = deepcopy(statement)
        attributes = converted.attributes
        source_sql = attributes.get("source_sql") or statement.original_sql

        # 1. PL/pgSQL BLOCK with EXCEPTION handlers -> T-SQL TRY ... CATCH
        if statement.statement_type == StatementKind.BLOCK and attributes.get(
            "exception_handlers"
        ):
            try_catch = self.control_flow_converter.convert_exception_block(
                statement, last_found_source, self.warnings
            )
            if try_catch is not None:
                return try_catch
            self.warnings.append(
                self._warning(
                    "POSTGRES_EXCEPTION_REQUIRES_REVIEW",
                    "PL/pgSQL EXCEPTION handlers could not be automatically mapped to T-SQL TRY/CATCH.",
                    statement.location,
                )
            )
            converted.metadata["conversion_status"] = "unsupported"
            return converted

        # 2. SELECT / PERFORM / DML / MERGE
        if statement.statement_type in _SQL_STATEMENT_KINDS and isinstance(source_sql, str):
            translated = self._convert_dml_statement(
                statement, source_sql, converted
            )
            if translated is not None:
                converted.metadata["mssql_sql"] = translated

        # 3. CALL
        elif statement.statement_type == StatementKind.CALL and isinstance(source_sql, str):
            translated = self._convert_call(source_sql, statement.location)
            if translated is not None:
                converted.metadata["mssql_sql"] = translated

        # 4. TRANSACTION
        elif statement.statement_type == StatementKind.TRANSACTION and isinstance(source_sql, str):
            tx_sql, skip = self._convert_transaction(source_sql, statement.location)
            if skip:
                converted.metadata["skip_generation"] = True
            elif tx_sql is not None:
                converted.metadata["mssql_sql"] = tx_sql

        # 5. CURSOR
        elif statement.statement_type == StatementKind.CURSOR and isinstance(source_sql, str):
            cursor_result = self._convert_cursor_statement_details(
                source_sql, statement.location
            )
            if cursor_result is None:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_CURSOR_REQUIRES_REVIEW",
                        f"PostgreSQL cursor statement {source_sql!r} could not be mapped safely.",
                        statement.location,
                    )
                )
            else:
                cursor_sql, cursor_output = cursor_result
                converted.metadata["mssql_sql"] = cursor_sql
                if cursor_output is not None:
                    converted.metadata["cursor_output"] = cursor_output

        # 6. DYNAMIC SQL (EXECUTE ... INTO ... USING ...)
        elif statement.statement_type == StatementKind.DYNAMIC_SQL and isinstance(source_sql, str):
            dyn_sql, dyn_warnings = convert_pg_execute_to_tsql(
                source_sql,
                variable_names=self.variable_names,
                variable_types=self.variable_types,
                datatype_converter=self.datatype_converter,
                translate_expression=lambda expr: self._translate_expression(expr, False),
                function_handlers=self.function_handlers,
                function_mappings=self.function_mappings,
                function_handler_options=self.function_handler_options,
                operator_mappings=self.operator_mappings,
                temp_table_names=self.temp_table_names,
            )
            for msg in dyn_warnings:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_DYNAMIC_SQL_REVIEW_NOTE",
                        msg,
                        statement.location,
                    )
                )
            if dyn_sql is None:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_DYNAMIC_SQL_REQUIRES_REVIEW",
                        "PL/pgSQL EXECUTE statement could not be mapped to T-SQL sp_executesql.",
                        statement.location,
                    )
                )
                converted.metadata["conversion_status"] = "unsupported"
            else:
                converted.metadata["mssql_sql"] = dyn_sql

        # 7. OUTPUT / EXCEPTION (RAISE NOTICE / RAISE EXCEPTION)
        elif statement.statement_type in {StatementKind.OUTPUT, StatementKind.EXCEPTION}:
            if statement.statement_type == StatementKind.EXCEPTION and attributes.get(
                "handler_type"
            ) == "PG_EXCEPTION":
                self.warnings.append(
                    self._warning(
                        "POSTGRES_EXCEPTION_REQUIRES_REVIEW",
                        "PL/pgSQL EXCEPTION handler could not be mapped.",
                        statement.location,
                    )
                )
                converted.metadata["conversion_status"] = "unsupported"
            elif isinstance(source_sql, str):
                level = str(attributes.get("raise_level") or "EXCEPTION").upper()
                output_mapping = None
                if level != "EXCEPTION":
                    output_mapping = self.output_mappings.get(f"RAISE {level}")
                    if output_mapping is None:
                        output_mapping = self.output_mappings.get("RAISE NOTICE")
                    if (
                        output_mapping is None
                        or str(output_mapping.get("handler_name", "")).casefold()
                        != "print_handler"
                    ):
                        self.warnings.append(
                            self._warning(
                                "POSTGRES_RAISE_MAPPING_MISSING",
                                f"No supported database OUTPUT mapping was found for RAISE {level}.",
                                statement.location,
                            )
                        )
                        converted.metadata["conversion_status"] = "unsupported"
                        return converted
                    output_target = str(output_mapping.get("target", "")).strip()
                else:
                    output_target = None
                raise_sql, raise_warnings, blocking = convert_raise_statement(
                    source_sql,
                    attributes,
                    variable_names=self.variable_names,
                    translate_expression=lambda expr: self._translate_expression(
                        self._replace_error_diagnostics(expr, inside_exception_handler),
                        False,
                    ),
                    inside_exception_handler=inside_exception_handler,
                    output_target=output_target,
                    output_options=(
                        output_mapping.get("handler_options", {})
                        if output_mapping is not None
                        else None
                    ),
                )
                for w in raise_warnings:
                    warning = self._warning(
                        w["code"], w["message"], statement.location
                    )
                    warning["blocking"] = blocking
                    self.warnings.append(warning)
                if blocking or raise_sql is None:
                    converted.metadata["conversion_status"] = "unsupported"
                else:
                    converted.metadata["mssql_sql"] = raise_sql
                    if output_mapping is not None:
                        converted.metadata["output_mapping"] = output_mapping

        # 8. IF / LOOP / BREAK / CONTINUE conditions
        if statement.statement_type == StatementKind.IF:
            cond = attributes.get("condition")
            if isinstance(cond, str) and cond.strip():
                attributes["condition"] = self.control_flow_converter.convert_condition_with_found(
                    self._replace_error_diagnostics(cond, inside_exception_handler),
                    last_found_source,
                    self.warnings,
                    statement.location,
                )
        elif statement.statement_type == StatementKind.LOOP:
            loop_type = str(attributes.get("loop_type", "")).upper()
            if loop_type == "WHILE":
                cond = attributes.get("condition")
                if isinstance(cond, str) and cond.strip():
                    translated_cond = self.control_flow_converter.convert_condition_with_found(
                        self._replace_error_diagnostics(cond, inside_exception_handler),
                        last_found_source,
                        self.warnings,
                        statement.location,
                    )
                    attributes["condition"] = translated_cond
                    attributes["mssql_condition"] = translated_cond
            elif loop_type == "LOOP":
                attributes["mssql_condition"] = "1 = 1"
            elif loop_type in {"FOR", "FOREACH"}:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_LOOP_REQUIRES_REVIEW",
                        f"PostgreSQL {loop_type} loop could not be automatically rewritten to a T-SQL WHILE/cursor loop.",
                        statement.location,
                    )
                )
                converted.metadata["conversion_status"] = "unsupported"
            else:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_LOOP_REQUIRES_REVIEW",
                        f"PostgreSQL loop type {loop_type!r} is not mapped.",
                        statement.location,
                    )
                )
                converted.metadata["conversion_status"] = "unsupported"
        elif statement.statement_type in {StatementKind.BREAK, StatementKind.CONTINUE}:
            cond = attributes.get("condition")
            if isinstance(cond, str) and cond.strip():
                translated_cond = self.control_flow_converter.convert_condition_with_found(
                    cond, last_found_source, self.warnings, statement.location
                )
                attributes["condition"] = translated_cond
                attributes["mssql_condition"] = translated_cond

        # 9. ASSIGNMENT
        elif statement.statement_type == StatementKind.ASSIGNMENT:
            target = str(attributes.get("target", "")).strip().strip('"')
            target_var = self.variable_names.get(target.casefold(), "@" + target.lstrip("@"))
            attributes["mssql_target"] = target_var
            target_type = self.variable_types.get(target.casefold(), "").upper()
            is_bit = target_type == "BIT"
            expr = attributes.get("expression")
            if isinstance(expr, str) and expr.strip():
                rewritten_expr = self._replace_error_diagnostics(
                    expr, inside_exception_handler
                )
                tsql_expr = self._translate_expression(rewritten_expr, is_bit)
                attributes["expression"] = tsql_expr
                attributes["mssql_sql"] = f"SET {target_var} = {tsql_expr}"

        # 10. RETURN
        elif statement.statement_type == StatementKind.RETURN:
            return_kind = str(attributes.get("return_kind", "RETURN")).upper()
            if return_kind in {"NEXT", "QUERY"}:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_RETURN_REQUIRES_REVIEW",
                        f"PostgreSQL RETURN {return_kind} is set-returning routine behavior and cannot be emitted as a T-SQL procedure RETURN.",
                        statement.location,
                    )
                )
                converted.metadata["conversion_status"] = "unsupported"
            elif attributes.get("value"):
                val_tsql = self._translate_expression(str(attributes["value"]), False)
                attributes["mssql_value"] = val_tsql
                converted.metadata["mssql_sql"] = f"RETURN {val_tsql}"

        # 11. Condition_expression RawExpression cleanup
        cond_expr = attributes.get("condition_expression")
        if isinstance(cond_expr, RawExpression):
            cond_expr.source_text = str(attributes.get("condition", cond_expr.source_text))
            cond_expr.metadata["expression_unclassified"] = False

        # Recurse into child bodies
        converted.body = self.convert_sequence(
            statement.body,
            inside_exception_handler=inside_exception_handler,
            last_found_source=last_found_source,
        )
        converted.else_body = self.convert_sequence(
            statement.else_body,
            inside_exception_handler=inside_exception_handler,
            last_found_source=last_found_source,
        )
        if isinstance(attributes.get("exception_handlers"), list):
            converted.attributes["exception_handlers"] = [
                self._convert_statement_with_context(item, True, last_found_source)
                for item in attributes["exception_handlers"]
                if isinstance(item, Statement)
            ]
        return converted

    def _convert_unsupported(
        self,
        statement: UnsupportedStatement,
        inside_exception_handler: bool,
        last_found_source: str,
    ) -> Statement:
        converted = deepcopy(statement)
        source_sql = str(
            statement.original_sql or statement.attributes.get("source_sql") or ""
        ).strip()

        # 1. Procedural CASE ... WHEN ... END CASE;
        if statement.parser_rule == "case_statement" or re.match(r"(?is)^CASE\b", source_sql):
            converted_case = self.control_flow_converter.convert_case_statement(
                statement, inside_exception_handler, last_found_source, self.warnings
            )
            if converted_case is not None:
                return converted_case

        # 2. GET [CURRENT|STACKED] DIAGNOSTICS
        if re.match(r"(?is)^GET\s+(?:(?:CURRENT|STACKED)\s+)?DIAGNOSTICS\b", source_sql):
            diag_sql, diag_warnings = convert_get_diagnostics(
                source_sql,
                self.variable_names,
                self.control_flow_mappings,
            )
            for w in diag_warnings:
                self.warnings.append(
                    self._warning(w["code"], w["message"], statement.location)
                )
            if diag_sql is not None:
                converted.metadata["mssql_sql"] = diag_sql
                converted.metadata["conversion_status"] = "mapped"
                return converted

        # 3. CREATE [TEMP] TABLE / DROP TABLE / TRUNCATE TABLE
        if re.match(r"(?is)^(?:CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE|DROP\s+TABLE|TRUNCATE\b)", source_sql):
            ddl_sql, ddl_warnings = convert_temp_table_or_ddl(
                source_sql,
                datatype_converter=self.datatype_converter,
                temp_table_names=self.temp_table_names,
                variable_names=self.variable_names,
                function_handlers=self.function_handlers,
                function_handler_options=self.function_handler_options,
                function_mappings=self.function_mappings,
                operator_mappings=self.operator_mappings,
                temp_table_lifecycle=self.temp_table_lifecycle,
            )
            for w in ddl_warnings:
                self.warnings.append(
                    self._warning(w["code"], w["message"], statement.location)
                )
            if ddl_sql is not None:
                converted.metadata["mssql_sql"] = ddl_sql
                converted.metadata["conversion_status"] = "mapped"
                return converted

        # 4. Generic DDL/DML fallback via SQLGlot
        if source_sql and not re.match(r"(?is)^(?:FOREACH|CASE)\b", source_sql):
            try:
                tsql = transpile_postgres_statement_to_tsql(
                    source_sql,
                    None,
                    variable_names=self.variable_names,
                    variable_types=self.variable_types,
                    function_handlers=self.function_handlers,
                    datatype_converter=self.datatype_converter,
                    function_handler_options=self.function_handler_options,
                    function_mappings=self.function_mappings,
                    operator_mappings=self.operator_mappings,
                    temp_table_names=self.temp_table_names,
                    time_zone_rules=self.time_zone_rules,
                )
                if tsql:
                    converted.metadata["mssql_sql"] = tsql
                    converted.metadata["conversion_status"] = "mapped_by_sqlglot"
                    return converted
            except SQLFragmentTranslationError:
                pass

        reason = (
            statement.metadata.get("unsupported_reason")
            or statement.attributes.get("unsupported_reason")
            or "PostgreSQL syntax was not parsed into supported common IR."
        )
        self.warnings.append(
            self._warning("UNSUPPORTED_POSTGRES_CONSTRUCT", str(reason), statement.location)
        )
        converted.metadata["conversion_status"] = "unsupported"
        return converted

    def _convert_dml_statement(
        self, statement: Statement, source_sql: str, converted: Statement
    ) -> str | None:
        # Handle PL/pgSQL `PERFORM ...`
        if statement.intent == "DISCARD_RESULT" or re.match(r"(?is)^\s*PERFORM\b", source_sql):
            return self._convert_perform(source_sql, statement.location)

        # Handle `SELECT ... INTO [STRICT] vars` / `SELECT ... INTO TEMP TABLE`
        if statement.statement_type == StatementKind.SELECT and re.search(
            r"(?is)\bINTO\b", source_sql
        ):
            try:
                strict_mapping = self.control_flow_mappings.get(
                    "ERROR_HANDLING", {}
                ).get("SELECT INTO STRICT", {})
                strict_metadata = (
                    strict_mapping.get("metadata", {})
                    if isinstance(strict_mapping, dict)
                    else {}
                )
                strict_options = (
                    strict_metadata.get("handler_options", {})
                    if isinstance(strict_metadata, dict)
                    else {}
                )
                into_sql, _ = convert_select_into_statement(
                    source_sql,
                    variable_names=self.variable_names,
                    function_handlers=self.function_handlers,
                    datatype_converter=self.datatype_converter,
                    function_handler_options=self.function_handler_options,
                    function_mappings=self.function_mappings,
                    operator_mappings=self.operator_mappings,
                    temp_table_names=self.temp_table_names,
                    strict_row_count_options=strict_options,
                )
                if into_sql is not None:
                    return into_sql
            except SQLFragmentTranslationError as exc:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_SQL_TRANSLATION_FAILED",
                        f"Could not safely translate PostgreSQL SELECT INTO: {exc}",
                        statement.location,
                    )
                )
                return None

        # Handle `INSERT/UPDATE/DELETE ... RETURNING ... INTO ...`
        if statement.statement_type in {
            StatementKind.INSERT,
            StatementKind.UPDATE,
            StatementKind.DELETE,
        } and re.search(r"(?is)\bRETURNING\b[\s\S]*\bINTO\b", source_sql):
            try:
                ret_into_sql = convert_dml_returning_into(
                    source_sql,
                    statement.statement_type.value.lower(),
                    variable_names=self.variable_names,
                    variable_types=self.variable_types,
                    generated_declarations=self.generated_declarations,
                    temp_counter=self._temp_counter,
                    function_handlers=self.function_handlers,
                    datatype_converter=self.datatype_converter,
                    function_handler_options=self.function_handler_options,
                    function_mappings=self.function_mappings,
                    operator_mappings=self.operator_mappings,
                    temp_table_names=self.temp_table_names,
                )
                if ret_into_sql is not None:
                    return ret_into_sql
            except SQLFragmentTranslationError as exc:
                self.warnings.append(
                    self._warning(
                        "POSTGRES_SQL_TRANSLATION_FAILED",
                        f"Could not safely translate PostgreSQL RETURNING INTO: {exc}",
                        statement.location,
                    )
                )
                return None

        return self._translate_sql(
            source_sql,
            statement.location,
            feature=statement.statement_type.value,
        )

    def _convert_perform(self, source_sql: str, location) -> str | None:
        expr_body = re.sub(r"(?is)^\s*PERFORM\s+", "", source_sql).strip().rstrip(";").strip()
        if not expr_body:
            return ""
        # Special case: PERFORM pg_sleep(n) -> WAITFOR DELAY
        sleep_match = re.fullmatch(r"(?is)PG_SLEEP\s*\(\s*(\d+(?:\.\d+)?)\s*\)", expr_body)
        if sleep_match:
            total_ms = int(round(float(sleep_match.group(1)) * 1000))
            secs, ms = divmod(total_ms, 1000)
            mins, secs = divmod(secs, 60)
            hrs, mins = divmod(mins, 60)
            if ms:
                delay_lit = f"{hrs:02d}:{mins:02d}:{secs:02d}.{ms:03d}"
            else:
                delay_lit = f"{hrs:02d}:{mins:02d}:{secs:02d}"
            return f"WAITFOR DELAY '{delay_lit}'"

        # Translate `SELECT <expr_body>` to T-SQL and discard via @__pg_discard so @@ROWCOUNT is preserved.
        try:
            tsql = transpile_postgres_statement_to_tsql(
                f"SELECT {expr_body}",
                "select",
                variable_names=self.variable_names,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_converter=self.datatype_converter,
                function_handler_options=self.function_handler_options,
                function_mappings=self.function_mappings,
                operator_mappings=self.operator_mappings,
                temp_table_names=self.temp_table_names,
                time_zone_rules=self.time_zone_rules,
            )
            ast = sqlglot.parse_one(tsql, read="tsql")
            if isinstance(ast, exp.Select) and ast.expressions:
                first_proj = ast.expressions[0]
                inner = first_proj.this if isinstance(first_proj, exp.Alias) else first_proj
                if isinstance(inner, exp.Star):
                    inner = exp.Literal.number(1)
                self._needs_discard_var = True
                ast.set(
                    "expressions",
                    [
                        exp.EQ(
                            this=exp.Parameter(this=exp.Var(this="__pg_discard")),
                            expression=inner.copy(),
                        )
                    ],
                )
                return ast.sql(dialect="tsql")
        except (SQLFragmentTranslationError, Exception) as exc:
            self.warnings.append(
                self._warning(
                    "POSTGRES_SQL_TRANSLATION_FAILED",
                    f"Could not translate PostgreSQL PERFORM statement: {exc}",
                    location,
                )
            )
            return None
        return None

    def _translate_sql(
        self,
        source: str,
        location,
        *,
        feature: str,
        warn_on_error: bool = True,
    ) -> str | None:
        cleaned = source.strip().rstrip(";")
        if not cleaned:
            return cleaned
        try:
            return transpile_postgres_statement_to_tsql(
                cleaned,
                feature.lower(),
                variable_names=self.variable_names,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_converter=self.datatype_converter,
                function_handler_options=self.function_handler_options,
                function_mappings=self.function_mappings,
                operator_mappings=self.operator_mappings,
                temp_table_names=self.temp_table_names,
                time_zone_rules=self.time_zone_rules,
            )
        except SQLFragmentTranslationError as exc:
            if warn_on_error:
                self.warnings.append(
                    self._warning(
                        getattr(exc, "code", "POSTGRES_SQL_TRANSLATION_FAILED"),
                        f"Could not safely translate PostgreSQL {feature}: {exc}",
                        location,
                    )
                )
            return None

    def _translate_expression(
        self, source: str, boolean_value_context: bool = False
    ) -> str:
        text = str(source or "").strip()
        if not text:
            return text
        try:
            return transpile_postgres_expression_to_tsql(
                text,
                variable_names=self.variable_names,
                variable_types=self.variable_types,
                function_handlers=self.function_handlers,
                datatype_converter=self.datatype_converter,
                function_handler_options=self.function_handler_options,
                function_mappings=self.function_mappings,
                operator_mappings=self.operator_mappings,
                boolean_value_context=boolean_value_context,
                time_zone_rules=self.time_zone_rules,
            )
        except SQLFragmentTranslationError as exc:
            self.warnings.append(
                self._warning(
                    getattr(exc, "code", "POSTGRES_EXPRESSION_TRANSLATION_FAILED"),
                    f"Could not safely translate PostgreSQL expression {text!r}: {exc}",
                    None,
                )
            )
            return text

    @staticmethod
    def _replace_error_diagnostics(text: str, inside_exception_handler: bool) -> str:
        """Rewrite PG SQLERRM / SQLSTATE tokens to T-SQL ERROR_MESSAGE() / ERROR_NUMBER()."""
        if not inside_exception_handler:
            return text
        result = re.sub(r"\bSQLERRM\b", "ERROR_MESSAGE()", text, flags=re.IGNORECASE)
        result = re.sub(
            r"\bSQLSTATE\b",
            "CAST(ERROR_NUMBER() AS NVARCHAR(20))",
            result,
            flags=re.IGNORECASE,
        )
        return result

    def _convert_call(self, source: str, location) -> str | None:
        match = re.fullmatch(
            r'(?is)\s*CALL\s+(?P<name>(?:"(?:""|[^"])+"|[\w$]+)(?:\s*\.\s*(?:"(?:""|[^"])+"|[\w$]+))*)\s*\((?P<arguments>[\s\S]*)\)\s*;?\s*',
            source,
        )
        if not match:
            self.warnings.append(
                self._warning(
                    "POSTGRES_CALL_REQUIRES_REVIEW",
                    "The PostgreSQL CALL form could not be parsed into a safe T-SQL EXEC statement.",
                    location,
                )
            )
            return None
        raw_args = match.group("arguments").strip()
        rendered_arguments: list[str] = []
        if raw_args:
            for arg_text in split_sql_commas(raw_args):
                named = re.fullmatch(
                    r'(?is)(?P<param>(?:"(?:""|[^"])+"|[\w$]+))\s*=>\s*(?P<val>[\s\S]+)',
                    arg_text,
                )
                if named:
                    param_name = self._plain_identifier(named.group("param"))
                    val_tsql = self._translate_expression(named.group("val"), False)
                    val_tsql = self._maybe_append_output(named.group("val"), val_tsql)
                    rendered_arguments.append(f"@{param_name.lstrip('@')} = {val_tsql}")
                else:
                    val_tsql = self._translate_expression(arg_text, False)
                    val_tsql = self._maybe_append_output(arg_text, val_tsql)
                    rendered_arguments.append(val_tsql)

        procedure_name = ".".join(
            self._quote_mssql_identifier(self._plain_identifier(part.strip()))
            for part in re.split(r"\s*\.\s*", match.group("name"))
        )
        suffix = " " + ", ".join(rendered_arguments) if rendered_arguments else ""
        return f"EXEC {procedure_name}{suffix}"

    def _maybe_append_output(self, raw_arg: str, tsql_arg: str) -> str:
        clean = raw_arg.strip().strip('"').casefold()
        mode = self.parameter_modes.get(clean, "")
        if mode in {"OUT", "INOUT"} and not tsql_arg.upper().endswith(" OUTPUT"):
            return f"{tsql_arg} OUTPUT"
        return tsql_arg

    def _convert_transaction(self, source: str, location) -> tuple[str | None, bool]:
        statement = " ".join(str(source).strip().rstrip(";").split())
        normalized = statement.upper()
        if normalized in {"COMMIT", "COMMIT WORK", "COMMIT TRANSACTION"}:
            return "COMMIT TRANSACTION", False
        if normalized in {"ROLLBACK", "ROLLBACK WORK", "ROLLBACK TRANSACTION"}:
            return "ROLLBACK TRANSACTION", False
        if normalized in {"BEGIN", "BEGIN WORK", "BEGIN TRANSACTION"}:
            return "BEGIN TRANSACTION", False
        start = re.fullmatch(r"(?is)START\s+TRANSACTION(?:\s+(.*))?", statement)
        if start:
            if start.group(1):
                self.warnings.append(
                    self._warning(
                        "POSTGRES_TRANSACTION_REQUIRES_REVIEW",
                        "PostgreSQL START TRANSACTION characteristics were mapped to BEGIN TRANSACTION; review isolation/read-only options.",
                        location,
                    )
                )
            return "BEGIN TRANSACTION", False
        rollback_to = re.fullmatch(
            r'(?is)ROLLBACK\s+(?:WORK\s+|TRANSACTION\s+)?TO\s+(?:SAVEPOINT\s+)?([\w\[\]"]+)',
            statement,
        )
        if rollback_to:
            sp_name = self._quote_mssql_identifier(
                self._plain_identifier(rollback_to.group(1))
            )
            return f"ROLLBACK TRANSACTION {sp_name}", False
        savepoint = re.fullmatch(r'(?is)SAVEPOINT\s+([\w\[\]"]+)', statement)
        if savepoint:
            sp_name = self._quote_mssql_identifier(
                self._plain_identifier(savepoint.group(1))
            )
            return f"SAVE TRANSACTION {sp_name}", False
        release = re.fullmatch(r'(?is)RELEASE\s+(?:SAVEPOINT\s+)?([\w\[\]"]+)', statement)
        if release:
            self.warnings.append(
                self._warning(
                    "POSTGRES_SAVEPOINT_RELEASE_OMITTED",
                    "T-SQL savepoints do not require RELEASE SAVEPOINT; statement was omitted.",
                    location,
                )
            )
            return None, True
        self.warnings.append(
            self._warning(
                "POSTGRES_TRANSACTION_REQUIRES_REVIEW",
                f"PostgreSQL transaction statement {statement!r} is not mapped.",
                location,
            )
        )
        return None, False

    def _convert_cursor_statement_details(
        self, source: str, location
    ) -> tuple[str, dict[str, str] | None] | None:
        statement = source.strip().rstrip(";").strip()
        open_for = re.fullmatch(
            r'(?is)OPEN\s+(?P<name>(?:"(?:""|[^"])+"|[\w$]+))'
            r"\s+FOR\s+(?P<query>.+)",
            statement,
        )
        if open_for:
            source_name = self._plain_identifier(open_for.group("name"))
            name_key = source_name.casefold()
            target_name = self.variable_names.get(name_key)
            parameter_mode = self.parameter_modes.get(name_key, "").upper()
            if (
                target_name is None
                or name_key not in self.cursor_output_parameters
                or parameter_mode not in {"OUT", "INOUT"}
            ):
                return None
            query = self._convert_data_modifying_cte_cursor_query(
                open_for.group("query"), location
            )
            if query is None:
                query = self._translate_sql(
                    open_for.group("query"),
                    location,
                    feature="cursor query",
                )
            if query is None:
                return None
            query = query.strip().rstrip(";")
            # PostgreSQL uses a refcursor to return this query. SQL Server
            # procedures return result sets directly, so emit the query itself.
            result_set = {"query": query, "source_parameter": source_name}
            return query, result_set

        open_close = re.fullmatch(
            r'(?is)(OPEN|CLOSE)\s+(?P<name>(?:"(?:""|[^"])+"|[\w$]+))',
            statement,
        )
        if open_close:
            operation = open_close.group(1).upper()
            name = self._quote_mssql_identifier(
                self._plain_identifier(open_close.group("name"))
            )
            return f"{operation} {name}", None

        fetch = re.fullmatch(
            r'(?is)FETCH\s+(?:(NEXT|PRIOR|FIRST|LAST|ABSOLUTE\s+[-+]?\d+|RELATIVE\s+[-+]?\d+)\s+)?(?:FROM\s+)?(?P<name>(?:"(?:""|[^"])+"|[\w$]+))(?:\s+INTO\s+(?P<targets>.+))?',
            statement,
        )
        if not fetch:
            return None
        direction = " ".join((fetch.group(1) or "NEXT").split()).upper()
        name = self._quote_mssql_identifier(self._plain_identifier(fetch.group("name")))
        result = f"FETCH {direction} FROM {name}"
        targets = fetch.group("targets")
        if targets:
            target_names = [part.strip() for part in split_sql_commas(targets)]
            if any(
                not re.fullmatch(r'(?is)(?:"(?:""|[^"])+"|[\w$]+)', part)
                for part in target_names
            ):
                return None
            rendered = [
                self.variable_names.get(
                    self._plain_identifier(target).casefold(),
                    "@" + self._plain_identifier(target).lstrip("@"),
                )
                for target in target_names
            ]
            result += " INTO " + ", ".join(rendered)
        return result, None

    def _convert_data_modifying_cte_cursor_query(
        self, source: str, location
    ) -> str | None:
        """Lower a cursor query with DML CTEs to table-variable OUTPUT capture."""
        try:
            expression = sqlglot.parse_one(source.strip().rstrip(";"), read="postgres")
        except sqlglot.errors.ParseError:
            return None

        if not isinstance(expression, exp.Select):
            return None
        with_clause = expression.args.get("with_")
        if not isinstance(with_clause, exp.With):
            return None

        dml_types = (exp.Merge, exp.Insert, exp.Update, exp.Delete)
        ctes = with_clause.expressions
        dml_ctes = [
            cte for cte in ctes if isinstance(cte.this, dml_types)
        ]
        if not dml_ctes:
            return None

        regular_ctes = [
            cte for cte in ctes if not isinstance(cte.this, dml_types)
        ]
        regular_cte_names = {
            str(cte.alias).casefold() for cte in regular_ctes if cte.alias
        }
        dml_cte_table_vars: dict[str, str] = {}
        declarations: list[str] = []
        dml_statements: list[str] = []

        for cte in dml_ctes:
            cte_name = str(cte.alias).casefold()
            if not cte_name:
                return None

            dml = cte.this
            returning = dml.args.get("returning")
            if not isinstance(returning, exp.Returning):
                return None

            output_columns: list[str] = []
            for item in returning.expressions:
                if isinstance(item, exp.Star):
                    return None
                name = item.alias_or_name
                if not name or name == "*":
                    return None
                output_columns.append(str(name))
            if len(output_columns) != len(
                {name.casefold() for name in output_columns}
            ):
                return None

            # Keep the source DML CTE name so the generated capture variable
            # remains recognizable in the emitted procedure (e.g. merge_result).
            table_var = re.sub(r"[^A-Za-z0-9_@#]", "_", cte_name).lstrip("@#")
            if not table_var or table_var[0].isdigit():
                table_var = "cte_" + table_var
            table_var = table_var[:128]
            dml_cte_table_vars[cte_name] = table_var

            dml_copy = dml.copy()
            for table in dml_copy.find_all(exp.Table):
                prior_var = dml_cte_table_vars.get(table.name.casefold())
                if prior_var is not None:
                    table.set("this", exp.to_identifier(prior_var))
                elif table.name.casefold() in regular_cte_names:
                    return None

            dml_sql = dml_copy.sql(dialect="postgres")
            translated_dml = self._translate_sql(
                dml_sql,
                location,
                feature="cursor query",
            )
            if translated_dml is None:
                return None
            try:
                dml_tsql = sqlglot.parse_one(translated_dml, read="tsql")
            except sqlglot.errors.ParseError:
                return None
            translated_returning = dml_tsql.args.get("returning")
            if not isinstance(translated_returning, exp.Returning):
                return None
            translated_returning.set("into", exp.Var(this=f"@{table_var}"))

            column_declarations = ", ".join(
                f"{self._quote_mssql_identifier(name)} SQL_VARIANT"
                for name in output_columns
            )
            declarations.append(
                f"DECLARE @{table_var} TABLE ({column_declarations})"
            )
            dml_statements.append(dml_tsql.sql(dialect="tsql"))

        outer_expression = expression.copy()
        if regular_ctes:
            with_clause = outer_expression.args["with_"]
            with_clause.set("expressions", regular_ctes)
        else:
            outer_expression.set("with_", None)

        placeholder_to_table_var = {
            table_var: table_var for table_var in dml_cte_table_vars.values()
        }
        for table in outer_expression.find_all(exp.Table):
            table_var = dml_cte_table_vars.get(table.name.casefold())
            if table_var is not None:
                table.set("this", exp.to_identifier(table_var))

        outer_tsql = self._translate_sql(
            outer_expression.sql(dialect="postgres"),
            location,
            feature="cursor query",
        )
        if outer_tsql is None:
            return None
        try:
            outer_tsql_ast = sqlglot.parse_one(outer_tsql, read="tsql")
        except sqlglot.errors.ParseError:
            return None
        for table in outer_tsql_ast.find_all(exp.Table):
            if table.name in placeholder_to_table_var:
                table.set("this", exp.Var(this=f"@{table.name}"))

        statements = declarations + dml_statements + [
            outer_tsql_ast.sql(dialect="tsql")
        ]
        return ";\n".join(statements)

    def _convert_cursor_statement(self, source: str, location) -> str | None:
        result = self._convert_cursor_statement_details(source, location)
        return result[0] if result is not None else None

    @staticmethod
    def _plain_identifier(value: str) -> str:
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            return value[1:-1].replace('""', '"')
        return value

    @staticmethod
    def _quote_mssql_identifier(value: str) -> str:
        return "[" + value.replace("]", "]]") + "]"

    @staticmethod
    def _warning(code: str, message: str, location) -> dict[str, object]:
        location_text = (
            f"{location.line}:{location.column}" if location is not None else "unknown"
        )
        return {"code": code, "message": message, "location": location_text}
