"""Generate T-SQL procedure SQL from MSSQL-target procedure IR."""

import re

from src.generators.base_generator import BaseGenerator
from src.ir.enums import StatementKind
from src.ir.procedure import (
    CursorDeclaration,
    Procedure,
    VariableDeclaration,
)
from src.ir.statements import Statement, UnsupportedStatement


class MSSQLGenerationError(ValueError):
    """Raised when IR cannot be emitted as safe T-SQL."""


class MSSQLGenerator(BaseGenerator):
    """Render the supported common IR subset as a T-SQL procedure."""

    def generate(self, node: Procedure) -> str:
        if not isinstance(node, Procedure):
            raise MSSQLGenerationError("MSSQLGenerator expects a Procedure IR node.")
        if node.header.target_dialect and node.header.target_dialect.casefold() != "mssql":
            raise MSSQLGenerationError("The input IR is not targeted at MSSQL.")

        raw_warnings = node.metadata.get("warnings") or []
        warnings = [
            warning
            for warning in raw_warnings
            if isinstance(warning, dict)
        ] if isinstance(raw_warnings, (list, tuple)) else []
        conversion = node.metadata.get("conversion")
        conversion_status = (
            str(conversion.get("status", "")).strip().casefold()
            if isinstance(conversion, dict)
            else ""
        )
        blocking_warnings = [
            warning
            for warning in warnings
            if warning.get("blocking") is True
            or (
                "blocking" not in warning
                and conversion_status in {"", "partial", "failed"}
            )
        ]
        if blocking_warnings:
            details = sorted({
                f"{warning.get('code')}: {warning.get('message', '')}"
                for warning in blocking_warnings
            })
            raise MSSQLGenerationError(
                "Cannot safely generate T-SQL while conversion warnings remain: "
                + "; ".join(details)
            )
        if node.exception_handlers:
            raise MSSQLGenerationError(
                "Procedure-level exception handlers must be represented as T-SQL TRY/CATCH statements."
            )
        procedure_type = str(node.header.procedure_type or "PROCEDURE").strip().upper()
        if procedure_type not in {"PROCEDURE", "PROC"}:
            raise MSSQLGenerationError(
                f"T-SQL procedure generation does not support routine type {procedure_type!r}."
            )

        parameters = [
            parameter
            for parameter in node.parameters
            if not parameter.metadata.get("cursor_output")
        ]
        self._validate_variable_names(node, parameters)
        self._procedure_declaration_names = {
            str(getattr(item, "name", "")).casefold()
            for item in node.declarations
        }
        procedure_name = self._qualified_name(
            node.header.schema, node.header.procedure_name
        )
        parameters = [self._parameter(item) for item in parameters]
        signature = f"CREATE OR ALTER PROCEDURE {procedure_name}"
        if parameters:
            signature += "\n    " + ",\n    ".join(parameters)

        lines = [signature, "AS", "BEGIN", "    SET NOCOUNT ON;"]
        for declaration in node.declarations:
            lines.extend(self._render_declaration(declaration))

        for statement in node.body:
            lines.extend(self._statement(statement, 1))
        lines.extend(("END;", "GO", ""))
        generated = "\n".join(lines)
        conversion = node.metadata.get("conversion")
        if isinstance(conversion, dict):
            conversion["generator_executed"] = True
            conversion["pipeline_stage"] = "sql_generation"
        return generated

    def _parameter(self, parameter) -> str:
        name = self._variable_name(parameter.name)
        data_type = self._required_type(parameter.data_type, parameter.name)
        mode = parameter.mode.upper()
        if mode not in {"IN", "OUT", "INOUT"}:
            raise MSSQLGenerationError(
                f"Parameter mode {mode!r} for {parameter.name!r} is not supported."
            )
        default_value = parameter.default_value
        if default_value:
            # SQL Server procedure parameter defaults must be constants or NULL;
            # typed NULL casts produced by cross-dialect default mapping are not
            # valid parameter defaults. The declared parameter type supplies the type.
            if re.fullmatch(
                rf"\s*CAST\s*\(\s*NULL\s+AS\s+{re.escape(data_type)}\s*\)\s*",
                str(default_value),
                flags=re.IGNORECASE,
            ):
                default_value = "NULL"
        default = f" = {default_value}" if default_value else ""
        output = " OUTPUT" if mode in {"OUT", "INOUT"} else ""
        return f"{name} {data_type}{default}{output}"

    def _variable(self, declaration: VariableDeclaration) -> list[str]:
        name = self._variable_name(declaration.name)
        if declaration.metadata.get("declaration_kind") == "TABLE_VARIABLE":
            columns = declaration.metadata.get("columns", [])
            if not columns:
                raise MSSQLGenerationError(
                    f"Table variable {declaration.name!r} has no columns."
                )
            col_defs = ", ".join(
                self._table_variable_column(column) for column in columns
            )
            return [f"    DECLARE {name} TABLE ({col_defs});"]
        data_type = self._required_type(declaration.data_type, declaration.name)
        initial = (
            f" = {declaration.initial_value}"
            if declaration.initial_value is not None
            else ""
        )
        return [f"    DECLARE {name} {data_type}{initial};"]

    def _cursor_declaration(self, declaration: CursorDeclaration) -> list[str]:
        if not declaration.query:
            raise MSSQLGenerationError(f"Cursor {declaration.name!r} has no query.")
        if re.search(r"(?i)\bWITH\s+HOLD\b", declaration.original_sql or ""):
            raise MSSQLGenerationError(
                "A cursor that remains open across transaction boundaries needs an explicit T-SQL lifecycle mapping."
            )
        options = {str(item).upper() for item in declaration.options}
        scroll_mode = "SCROLL" if "SCROLL" in options else "FORWARD_ONLY"
        cursor_name = self._quote_identifier(declaration.name)
        query = declaration.query.strip().rstrip(";")
        return [
            f"    DECLARE {cursor_name} CURSOR LOCAL {scroll_mode} READ_ONLY FOR {query};"
        ]

    def _render_declaration(self, declaration) -> list[str]:
        if isinstance(declaration, VariableDeclaration):
            if declaration.metadata.get("unsupported"):
                raise MSSQLGenerationError(
                    f"Declaration {declaration.name!r} could not be parsed safely."
                )
            return self._variable(declaration)
        if isinstance(declaration, CursorDeclaration):
            return self._cursor_declaration(declaration)
        raise MSSQLGenerationError(
            f"Declaration type {type(declaration).__name__} is not supported."
        )

    def _statement(self, statement: Statement, depth: int) -> list[str]:
        if statement.metadata.get("skip_generation"):
            return []
        if isinstance(statement, UnsupportedStatement):
            translated = statement.metadata.get("mssql_sql")
            if translated:
                return self._format_statement(str(translated), depth)
            reason = statement.metadata.get(
                "unsupported_reason", "unsupported source syntax"
            )
            raise MSSQLGenerationError(str(reason))

        indent = "    " * depth
        kind = statement.statement_type
        if kind in {StatementKind.BLOCK, StatementKind.DECLARE}:
            if statement.attributes.get("has_exception_handler"):
                raise MSSQLGenerationError(
                    "Exception handlers must be represented as T-SQL TRY/CATCH statements."
                )
            lines = []
            if kind == StatementKind.DECLARE:
                # Parsed block declarations are promoted to procedure scope by
                # the visitor. Also support hand-built IR that keeps them here.
                declared_names = set(getattr(self, "_procedure_declaration_names", set()))
                for declaration in statement.attributes.get("declarations", []) or []:
                    name = str(getattr(declaration, "name", "")).casefold()
                    if name in declared_names:
                        continue
                    lines.extend(self._render_declaration(declaration))
                    declared_names.add(name)
                    if hasattr(self, "_procedure_declaration_names"):
                        self._procedure_declaration_names.add(name)
            lines.extend(
                line
                for child in statement.body
                for line in self._statement(child, depth)
            )
            return lines

        sql_kinds = {
            StatementKind.SELECT,
            StatementKind.INSERT,
            StatementKind.UPDATE,
            StatementKind.DELETE,
            StatementKind.MERGE,
            StatementKind.CALL,
            StatementKind.TRANSACTION,
            StatementKind.ASSIGNMENT,
            StatementKind.OUTPUT,
            StatementKind.CURSOR,
            StatementKind.TEMPORARY_OBJECT,
            StatementKind.DYNAMIC_SQL,
        }
        if kind in sql_kinds:
            if kind == StatementKind.CURSOR:
                cursor_output = statement.metadata.get("cursor_output")
                if isinstance(cursor_output, dict):
                    query = cursor_output.get("query")
                    if not query:
                        raise MSSQLGenerationError(
                            "Cursor-result metadata has no translated query."
                        )
                    return self._format_statement(str(query), depth)
            sql = statement.metadata.get("mssql_sql") or statement.attributes.get("mssql_sql")
            if not sql:
                raise MSSQLGenerationError(
                    f"No converted T-SQL was produced for {kind.value}."
                )
            return self._format_statement(str(sql), depth)

        if kind == StatementKind.EXCEPTION:
            if statement.attributes.get("handler_type") == "TSQL_TRY_CATCH":
                lines = [f"{indent}BEGIN TRY"]
                lines.extend(
                    line
                    for child in statement.body
                    for line in self._statement(child, depth + 1)
                )
                lines.append(f"{indent}END TRY")
                lines.append(f"{indent}BEGIN CATCH")
                catch_body = statement.attributes.get("catch_body") or []
                lines.extend(
                    line
                    for child in catch_body
                    for line in self._statement(child, depth + 1)
                )
                lines.append(f"{indent}END CATCH")
                return lines
            sql = statement.metadata.get("mssql_sql") or statement.attributes.get("mssql_sql")
            if sql:
                return self._format_statement(str(sql), depth)
            raise MSSQLGenerationError(
                "Exception statement has no converted T-SQL form."
            )

        if kind == StatementKind.IF:
            condition = str(statement.attributes.get("condition", "")).strip()
            if not condition:
                raise MSSQLGenerationError("IF statement has no converted condition.")
            lines = [f"{indent}IF {condition}", f"{indent}BEGIN"]
            lines.extend(
                line
                for child in statement.body
                for line in self._statement(child, depth + 1)
            )
            lines.append(f"{indent}END")
            if statement.else_body:
                if (
                    len(statement.else_body) == 1
                    and statement.else_body[0].statement_type == StatementKind.IF
                    and statement.else_body[0].attributes.get("branch_type") == "ELSIF"
                ):
                    nested_lines = self._statement(statement.else_body[0], depth)
                    if nested_lines:
                        nested_lines[0] = f"{indent}ELSE " + nested_lines[0].lstrip()
                    lines.extend(nested_lines)
                else:
                    lines.extend((f"{indent}ELSE", f"{indent}BEGIN"))
                    lines.extend(
                        line
                        for child in statement.else_body
                        for line in self._statement(child, depth + 1)
                    )
                    lines.append(f"{indent}END")
            return lines

        if kind == StatementKind.LOOP:
            loop_type = str(statement.attributes.get("loop_type", "")).upper()
            if loop_type not in {"WHILE", "LOOP"}:
                raise MSSQLGenerationError(
                    f"Loop type {loop_type or 'unknown'!r} has no converted T-SQL form."
                )
            condition = str(
                statement.attributes.get(
                    "mssql_condition", statement.attributes.get("condition", "")
                )
            ).strip()
            if not condition:
                raise MSSQLGenerationError("Converted loop has no T-SQL condition.")
            lines = [f"{indent}WHILE {condition}", f"{indent}BEGIN"]
            lines.extend(
                line
                for child in statement.body
                for line in self._statement(child, depth + 1)
            )
            lines.append(f"{indent}END")
            return lines

        if kind in {StatementKind.BREAK, StatementKind.CONTINUE}:
            operation = "BREAK" if kind == StatementKind.BREAK else "CONTINUE"
            condition = str(statement.attributes.get("mssql_condition", "")).strip()
            if condition:
                return [f"{indent}IF {condition} {operation};"]
            return [f"{indent}{operation};"]

        if kind == StatementKind.RETURN:
            sql = statement.metadata.get("mssql_sql")
            if sql:
                return self._format_statement(str(sql), depth)
            if statement.attributes.get("value"):
                return [f"{indent}RETURN {statement.attributes['value']};"]
            return [f"{indent}RETURN;"]

        if kind == StatementKind.OTHER:
            sql = statement.metadata.get("mssql_sql")
            if sql:
                return self._format_statement(str(sql), depth)
            if str(
                statement.attributes.get("source_sql", "")
            ).strip().upper().rstrip(";") == "NULL":
                return []

        # Use an explicit translated fragment for statement kinds that do not
        # need structural rendering. Never fall back to source SQL here.
        translated = statement.metadata.get("mssql_sql") or statement.attributes.get("mssql_sql")
        if translated and kind in {StatementKind.GOTO, StatementKind.HANDLER}:
            return self._format_statement(str(translated), depth)

        raise MSSQLGenerationError(
            f"Statement kind {kind.value} is not supported by the MSSQL generator yet."
        )

    @staticmethod
    def _format_statement(sql: str, depth: int) -> list[str]:
        rendered = sql.strip().rstrip(";")
        if not rendered:
            return []
        lines = rendered.splitlines()
        lines[-1] = lines[-1].rstrip() + ";"
        indent = "    " * depth
        return [indent + line if line else "" for line in lines]

    @staticmethod
    def _required_type(data_type: str | None, name: str) -> str:
        normalized = " ".join(str(data_type or "").split())
        if not normalized:
            raise MSSQLGenerationError(f"No target data type was mapped for {name!r}.")
        return normalized

    def _table_variable_column(self, column: dict) -> str:
        if not isinstance(column, dict):
            raise MSSQLGenerationError("Table-variable column metadata is invalid.")
        name = str(column.get("name") or "").strip()
        if not name:
            raise MSSQLGenerationError("Table-variable column has no name.")
        data_type = self._required_type(
            column.get("target_data_type"), name
        )
        return f"{self._quote_identifier(name)} {data_type}"

    @classmethod
    def _validate_variable_names(cls, procedure: Procedure, parameters=None) -> None:
        names: dict[str, str] = {}
        for declaration in [*(parameters if parameters is not None else procedure.parameters), *procedure.declarations]:
            if isinstance(declaration, CursorDeclaration):
                continue
            source_name = str(getattr(declaration, "name", ""))
            target_name = cls._variable_name(source_name).casefold()
            previous = names.get(target_name)
            if previous:
                raise MSSQLGenerationError(
                    f"Names {previous!r} and {source_name!r} both map to "
                    f"T-SQL variable {target_name}; T-SQL cannot declare it twice."
                )
            names[target_name] = source_name

    @classmethod
    def _qualified_name(cls, schema: str | None, name: str) -> str:
        if not name:
            raise MSSQLGenerationError("Procedure name is missing.")
        parts = [part for part in (schema, name) if part]
        return ".".join(cls._quote_identifier(part) for part in parts)

    @staticmethod
    def _quote_identifier(value: str) -> str:
        return  str(value).replace("]", "]]") 

    @staticmethod
    def _variable_name(value: str) -> str:
        raw_name = str(value or "").strip().strip('"')
        if not raw_name:
            raise MSSQLGenerationError("A T-SQL parameter or variable is missing its name.")
        clean = re.sub(r"[^A-Za-z0-9_$]", "_", raw_name)
        if not clean or clean[0].isdigit():
            clean = "v_" + clean
        return "@" + clean
