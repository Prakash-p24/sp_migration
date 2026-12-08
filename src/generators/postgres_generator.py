"""Generate PostgreSQL procedure SQL from PostgreSQL-target procedure IR."""

import re
from collections.abc import Iterable

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.statement_converter import build_variable_name_map
from src.generators.base_generator import BaseGenerator
from src.ir.enums import SelectIntent, StatementKind
from src.ir.procedure import (
    CursorDeclaration,
    Procedure,
    ProcedureParameter,
    VariableDeclaration,
)
from src.ir.statements import Statement, UnsupportedStatement


class PostgreSQLGenerationError(ValueError):
    """Raised when IR contains syntax that cannot be safely rendered yet."""


class PostgreSQLGenerator(BaseGenerator):
    """Render the supported common IR subset as a PL/pgSQL procedure."""

    def generate(self, node: Procedure) -> str:
        if not isinstance(node, Procedure):
            raise PostgreSQLGenerationError("PostgreSQLGenerator expects a Procedure IR node.")
        if node.header.target_dialect.lower() != "postgres":
            raise PostgreSQLGenerationError("The input IR is not targeted at PostgreSQL.")
        self._syntax_rules = (
            node.metadata.get("conversion_mappings", {}).get("available", {}).get("syntax_rules", {})
        )
        self._datatype_converter = MSSQLDataTypeConverter(
            node.metadata.get("conversion_mappings", {})
            .get("available", {})
            .get("data_types", {})
        )
        conversion_warnings = node.metadata.get("warnings", [])
        blocking_warnings = [
            warning
            for warning in conversion_warnings
            if warning.get("code") in {
                "TYPE_MAPPING_NOT_FOUND",
                "NO_DATA_TYPE_MAPPINGS_FOUND",
                "TABLE_VARIABLE_REQUIRES_REVIEW",
                "GLOBAL_TEMP_TABLE_REQUIRES_REVIEW",
                "STATEMENT_NOT_MAPPED",
                "FUNCTION_HANDLER_NOT_FOUND",
                "FUNCTION_HANDLER_REQUIRES_REVIEW",
                "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                "DATABASE_MAPPING_REQUIRES_REVIEW",
                "OUTPUT_MAPPING_NOT_FOUND",
                "OUTPUT_SEMANTIC_TRANSLATION_FAILED",
            }
        ]
        if blocking_warnings:
            details = sorted({
                ": ".join(
                    part
                    for part in (
                        item.get("code", ""),
                        item.get("construct", ""),
                        item.get("message", ""),
                    )
                    if part
                )
                for item in blocking_warnings
            })
            raise PostgreSQLGenerationError(
                "Cannot safely generate SQL while conversion warnings remain: "
                + "; ".join(details)
            )
        node.parameters = [
            parameter
            for parameter in node.parameters
            if parameter.metadata.get("generated_by") != "postgres_generator"
        ]
        result_cursors = self._allocate_result_cursors(node)
        self.generated_result_cursors = result_cursors
        for name in result_cursors:
            node.parameters.append(
                ProcedureParameter(
                    name=name,
                    data_type="refcursor",
                    mode="INOUT",
                    metadata={
                        "generated_by": "postgres_generator",
                        "reason": "return a source SQL result set",
                    },
                )
            )
        self._variable_names = build_variable_name_map(
            node.parameters, node.declarations
        )
        table_variables = [
            item
            for item in node.declarations
            if isinstance(item, VariableDeclaration)
            and item.metadata.get("declaration_kind") == "TABLE_VARIABLE"
        ]
        self._result_cursors = iter(result_cursors)
        # A result cursor remains open after CALL so the caller can fetch it.
        # Temporary tables used by that query must live until transaction end.
        self._has_opened_result_cursor = False

        parameters = [self._render_parameter(item) for item in node.parameters]
        signature = ",\n    ".join(parameters)
        procedure_name = self._qualified_name(node.header.schema, node.header.procedure_name)

        lines = [f"CREATE OR REPLACE PROCEDURE {procedure_name}("]
        if signature:
            lines.append(f"    {signature}")
        lines.extend([")", "LANGUAGE plpgsql", "AS $sp_migration$"])
        declarations = self._render_declarations(node, indent=1)
        if declarations:
            lines.append("DECLARE")
            lines.extend(declarations)
        lines.append("BEGIN")
        for item in table_variables:
            lines.extend(self._render_table_variable_setup(item, indent=1))

        # A single source-level procedure block can serve as PL/pgSQL's required
        # outer block. Keep nested BLOCK nodes rendered normally inside it.
        body_statements = node.body
        if len(node.body) == 1 and node.body[0].statement_type == StatementKind.BLOCK:
            body_statements = node.body[0].body

        body_lines = self._render_statements(body_statements, indent=1)
        if body_lines:
            lines.extend(body_lines)
        else:
            lines.append("    NULL;")
        lines.extend(["END;", "$sp_migration$;"])
        return "\n".join(lines)

    def _render_table_variable_setup(
        self, declaration: VariableDeclaration, indent: int
    ) -> list[str]:
        target_name = self._variable_names[declaration.name.casefold()]
        columns = declaration.metadata.get("columns", [])
        if not columns or any(not item.get("target_data_type") for item in columns):
            raise PostgreSQLGenerationError(
                f"Table variable {declaration.name} has an unmapped or empty column definition."
            )
        rendered_columns = []
        for column in columns:
            name = self._table_variable_column_name(column)
            rendered_columns.append(f"{name} {column['target_data_type']}")
        pad = "    " * indent
        table = self._quote(target_name)
        return [
            pad + f"DROP TABLE IF EXISTS pg_temp.{table};",
            pad
            + f"CREATE TEMP TABLE {table} "
            + f"({', '.join(rendered_columns)}) ON COMMIT DROP;",
        ]

    def _table_variable_column_name(self, column: dict) -> str:
        name = str(column.get("name", "")).strip()
        if name.startswith("[") and name.endswith("]"):
            name = name[1:-1].replace("]]", "]")
        elif name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('""', '"')
        if not name or "\x00" in name:
            raise PostgreSQLGenerationError(
                f"Table-variable column {column.get('name')!r} cannot be emitted safely."
            )
        if column.get("quoted"):
            return '"' + name.replace('"', '""') + '"'
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", name):
            raise PostgreSQLGenerationError(
                f"Table-variable column {column.get('name')!r} cannot be emitted safely."
            )
        return self._quote(name.lower())

    def _render_parameter(self, parameter) -> str:
        mode = parameter.mode.upper()
        if mode not in {"IN", "OUT", "INOUT"}:
            raise PostgreSQLGenerationError(
                f"Unsupported parameter mode {parameter.mode!r} for {parameter.name}."
            )
        if not parameter.data_type:
            raise PostgreSQLGenerationError(
                f"Parameter {parameter.name} has no converted PostgreSQL data type."
            )
        target_name = self._variable_names.get(
            parameter.name.casefold(), parameter.name.lower()
        )
        rendered = f"{mode} {self._quote(target_name)} {parameter.data_type}"
        if parameter.default_value:
            if mode == "OUT":
                raise PostgreSQLGenerationError(
                    f"OUT parameter {parameter.name} cannot have a default value in PostgreSQL."
                )
            rendered += f" DEFAULT {self._fragment(parameter.default_value)}"
        return rendered

    def _render_declarations(self, node: Procedure, indent: int) -> list[str]:
        declarations = []
        for item in node.declarations:
            if isinstance(item, VariableDeclaration):
                if item.metadata.get("declaration_kind") == "TABLE_VARIABLE":
                    continue
                if not item.data_type:
                    raise PostgreSQLGenerationError(
                        f"Variable {item.name} has no converted PostgreSQL data type."
                    )
                target_name = self._variable_names.get(item.name.casefold(), item.name.lower())
                line = f"{self._quote(target_name)} {item.data_type}"
                if item.initial_value is not None:
                    line += f" := {self._fragment(item.initial_value)}"
                declarations.append("    " * indent + line + ";")
            elif isinstance(item, CursorDeclaration):
                target_name = self._variable_names.get(item.name.casefold(), item.name.lower())
                declarations.append("    " * indent + f"{self._quote(target_name)} refcursor;")
            else:
                raise PostgreSQLGenerationError(
                    f"Unsupported declaration node: {type(item).__name__}."
                )
        return declarations

    def _render_statements(self, statements: Iterable[Statement], indent: int) -> list[str]:
        output: list[str] = []
        for statement in statements:
            output.extend(self._render_statement(statement, indent))
        return output

    def _render_statement(self, statement: Statement, indent: int) -> list[str]:
        if statement.metadata.get("skip_generation"):
            return []
        if statement.metadata.get("semantic_function_translation_failed"):
            reason = statement.metadata.get("sqlglot_fallback_reason")
            detail = f" Details: {reason}" if reason else ""
            raise PostgreSQLGenerationError(
                "A mapped SQL Server function could not be translated safely; "
                "the source expression cannot be used as a PostgreSQL fallback." + detail
            )
        if isinstance(statement, UnsupportedStatement):
            translated = statement.metadata.get("postgres_sql")
            if translated is not None:
                return self._format_sql_statement(translated, "    " * indent)
            rule = statement.parser_rule or statement.statement_type.value
            raise PostgreSQLGenerationError(
                f"Cannot generate PostgreSQL for unsupported MSSQL syntax ({rule}) "
                f"at {self._location(statement)}."
            )

        pad = "    " * indent
        attrs = statement.attributes
        kind = statement.statement_type

        if kind == StatementKind.BLOCK:
            inner = self._render_statements(statement.body, indent + 1)
            return [pad + "BEGIN", *(inner or ["    " * (indent + 1) + "NULL;"]), pad + "END;"]
        if kind == StatementKind.DECLARE:
            # Variable declarations are emitted in the procedure DECLARE section.
            return []
        if kind == StatementKind.SELECT:
            sql = self._render_select(statement)
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.UPDATE:
            sql = self._render_dml(statement, lambda: self._render_update_from_ir(attrs))
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.DELETE:
            sql = self._render_dml(statement, lambda: self._render_delete_from_ir(attrs))
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.INSERT:
            sql = self._render_dml(statement, lambda: self._render_insert_from_ir(attrs))
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.MERGE:
            postgres_sql = statement.metadata.get("postgres_sql")
            if postgres_sql and re.search(r"\bRETURNING\b", postgres_sql, re.IGNORECASE):
                try:
                    cursor_name = next(self._result_cursors)
                except StopIteration as exc:
                    raise PostgreSQLGenerationError(
                        "No result cursor was allocated for MERGE OUTPUT."
                    ) from exc
                sql = (
                    f"OPEN {self._quote(cursor_name)} FOR\n"
                    "    WITH merge_result AS (\n"
                    f"        {postgres_sql}\n"
                    "    )\n"
                    "    SELECT * FROM merge_result"
                )
                self._has_opened_result_cursor = True
            else:
                sql = self._render_dml(
                    statement, lambda: self._render_merge_from_ir(attrs)
                )
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.IF:
            condition = attrs.get("condition")
            if not condition:
                raise PostgreSQLGenerationError("IF IR has no condition.")
            result = [pad + f"IF {self._fragment(str(condition))} THEN"]
            result.extend(self._render_statements(statement.body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            if statement.else_body:
                result.append(pad + "ELSE")
                result.extend(self._render_statements(statement.else_body, indent + 1))
            result.append(pad + "END IF;")
            return result
        if kind == StatementKind.LOOP:
            if attrs.get("loop_type") != "WHILE":
                raise PostgreSQLGenerationError(
                    f"Unsupported loop type {attrs.get('loop_type')!r}."
                )
            result = [pad + f"WHILE {self._fragment(str(attrs.get('condition', 'TRUE')))} LOOP"]
            result.extend(self._render_statements(statement.body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END LOOP;")
            return result
        if kind == StatementKind.EXCEPTION and attrs.get("handler_type") == "TRY_CATCH":
            result = [pad + "BEGIN"]
            result.extend(self._render_statements(statement.body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "EXCEPTION WHEN OTHERS THEN")
            catch_body = attrs.get("catch_body", [])
            result.extend(self._render_statements(catch_body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END;")
            return result
        if kind == StatementKind.ASSIGNMENT:
            mapped_sql = statement.metadata.get("postgres_sql")
            if mapped_sql is not None:
                return self._format_sql_statement(mapped_sql, pad)
            sql = str(attrs.get("source_sql", "")).strip().rstrip(";")
            match = re.fullmatch(r"SET\s+(@?[\w$]+)\s*=\s*(.+)", sql, re.IGNORECASE | re.DOTALL)
            if not match:
                raise PostgreSQLGenerationError(f"Cannot translate SET statement: {sql}")
            target = self._target_variable(match.group(1).removeprefix("@"))
            return [pad + f"{target} := {self._fragment(match.group(2))};"]
        if kind == StatementKind.CALL:
            return [pad + self._render_call(str(attrs.get("source_sql", ""))) + ";"]
        if kind == StatementKind.OUTPUT:
            mapping = statement.metadata.get("output_mapping", {})
            if mapping.get("handler_name", "").casefold() != "print_handler":
                raise PostgreSQLGenerationError(
                    "The configured output handler for PRINT is not supported."
                )
            target = mapping.get("target", "")
            if not re.fullmatch(r"RAISE\s+NOTICE", target, re.IGNORECASE):
                raise PostgreSQLGenerationError(
                    f"Unsupported PostgreSQL output target for PRINT: {target!r}."
                )
            message = attrs.get("postgres_message")
            if not isinstance(message, str) or not message:
                raise PostgreSQLGenerationError("PRINT IR has no translated message.")
            return [pad + f"{target} '%', {self._fragment(message)};"]
        if kind == StatementKind.TRANSACTION:
            return [pad + self._render_transaction(str(attrs.get("source_sql", ""))) + ";"]
        if kind == StatementKind.RETURN:
            if attrs.get("value"):
                raise PostgreSQLGenerationError(
                    "A PostgreSQL procedure cannot return a scalar value; map it to an OUT parameter first."
                )
            return [pad + "RETURN;"]
        if kind in {StatementKind.BREAK, StatementKind.CONTINUE}:
            return [pad + ("EXIT;" if kind == StatementKind.BREAK else "CONTINUE;")]
        if kind == StatementKind.TEMPORARY_OBJECT:
            rendered = self._render_temp_object(str(attrs.get("source_sql", "")))
            return [pad + rendered + ";"] if rendered else []
        if kind in {StatementKind.CURSOR, StatementKind.DYNAMIC_SQL, StatementKind.GOTO, StatementKind.OTHER, StatementKind.HANDLER}:
            raise PostgreSQLGenerationError(
                f"PostgreSQL rendering for {kind.value} has not been implemented."
            )
        raise PostgreSQLGenerationError(f"Unknown IR statement type: {kind!r}.")

    def _render_select(self, statement: Statement) -> str:
        attrs = statement.attributes
        original_sql = statement.original_sql or ""
        sqlglot_sql = statement.metadata.get("postgres_sql")
        if sqlglot_sql is None and (
            attrs.get("top_percent") or attrs.get("top_with_ties")
        ):
            raise PostgreSQLGenerationError(
                "TOP PERCENT and TOP WITH TIES need additional ordering semantics and are not yet generated."
            )
        if sqlglot_sql is None and attrs.get("has_cte"):
            raise PostgreSQLGenerationError(
                "SQLGlot could not translate a SELECT with a CTE; the IR fallback would omit the CTE."
            )
        if sqlglot_sql is None and re.search(
            r"\b(OPTION|UNION|EXCEPT|INTERSECT|APPLY|PIVOT|UNPIVOT)\b",
            original_sql,
            re.IGNORECASE,
        ):
            raise PostgreSQLGenerationError(
                "SQLGlot could not translate a SELECT feature that is not represented completely in the IR."
            )
        intent = statement.intent or attrs.get("intent")
        if intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            sql = self._render_select_from_ir(statement, intent)
        else:
            sql = self._render_dml(
                statement,
                lambda: self._render_select_from_ir(statement, intent),
            )

        if intent == SelectIntent.INTO_TABLE.value:
            into_target = str(attrs.get("into") or "").strip()
            if not into_target:
                raise PostgreSQLGenerationError("SELECT INTO IR has no target table.")
            if into_target.startswith("#"):
                target = self._quote(into_target[1:])
                prefix = "CREATE TEMP TABLE"
                commit_clause = " ON COMMIT DROP"
            else:
                target = self._render_table(into_target)
                prefix = "CREATE TABLE"
                commit_clause = ""
            sql = f"{prefix} {target}{commit_clause} AS\n{sql.rstrip().rstrip(';')}"

        if intent == SelectIntent.RESULT_SET.value:
            try:
                cursor_name = next(self._result_cursors)
            except StopIteration as exc:
                raise PostgreSQLGenerationError("No result cursor was allocated for SELECT.") from exc
            sql = f"OPEN {self._quote(cursor_name)} FOR\n    {sql}"
            self._has_opened_result_cursor = True
        return sql

    def _render_select_from_ir(self, statement: Statement, intent: str | None) -> str:
        attrs = statement.attributes
        columns = attrs.get("columns", [])
        if not columns:
            raise PostgreSQLGenerationError("SELECT IR has no columns.")
        rendered_columns = ", ".join(self._render_column(item) for item in columns)
        sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "") + rendered_columns

        if intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            assignments = [item for item in columns if item.get("kind") == "VARIABLE_ASSIGNMENT"]
            if not assignments:
                raise PostgreSQLGenerationError("SELECT variable assignment has no targets.")
            sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "")
            sql += ", ".join(
                self._fragment(str(item.get("expression") or ""))
                for item in assignments
            )
            targets = ", ".join(
                self._target_variable(str(item["target"]).removeprefix("@"))
                for item in assignments
            )
            sql += f" INTO {targets}"

        from_clause = attrs.get("from")
        if from_clause:
            sql += "\n    FROM " + self._render_table(from_clause)
        for join in attrs.get("joins", []):
            join_type = str(join.get("type", "INNER")).upper()
            if join_type == "UNSUPPORTED":
                raise PostgreSQLGenerationError(
                    f"Unsupported JOIN form cannot be generated: {join.get('source_sql', '')}"
                )
            if join_type == "CROSS":
                sql += f"\n    CROSS JOIN {self._render_table(join.get('table'))}"
                continue
            if join_type not in {"INNER", "LEFT", "RIGHT", "FULL"}:
                raise PostgreSQLGenerationError(
                    f"Unsupported JOIN type in SELECT IR: {join_type}"
                )
            table = self._render_table(join.get("table"))
            condition = join.get("condition")
            if not condition:
                raise PostgreSQLGenerationError(f"{join_type} JOIN IR has no ON condition.")
            sql += f"\n    {join_type} JOIN {table} ON {self._fragment(str(condition))}"
        if attrs.get("where"):
            sql += "\n    WHERE " + self._fragment(str(attrs["where"]))
        if attrs.get("group_by"):
            sql += "\n    GROUP BY " + ", ".join(self._fragment(str(item)) for item in attrs["group_by"])
        if attrs.get("having"):
            sql += "\n    HAVING " + self._fragment(str(attrs["having"]))
        if attrs.get("order_by"):
            sql += "\n    ORDER BY " + ", ".join(self._fragment(str(item)) for item in attrs["order_by"])
        if attrs.get("top_limit") is not None:
            row_limit_keyword = self._syntax_rules.get("TOP") or self._syntax_rules.get("top")
            if not row_limit_keyword:
                raise PostgreSQLGenerationError(
                    "No active database syntax mapping was found for MSSQL TOP."
                )
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_ ]*", row_limit_keyword):
                raise PostgreSQLGenerationError(
                    "The database syntax mapping for TOP contains an invalid target keyword."
                )
            limit = self._fragment(str(attrs["top_limit"]))
            if not re.fullmatch(r"(?:\d+|\"[A-Za-z_][\w$]*\")", limit):
                raise PostgreSQLGenerationError(
                    "TOP count must be a numeric literal or a simple PL/pgSQL variable."
                )
            sql += f"\n    {row_limit_keyword} {limit}"
        return sql

    @staticmethod
    def _format_sql_statement(sql: str, pad: str) -> list[str]:
        return [pad + sql.replace("\n", "\n" + pad).rstrip().rstrip(";") + ";"]

    def _render_dml(self, statement: Statement, fallback) -> str:
        """Use the converted SQL fragment when present, otherwise render the IR."""
        postgres_sql = statement.metadata.get("postgres_sql")
        if postgres_sql is not None:
            if statement.statement_type == StatementKind.UPDATE:
                postgres_sql = self._unqualify_update_targets(postgres_sql)
            return postgres_sql
        self._ensure_ir_fallback_safe(statement)
        return fallback()

    @staticmethod
    def _unqualify_update_targets(sql: str) -> str:
        """Remove relation qualifiers from PostgreSQL UPDATE assignment targets."""
        try:
            import sqlglot
            from sqlglot import exp

            expression = sqlglot.parse_one(sql, read="postgres")
            if not isinstance(expression, exp.Update):
                return sql
            for assignment in expression.expressions:
                target = assignment.this
                if isinstance(target, exp.Column):
                    target.set("db", None)
                    target.set("catalog", None)
                    target.set("table", None)
            return expression.sql(dialect="postgres")
        except Exception as exc:
            raise PostgreSQLGenerationError(
                "Could not safely normalize UPDATE assignment targets in translated PostgreSQL SQL."
            ) from exc

    def _ensure_ir_fallback_safe(self, statement: Statement) -> None:
        """Reject source clauses the current IR renderer would otherwise omit."""
        source_sql = statement.original_sql or ""
        if statement.statement_type == StatementKind.MERGE:
            reason = statement.metadata.get("sqlglot_fallback_reason")
            detail = f" SQLGlot reason: {reason}" if reason else ""
            raise PostgreSQLGenerationError(
                "The IR renderer cannot safely translate this MERGE statement." + detail
            )
        unsupported = {
            StatementKind.UPDATE: r"\b(OUTPUT|FROM|OPTION)\b",
            StatementKind.DELETE: r"\b(OUTPUT|JOIN|TOP|OPTION)\b",
            StatementKind.INSERT: r"\b(OUTPUT|EXEC|OPTION)\b",
        }.get(statement.statement_type)
        if unsupported and re.search(unsupported, source_sql, re.IGNORECASE | re.DOTALL):
            reason = statement.metadata.get("sqlglot_fallback_reason")
            detail = f" SQLGlot reason: {reason}" if reason else ""
            raise PostgreSQLGenerationError(
                f"The IR renderer cannot safely translate this {statement.statement_type.value} statement.{detail}"
            )

    def _render_update_from_ir(self, attrs: dict) -> str:
        table = self._render_table(attrs.get("table"))
        assignments = attrs.get("set", {})
        if not assignments:
            raise PostgreSQLGenerationError("UPDATE IR has no SET assignments.")
        set_clause = ", ".join(
            # PostgreSQL does not allow the target table or its alias to
            # qualify a column on the left side of SET (although qualifiers
            # remain valid in the right side and in WHERE/FROM clauses).
            f"{self._identifier_path(str(key).rsplit('.', 1)[-1])} = {self._fragment(str(value))}"
            for key, value in assignments.items()
        )
        sql = f"UPDATE {table} SET {set_clause}"
        if attrs.get("where"):
            sql += f" WHERE {self._fragment(str(attrs['where']))}"
        return sql

    def _render_delete_from_ir(self, attrs: dict) -> str:
        sql = f"DELETE FROM {self._render_table(attrs.get('table'))}"
        if attrs.get("where"):
            sql += f" WHERE {self._fragment(str(attrs['where']))}"
        return sql

    def _render_insert_from_ir(self, attrs: dict) -> str:
        table = self._render_table(attrs.get("table"))
        columns = attrs.get("columns")
        values = attrs.get("values_or_query")
        if not values:
            raise PostgreSQLGenerationError("INSERT IR is missing values or a query.")
        columns_sql = self._render_insert_columns(str(columns)) if columns else ""
        return (
            f"INSERT INTO {table}"
            f"{(' ' + columns_sql) if columns_sql else ''} {self._fragment(str(values))}"
        )

    @staticmethod
    def _render_merge_from_ir(attrs: dict) -> str:
        raise PostgreSQLGenerationError(
            "SQLGlot could not translate MERGE and no IR-based MERGE renderer is available."
        )

    def _allocate_result_cursors(self, node: Procedure) -> list[str]:
        used = {parameter.name.lower() for parameter in node.parameters}
        used.update(
            item.name.lower()
            for item in node.declarations
            if hasattr(item, "name") and item.name
        )
        result = []
        for index, statement in enumerate(self._walk_statements(node.body), start=1):
            is_result_select = statement.statement_type == StatementKind.SELECT and (
                statement.intent or statement.attributes.get("intent")
            ) == SelectIntent.RESULT_SET.value
            merge_sql = statement.metadata.get("postgres_sql")
            is_merge_output = (
                statement.statement_type == StatementKind.MERGE
                and isinstance(merge_sql, str)
                and re.search(r"\bRETURNING\b", merge_sql, re.IGNORECASE)
            )
            if is_result_select or is_merge_output:
                name = f"p_migration_result_{index}"
                while name.lower() in used:
                    name += "_"
                used.add(name.lower())
                result.append(name)
        return result

    def _walk_statements(self, statements):
        for statement in statements:
            yield statement
            yield from self._walk_statements(statement.body)
            yield from self._walk_statements(statement.else_body)
            yield from self._walk_statements(statement.attributes.get("catch_body", []))

    def _render_column(self, column) -> str:
        kind = column.get("kind")
        if kind == "COLUMN":
            rendered = self._identifier_path(column.get("name", ""))
            if column.get("table"):
                rendered = self._identifier_path(column["table"]) + "." + rendered
        elif kind == "EXPRESSION":
            rendered = self._fragment(str(column.get("source_text", "")))
        elif kind == "VARIABLE_ASSIGNMENT":
            return self._fragment(str(column.get("expression") or ""))
        elif kind == "STAR":
            return "*"
        else:
            raise PostgreSQLGenerationError(f"Unsupported SELECT column node: {kind!r}.")

        if column.get("alias"):
            rendered += " AS " + self._quote(column["alias"])
        return rendered

    def _render_table(self, table) -> str:
        if isinstance(table, dict):
            if table.get("kind") == "TABLE":
                name = self._qualified_name(table.get("schema"), table.get("name", ""))
                if table.get("alias"):
                    name += " AS " + self._quote(table["alias"])
                return name
            if table.get("kind") == "RAW":
                return self._fragment(str(table.get("source_sql", "")))
        if isinstance(table, str):
            return self._identifier_path(table)
        raise PostgreSQLGenerationError("Table reference is missing or malformed in IR.")

    def _render_insert_columns(self, columns: str) -> str:
        values = columns.strip()
        if values.startswith("(") and values.endswith(")"):
            names = [item.strip() for item in values[1:-1].split(",")]
            return "(" + ", ".join(self._identifier_path(item) for item in names) + ")"
        return self._fragment(values)

    def _render_call(self, source_sql: str) -> str:
        match = re.fullmatch(
            r"\s*EXEC(?:UTE)?\s+([\w.\[\]]+)\s*(.*?)\s*;?\s*",
            source_sql,
            re.IGNORECASE | re.DOTALL,
        )
        if not match:
            raise PostgreSQLGenerationError(f"Cannot translate EXEC statement: {source_sql}")
        procedure = self._identifier_path(match.group(1))
        raw_args = match.group(2).strip()
        args = []
        if raw_args:
            for value in raw_args.split(","):
                value = re.sub(r"^\s*@?\w+\s*=\s*", "", value).strip()
                args.append(self._fragment(value))
        return f"CALL {procedure}({', '.join(args)})"

    def _render_transaction(self, source_sql: str) -> str:
        normalized = re.sub(r"\s+", " ", source_sql.strip().rstrip(";")).upper()
        match = re.fullmatch(r"(?:BEGIN|COMMIT|ROLLBACK)(?: TRAN(?:SACTION)?)?(?: (\w+))?", normalized)
        if not match:
            raise PostgreSQLGenerationError(f"Cannot translate transaction statement: {source_sql}")
        if normalized.startswith("BEGIN"):
            return "-- Transaction scope is controlled by the PostgreSQL CALL context"
        if normalized.startswith("COMMIT"):
            return "COMMIT"
        return "ROLLBACK" + (f" TO SAVEPOINT {self._quote(match.group(1))}" if match.group(1) else "")

    def _render_temp_object(self, source_sql: str) -> str:
        sql = self._fragment(source_sql)
        if re.match(
            r"\s*(?:CREATE|DROP)\s+TABLE\s+(?:IF\s+EXISTS\s+)?##",
            sql,
            re.IGNORECASE,
        ):
            raise PostgreSQLGenerationError(
                "SQL Server global temporary tables (##name) have no direct PostgreSQL equivalent. "
                "Choose and implement an explicit shared-table lifecycle before generation."
            )
        create_temp = re.match(r"\s*CREATE\s+TABLE\s+#", sql, re.IGNORECASE)
        drop_temp = re.match(r"\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#", sql, re.IGNORECASE)
        if drop_temp and self._has_opened_result_cursor:
            # The open refcursor may still be reading this relation after the
            # procedure returns. ON COMMIT DROP below performs the cleanup
            # after the caller fetches and closes the cursor.
            return ""
        if re.match(r"\s*DROP\s+TABLE\b", sql, re.IGNORECASE) and not drop_temp:
            # SQL Server's single-statement DROP TABLE form is also valid in
            # PostgreSQL. _fragment above still converts bracketed identifiers.
            return sql.rstrip().rstrip(";")
        if create_temp:
            sql = self._map_temp_table_types(sql)
        sql = re.sub(r"\bCREATE\s+TABLE\s+#", "CREATE TEMP TABLE ", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\bDROP\s+TABLE\s+#", "DROP TABLE IF EXISTS ", sql, flags=re.IGNORECASE)
        if create_temp and not re.search(r"\bON\s+COMMIT\b", sql, re.IGNORECASE):
            sql = sql.rstrip().rstrip(";") + " ON COMMIT DROP"
        if sql == source_sql:
            raise PostgreSQLGenerationError(f"Cannot translate temporary object statement: {source_sql}")
        return sql.rstrip(";")

    def _map_temp_table_types(self, sql: str) -> str:
        """Apply seeded SQL Server type mappings in raw #temp table DDL."""
        pieces = re.split(r"('(?:''|[^'])*')", sql)
        type_pattern = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)(\s*\([^()]*\))?")
        for index in range(0, len(pieces), 2):
            def replace_type(match):
                source_type = match.group(1).strip()
                arguments = match.group(2) or ""
                mapped, found = self._datatype_converter.convert_with_status(
                    source_type + arguments
                )
                return mapped if found else match.group(0)

            pieces[index] = type_pattern.sub(replace_type, pieces[index])
        return "".join(pieces)

    def _fragment(self, sql: str) -> str:
        """Map bracketed identifiers and declared MSSQL variables in fragments."""
        pieces = re.split(r"('(?:''|[^'])*')", sql)
        for index in range(0, len(pieces), 2):
            part = pieces[index]
            part = re.sub(r"\[([^\]]+)\]", lambda m: self._quote(m.group(1)), part)
            part = re.sub(
                r"@([A-Za-z_][\w$]*)",
                lambda match: self._target_variable(match.group(1)),
                part,
            )
            pieces[index] = part
        return "".join(pieces).strip()

    def _target_variable(self, source_name: str) -> str:
        target_name = self._variable_names.get(source_name.casefold())
        if target_name is None:
            raise PostgreSQLGenerationError(
                f"MSSQL variable @{source_name} is not declared as a procedure "
                "parameter or local variable in the IR."
            )
        return target_name

    @staticmethod
    def _quote(identifier: str) -> str:
        clean = identifier.strip().strip("[]\"")
        if not clean:
            raise PostgreSQLGenerationError("Cannot generate an empty SQL identifier.")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", clean):
            raise PostgreSQLGenerationError(
                f"Identifier {identifier!r} cannot be emitted as an unquoted PostgreSQL identifier."
            )
        # PostgreSQL folds unquoted identifiers to lowercase. Doing that
        # explicitly preserves predictable references to MSSQL mixed-case names.
        return clean.lower()

    @classmethod
    def _identifier_path(cls, name: str) -> str:
        parts = re.findall(r"\[([^\]]+)\]|([^\.\[\]]+)", name.strip())
        values = [(left or right).strip() for left, right in parts]
        if not values:
            raise PostgreSQLGenerationError("SQL identifier is missing in IR.")
        return ".".join(cls._quote(part) for part in values)

    @classmethod
    def _qualified_name(cls, schema: str | None, name: str) -> str:
        if schema:
            return f"{cls._identifier_path(schema)}.{cls._identifier_path(name)}"
        return cls._identifier_path(name)

    @staticmethod
    def _location(statement: Statement) -> str:
        if statement.location is None:
            return "unknown location"
        return f"line {statement.location.line}, column {statement.location.column}"
