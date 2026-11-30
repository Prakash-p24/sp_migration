"""Target-dialect generator for PostgreSQL PL/pgSQL procedures."""

from collections.abc import Iterable
import re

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
        conversion_warnings = node.metadata.get("warnings", [])
        blocking_warnings = [
            warning
            for warning in conversion_warnings
            if warning.get("code") in {
                "TYPE_MAPPING_NOT_FOUND",
                "NO_DATA_TYPE_MAPPINGS_FOUND",
                "STATEMENT_NOT_MAPPED",
            }
        ]
        if blocking_warnings:
            diagnostics = []
            for item in blocking_warnings:
                code = item.get("code", "UNKNOWN")
                loc = item.get("location", "unknown")
                detail = item.get("source_type") or item.get("source_text") or item.get("feature") or ""
                diagnostics.append(f"{code} at {loc} ({detail})" if detail else f"{code} at {loc}")
            raise PostgreSQLGenerationError(
                "Cannot safely generate SQL while conversion warnings remain: "
                + "; ".join(diagnostics)
            )

        node.parameters = [
            parameter
            for parameter in node.parameters
            if parameter.metadata.get("generated_by") != "postgres_generator"
        ]
        self.parameter_names = {
            parameter.name.lstrip("@").lower()
            for parameter in node.parameters
        }
        self._allocate_select_outputs(node)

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

    def _resolve_parameter_name(self, name: str) -> str:
        if not name:
            return ""
        clean = name.lstrip("@").lower()
        if clean.startswith("p_"):
            return clean
        return f"p_{clean}"

    def _resolve_variable_name(self, name: str) -> str:
        if not name:
            return ""
        clean = name.lstrip("@")
        if clean.lower() in getattr(self, "parameter_names", set()):
            return self._quote(f"p_{clean.lower()}")
        return self._quote(clean.lower())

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
        clean = parameter.name.lstrip("@")
        param_name = self._resolve_parameter_name(clean)
        rendered = f"{mode} {self._quote(param_name)} {parameter.data_type}"
        if parameter.default_value:
            if mode == "OUT":
                raise PostgreSQLGenerationError(
                    f"OUT parameter {parameter.name} cannot have a default value in PostgreSQL."
                )
            rendered += f" DEFAULT {self._render_expression(parameter.default_value)}"
        return rendered

    def _render_declarations(self, node: Procedure, indent: int) -> list[str]:
        declarations = []
        for item in node.declarations:
            if isinstance(item, VariableDeclaration):
                if not item.data_type:
                    raise PostgreSQLGenerationError(
                        f"Variable {item.name} has no converted PostgreSQL data type."
                    )
                line = f"{self._quote(item.name)} {item.data_type}"
                if item.initial_value is not None:
                    line += f" := {self._render_expression(item.initial_value)}"
                declarations.append("    " * indent + line + ";")
            elif isinstance(item, CursorDeclaration):
                declarations.append("    " * indent + f"{self._quote(item.name)} refcursor;")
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
        if isinstance(statement, UnsupportedStatement):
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
            return [pad + sql.replace("\n", "\n" + pad) + ";"]
        if kind == StatementKind.UPDATE:
            table = self._render_table(attrs.get("table"))
            assignments = attrs.get("set", {})
            if not assignments:
                raise PostgreSQLGenerationError("UPDATE IR has no SET assignments.")
            set_clause = ", ".join(
                f"{self._identifier_path(key)} = {self._render_expression(value)}"
                for key, value in assignments.items()
            )
            sql = f"UPDATE {table} SET {set_clause}"
            if attrs.get("where"):
                sql += f" WHERE {self._render_expression(attrs['where'])}"
            return [pad + sql + ";"]
        if kind == StatementKind.DELETE:
            table = self._render_table(attrs.get("table"))
            sql = f"DELETE FROM {table}"
            if attrs.get("where"):
                sql += f" WHERE {self._render_expression(attrs['where'])}"
            return [pad + sql + ";"]
        if kind == StatementKind.INSERT:
            table = self._render_table(attrs.get("table"))
            columns = attrs.get("columns")
            values = attrs.get("values")
            values_or_query = attrs.get("values_or_query")

            columns_sql = ""
            if columns:
                if isinstance(columns, (list, tuple)):
                    columns_sql = "(" + ", ".join(self._identifier_path(c) for c in columns) + ")"
                else:
                    columns_sql = self._render_insert_columns(str(columns))

            if values:
                if isinstance(values, (list, tuple)):
                    rendered_vals = ", ".join(self._render_expression(v) for v in values)
                    values_sql = f"VALUES ({rendered_vals})"
                else:
                    values_sql = self._render_expression(values)
            elif values_or_query:
                values_sql = self._fragment(str(values_or_query))
            else:
                raise PostgreSQLGenerationError("INSERT IR is missing values or a query.")

            return [pad + f"INSERT INTO {table}{(' ' + columns_sql) if columns_sql else ''} {values_sql};"]
        if kind == StatementKind.IF:
            condition = attrs.get("condition")
            if not condition:
                raise PostgreSQLGenerationError("IF IR has no condition.")
            result = [pad + f"IF {self._render_expression(condition)} THEN"]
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
            cond = attrs.get("condition", "TRUE")
            result = [pad + f"WHILE {self._render_expression(cond)} LOOP"]
            result.extend(self._render_statements(statement.body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END LOOP;")
            return result
        if kind == StatementKind.PRINT:
            expr = attrs.get("expression")
            if expr is not None:
                rendered_expr = self._render_expression(expr)
                return [pad + f"RAISE NOTICE '%', {rendered_expr};"]
            source_sql = str(attrs.get("source_sql", "")).strip().rstrip(";")
            raw_msg = re.sub(r"^(?i:PRINT)\s+", "", source_sql).strip()
            return [pad + f"RAISE NOTICE '%', {self._fragment(raw_msg)};"]
        if kind == StatementKind.EXCEPTION and attrs.get("handler_type") == "TRY_CATCH":
            result = [pad + "BEGIN"]
            result.extend(self._render_statements(statement.body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "EXCEPTION WHEN OTHERS THEN")
            catch_body = attrs.get("catch_body", [])
            result.extend(self._render_statements(catch_body, indent + 1) or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END;")
            return result
        if kind == StatementKind.ASSIGNMENT:
            target = attrs.get("target")
            value = attrs.get("value")
            if target and value is not None:
                pg_target = self._resolve_variable_name(target)
                pg_value = self._render_expression(value)
                return [pad + f"{pg_target} := {pg_value};"]
            sql = str(attrs.get("source_sql", "")).strip().rstrip(";")
            match = re.fullmatch(r"SET\s+(@?[\w$]+)\s*=\s*(.+)", sql, re.IGNORECASE | re.DOTALL)
            if not match:
                raise PostgreSQLGenerationError(f"Cannot translate SET statement: {sql}")
            return [pad + f"{self._resolve_variable_name(match.group(1))} := {self._fragment(match.group(2))};"]
        if kind == StatementKind.CALL:
            return [pad + self._render_call(str(attrs.get("source_sql", ""))) + ";"]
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
            return [pad + self._render_temp_object(str(attrs.get("source_sql", ""))) + ";"]
        if kind in {StatementKind.CURSOR, StatementKind.DYNAMIC_SQL, StatementKind.GOTO, StatementKind.MERGE, StatementKind.OTHER, StatementKind.HANDLER}:
            raise PostgreSQLGenerationError(
                f"PostgreSQL rendering for {kind.value} has not been implemented."
            )
        raise PostgreSQLGenerationError(f"Unknown IR statement type: {kind!r}.")

    def _render_expression(self, expr) -> str:
        if expr is None:
            return ""

        from src.ir.expressions import (
            BinaryExpression,
            CaseExpression,
            ColumnReference,
            ComparisonExpression,
            Literal,
            RawExpression,
            UnaryExpression,
            VariableReference,
        )

        if isinstance(expr, ComparisonExpression) or (isinstance(expr, dict) and expr.get("kind") == "COMPARISON"):
            left_val = expr.left if isinstance(expr, ComparisonExpression) else expr.get("left")
            op = expr.operator if isinstance(expr, ComparisonExpression) else expr.get("operator", "=")
            right_val = expr.right if isinstance(expr, ComparisonExpression) else expr.get("right")
            left_str = self._render_expression(left_val)
            right_str = self._render_expression(right_val) if right_val is not None else ""
            if right_str:
                return f"{left_str} {op} {right_str}"
            return f"{left_str} {op}".strip()

        if isinstance(expr, VariableReference) or (isinstance(expr, dict) and expr.get("kind") == "VARIABLE"):
            var_name = expr.name if isinstance(expr, VariableReference) else expr.get("name", "")
            return self._resolve_variable_name(var_name)

        if isinstance(expr, ColumnReference) or (isinstance(expr, dict) and expr.get("kind") == "COLUMN"):
            col_name = expr.name if isinstance(expr, ColumnReference) else expr.get("name", "")
            qualifier = expr.qualifier if isinstance(expr, ColumnReference) else expr.get("qualifier")
            rendered = self._quote(col_name)
            if qualifier:
                rendered = f"{self._identifier_path(qualifier)}.{rendered}"
            return rendered

        if isinstance(expr, Literal) or (isinstance(expr, dict) and expr.get("kind") == "LITERAL"):
            val = expr.value if isinstance(expr, Literal) else expr.get("value", "")
            lit_type = (expr.literal_type if isinstance(expr, Literal) else expr.get("literal_type")) or ""
            lit_type = str(lit_type).upper()
            if lit_type == "STRING":
                clean_str = str(val).strip("'")
                escaped = clean_str.replace("'", "''")
                return f"'{escaped}'"
            if lit_type in ("INTEGER", "NUMERIC"):
                return str(val)
            if lit_type == "BOOLEAN":
                return str(val).upper()
            if lit_type == "NULL" or str(val).upper() == "NULL":
                return "NULL"
            if str(val).isdigit():
                return str(val)
            if str(val).startswith("'") and str(val).endswith("'"):
                return str(val)
            return self._fragment(str(val))

        if isinstance(expr, BinaryExpression) or (isinstance(expr, dict) and expr.get("kind") == "BINARY"):
            left_val = expr.left if isinstance(expr, BinaryExpression) else expr.get("left")
            op = expr.operator if isinstance(expr, BinaryExpression) else expr.get("operator", "+")
            right_val = expr.right if isinstance(expr, BinaryExpression) else expr.get("right")
            return f"{self._render_expression(left_val)} {op} {self._render_expression(right_val)}"

        if isinstance(expr, UnaryExpression) or (isinstance(expr, dict) and expr.get("kind") == "UNARY"):
            op = expr.operator if isinstance(expr, UnaryExpression) else expr.get("operator", "NOT")
            operand = expr.operand if isinstance(expr, UnaryExpression) else expr.get("operand")
            return f"{op} ({self._render_expression(operand)})"

        if isinstance(expr, CaseExpression) or (isinstance(expr, dict) and expr.get("kind") == "CASE"):
            operand = expr.operand if isinstance(expr, CaseExpression) else expr.get("operand")
            when_clauses = expr.when_clauses if isinstance(expr, CaseExpression) else expr.get("when_clauses", [])
            else_clause = expr.else_clause if isinstance(expr, CaseExpression) else expr.get("else")

            lines = ["CASE"]
            if operand:
                lines[0] += f" {self._render_expression(operand)}"
            for wc in when_clauses:
                cond = wc.condition if hasattr(wc, "condition") else wc.get("condition")
                then_val = wc.then if hasattr(wc, "then") else wc.get("then")
                lines.append(f"WHEN {self._render_expression(cond)} THEN {self._render_expression(then_val)}")
            if else_clause is not None:
                lines.append(f"ELSE {self._render_expression(else_clause)}")
            lines.append("END")
            return " ".join(lines)

        if isinstance(expr, RawExpression):
            return self._fragment(expr.source_text)

        if isinstance(expr, dict):
            if "source_text" in expr:
                return self._fragment(expr["source_text"])
            if "source_sql" in expr:
                return self._fragment(expr["source_sql"])

        return self._fragment(str(expr))

    def _render_select(self, statement: Statement) -> str:
        attrs = statement.attributes
        original_sql = statement.original_sql or ""
        if re.search(r"\b(UNION|EXCEPT|INTERSECT|OPTION)\b", original_sql, re.IGNORECASE):
            raise PostgreSQLGenerationError(
                "SELECT contains MSSQL clauses not represented in the converted IR."
            )
        if attrs.get("top_percent") or attrs.get("top_with_ties"):
            raise PostgreSQLGenerationError(
                "TOP PERCENT and TOP WITH TIES need additional ordering semantics and are not yet generated."
            )
        columns = attrs.get("columns", [])
        if not columns:
            raise PostgreSQLGenerationError("SELECT IR has no columns.")
        rendered_columns = ", ".join(self._render_column(item) for item in columns)
        sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "") + rendered_columns

        intent = statement.intent or attrs.get("intent")
        if intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            assignments = [item for item in columns if item.get("kind") == "VARIABLE_ASSIGNMENT"]
            if len(assignments) != 1:
                raise PostgreSQLGenerationError("SELECT variable assignment needs one target.")
            assignment = assignments[0]
            sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "")
            sql += self._fragment(str(assignment.get("expression") or ""))
            sql += f" INTO {self._quote(str(assignment['target']))}"
        elif intent == SelectIntent.INTO_TABLE.value or attrs.get("into"):
            raise PostgreSQLGenerationError(
                "SELECT INTO table needs explicit PostgreSQL CREATE TABLE AS conversion."
            )
        elif attrs.get("_scalar_output_param"):
            target_param = attrs["_scalar_output_param"]
            rendered_col = self._render_column(columns[0], include_alias=False)
            sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "") + rendered_col
            sql += f" INTO {self._quote(target_param)}"
        elif intent == SelectIntent.RESULT_SET.value or attrs.get("_cursor_name"):
            cursor_name = attrs.get("_cursor_name")
            if not cursor_name:
                try:
                    cursor_name = next(self._result_cursors)
                except StopIteration as exc:
                    raise PostgreSQLGenerationError("No result cursor was allocated for SELECT.") from exc
            sql = f"OPEN {self._quote(cursor_name)} FOR\n    {sql}"

        from_clause = attrs.get("from")
        if from_clause:
            sql += "\n    FROM " + self._render_table(from_clause)
        if attrs.get("joins"):
            raise PostgreSQLGenerationError("JOIN nodes are not yet represented by the generator.")
        if attrs.get("where"):
            sql += "\n    WHERE " + self._render_expression(attrs["where"])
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

    def _allocate_select_outputs(self, node: Procedure):
        used = {parameter.name.strip("[]").lstrip("@").lower() for parameter in node.parameters}
        used.update(
            item.name.strip("[]").lstrip("@").lower()
            for item in node.declarations
            if hasattr(item, "name") and item.name
        )

        result_cursors = []
        scalar_outputs = []

        for index, statement in enumerate(self._walk_statements(node.body), start=1):
            if statement.statement_type == StatementKind.SELECT:
                intent = statement.intent or statement.attributes.get("intent")
                if intent == SelectIntent.RESULT_SET.value or (
                    not intent
                    and not statement.attributes.get("into")
                    and not statement.attributes.get("assignment_targets")
                ):
                    columns = statement.attributes.get("columns", [])
                    if len(columns) == 1:
                        # Single-value / scalar SELECT -> use INOUT parameter
                        col = columns[0]
                        scalar_count = len(scalar_outputs) + 1
                        base_name = None
                        if col.get("alias"):
                            base_name = col["alias"].strip("[]").lstrip("@")
                        elif col.get("kind") == "COLUMN" and col.get("name"):
                            base_name = col["name"].strip("[]").lstrip("@")

                        if not base_name:
                            base_name = "result" if scalar_count == 1 else f"result_{scalar_count}"

                        param_name = self._resolve_parameter_name(base_name)
                        orig_name = param_name
                        suffix = 1
                        while param_name.lower() in used:
                            param_name = f"{orig_name}_{suffix}"
                            suffix += 1
                        used.add(param_name.lower())

                        data_type = self._infer_single_column_type(col, node)
                        statement.attributes["_scalar_output_param"] = param_name

                        node.parameters.append(
                            ProcedureParameter(
                                name=param_name,
                                data_type=data_type,
                                mode="INOUT",
                                metadata={
                                    "generated_by": "postgres_generator",
                                    "reason": "return a source single-value/scalar SELECT",
                                },
                            )
                        )
                        scalar_outputs.append((param_name, data_type))
                    else:
                        # Multi-value SELECT -> use refcursor INOUT parameter
                        # Ensure cursor name is generated consistently with p_ prefix
                        cursor_name = f"p__migration_result_{index}"
                        while cursor_name.lower() in used:
                            cursor_name += "_"
                        used.add(cursor_name.lower())

                        statement.attributes["_cursor_name"] = cursor_name
                        result_cursors.append(cursor_name)

                        node.parameters.append(
                            ProcedureParameter(
                                name=cursor_name,
                                data_type="refcursor",
                                mode="INOUT",
                                metadata={
                                    "generated_by": "postgres_generator",
                                    "reason": "return a source multi-value SELECT result set",
                                },
                            )
                        )

        self.generated_result_cursors = result_cursors
        self.generated_scalar_outputs = scalar_outputs
        self._result_cursors = iter(result_cursors)

    def _infer_single_column_type(self, col: dict, node: Procedure) -> str:
        # 1. Explicit data_type if already known
        if col.get("data_type"):
            return col["data_type"]

        # 2. Check variable reference or column name matching declarations or parameters
        col_name = (col.get("name") or "").strip("[]").lstrip("@").lower()
        if col_name:
            for decl in node.declarations:
                if hasattr(decl, "name") and decl.name.strip("[]").lstrip("@").lower() == col_name:
                    return decl.data_type
            for param in node.parameters:
                if param.name.strip("[]").lstrip("@").lower() == col_name:
                    return param.data_type

        # 3. Inspect source text or expression
        source = (col.get("source_text") or col.get("name") or "").strip()
        upper_source = source.upper()

        if re.fullmatch(r"-?\d+", source):
            return "INTEGER"
        if re.fullmatch(r"-?\d+\.\d+", source):
            return "NUMERIC"
        if (source.startswith("'") and source.endswith("'")) or (source.startswith('"') and source.endswith('"')):
            return "TEXT"
        if "COUNT(" in upper_source:
            return "INTEGER"
        if any(fn in upper_source for fn in ("SUM(", "AVG(", "ROUND(")):
            return "NUMERIC"

        # Check if source contains any declared variable or parameter
        for decl in node.declarations:
            decl_clean = decl.name.strip("[]").lstrip("@").lower()
            if decl_clean and decl_clean in source.lower():
                return decl.data_type
        for param in node.parameters:
            param_clean = param.name.strip("[]").lstrip("@").lower()
            if param_clean and param_clean in source.lower():
                return param.data_type

        # If arithmetic expression (+, -, *, /)
        if any(op in source for op in ("+", "-", "*", "/", "%")):
            return "NUMERIC"

        # Common column naming heuristics
        lower_name = (col.get("alias") or col.get("name") or "").lower()
        if any(k in lower_name for k in ("id", "count", "num", "quantity", "qty", "status", "age", "year", "month", "day")):
            return "INTEGER"
        if any(k in lower_name for k in ("salary", "price", "amount", "total", "cost", "bonus", "rate", "fee", "balance")):
            return "NUMERIC"
        if any(k in lower_name for k in ("is_", "has_", "flag", "active", "enabled")):
            return "BOOLEAN"
        if any(k in lower_name for k in ("date", "time")):
            return "TIMESTAMP" if "time" in lower_name else "DATE"

        return "TEXT"

    def _allocate_result_cursors(self, node: Procedure) -> list[str]:
        return getattr(self, "generated_result_cursors", [])

    def _walk_statements(self, statements):
        for statement in statements:
            yield statement
            yield from self._walk_statements(statement.body)
            yield from self._walk_statements(statement.else_body)
            yield from self._walk_statements(statement.attributes.get("catch_body", []))

    def _render_column(self, column, include_alias: bool = True) -> str:
        kind = column.get("kind")
        if kind == "COLUMN":
            name = self._quote(column.get("name", ""))
            if column.get("table"):
                name = self._identifier_path(column["table"]) + "." + name
            if include_alias and column.get("alias"):
                name += " AS " + self._quote(column["alias"])
            return name
        if kind == "VARIABLE_ASSIGNMENT":
            return self._fragment(str(column.get("expression") or ""))
        if kind == "EXPRESSION":
            expr_str = self._fragment(str(column.get("source_text", "")))
            if include_alias and column.get("alias"):
                expr_str += " AS " + self._quote(column["alias"])
            return expr_str
        if kind == "CASE":
            case_sql = self._render_case(column)
            if include_alias and column.get("alias"):
                case_sql += " AS " + self._quote(column["alias"])
            return case_sql
        return self._fragment(str(column))
        kind = column.get("kind")
        if kind == "COLUMN":
            name = self._quote(column.get("name", ""))
            if column.get("table"):
                name = self._identifier_path(column["table"]) + "." + name
            if column.get("alias"):
                name += " AS " + self._quote(column["alias"])
            return name
        if kind == "VARIABLE_ASSIGNMENT":
            return self._fragment(str(column.get("expression") or ""))
        if kind == "EXPRESSION":
            expr_str = self._fragment(str(column.get("source_text", "")))
            if column.get("alias"):
                expr_str += " AS " + self._quote(column["alias"])
            return expr_str
        if kind == "CASE":
            case_sql = self._render_expression(column)
            if column.get("alias"):
                case_sql += " AS " + self._quote(column["alias"])
            return case_sql
        if kind == "STAR":
            return "*"
        raise PostgreSQLGenerationError(f"Unsupported SELECT column node: {kind!r}.")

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
        sql = re.sub(r"\bCREATE\s+TABLE\s+#", "CREATE TEMP TABLE ", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\bDROP\s+TABLE\s+#", "DROP TABLE IF EXISTS ", sql, flags=re.IGNORECASE)
        if sql == source_sql:
            raise PostgreSQLGenerationError(f"Cannot translate temporary object statement: {source_sql}")
        return sql.rstrip(";")

    def _fragment(self, sql: str) -> str:
        """Translate MSSQL variable and bracketed identifier syntax in fragments."""
        pieces = re.split(r"('(?:''|[^'])*')", sql)
        for index in range(0, len(pieces), 2):
            part = pieces[index]
            part = re.sub(r"\[([^\]]+)\]", lambda m: self._quote(m.group(1)), part)
            part = re.sub(
                r"@([A-Za-z_][\w$]*)",
                lambda m: self._resolve_variable_name(m.group(1)),
                part,
            )
            pieces[index] = part
        return "".join(pieces).strip()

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
            clean_schema = schema.strip().strip("[]\"").lower()
            if clean_schema in ("dbo", "guest"):
                clean_schema = "public"
            return f"{cls._identifier_path(clean_schema)}.{cls._identifier_path(name)}"
        return f"public.{cls._identifier_path(name)}"

    @staticmethod
    def _location(statement: Statement) -> str:
        if statement.location is None:
            return "unknown location"
        return f"line {statement.location.line}, column {statement.location.column}"
