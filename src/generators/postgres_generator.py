"""Generate PostgreSQL procedure SQL from PostgreSQL-target procedure IR."""

from copy import deepcopy
import os
import re
from collections.abc import Iterable

import sqlglot
from sqlglot import exp

from src.converters.mssql_to_postgres.datatype_converter import MSSQLDataTypeConverter
from src.converters.mssql_to_postgres.dynamic_sql import (
    parse_sp_executesql_parameters,
    parse_sp_executesql_parameter_names,
    split_sql_commas,
)
from src.converters.mssql_to_postgres.json_handler import OpenJsonRenderer
from src.converters.mssql_to_postgres.function_handlers import (
    render_identity_assignment,
)
from src.converters.mssql_to_postgres.statement_handlers import (
    get_sequence_value_config,
    statement_produces_result_cursor,
)
from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    SQLFragmentTranslationError,
    strip_tsql_national_string_prefixes,
    transpile_tsql_statement_to_postgres,
)
from src.converters.mssql_to_postgres.statement_converter import (
    build_variable_name_map,
    build_variable_type_map,
)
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

    _CACHED_PG_MAJOR_VERSION: int | None = None

    def __init__(self, target_pg_version: int | str | None = None) -> None:
        self._target_pg_version = target_pg_version

    @classmethod
    def _parse_pg_major_version(cls, raw: int | str | None) -> int | None:
        if raw is None:
            return None
        if isinstance(raw, int):
            return raw if raw >= 10000 and False else raw
        text = str(raw).strip()
        match = re.match(r"(\d+)", text)
        return int(match.group(1)) if match else None

    def _target_postgres_major_version(self) -> int:
        explicit = self._parse_pg_major_version(self._target_pg_version)
        if explicit is not None:
            return explicit
        env_ver = self._parse_pg_major_version(
            os.getenv("TARGET_POSTGRES_VERSION") or os.getenv("POSTGRES_VERSION")
        )
        if env_ver is not None:
            return env_ver
        if PostgreSQLGenerator._CACHED_PG_MAJOR_VERSION is not None:
            return PostgreSQLGenerator._CACHED_PG_MAJOR_VERSION
        detected = 18
        if os.getenv("DATABASE_URL"):
            try:
                from sqlalchemy import text
                from src.database.connection import engine

                with engine.connect() as conn:
                    ver_num = conn.execute(
                        text("SELECT current_setting('server_version_num')::integer")
                    ).scalar()
                    if isinstance(ver_num, int) and ver_num >= 10000:
                        detected = ver_num // 10000
            except Exception:
                detected = 18
        PostgreSQLGenerator._CACHED_PG_MAJOR_VERSION = detected
        return detected

    def generate(self, node: Procedure) -> str:
        if not isinstance(node, Procedure):
            raise PostgreSQLGenerationError("PostgreSQLGenerator expects a Procedure IR node.")
        if node.header.target_dialect.lower() != "postgres":
            raise PostgreSQLGenerationError("The input IR is not targeted at PostgreSQL.")
        self._syntax_rules = (
            node.metadata.get("conversion_mappings", {}).get("available", {}).get("syntax_rules", {})
        )
        self._syntax_metadata = (
            node.metadata.get("conversion_mappings", {})
            .get("available", {})
            .get("syntax_metadata", {})
        )
        self._temp_table_rules = (
            node.metadata.get("conversion_mappings", {})
            .get("available", {})
            .get("temp_tables", {})
        )
        self._source_mappings = (
            node.metadata.get("conversion_mappings", {})
            .get("available", {})
            .get("source_mappings", {})
        )
        self._datatype_converter = MSSQLDataTypeConverter(
            node.metadata.get("conversion_mappings", {})
            .get("available", {})
            .get("data_types", {})
        )
        available_mappings = node.metadata.get("conversion_mappings", {}).get(
            "available", {}
        )
        self._function_mappings = available_mappings.get("functions", {})
        self._function_handlers = available_mappings.get("function_handlers", {})
        self._function_handler_options = available_mappings.get(
            "function_handler_options", {}
        )
        self._openjson_renderer = OpenJsonRenderer(
            source_mappings=self._source_mappings,
            datatype_converter=self._datatype_converter,
            translate_expression=self._translate_tsql_expression,
            quote_identifier=self._quote,
            error_type=PostgreSQLGenerationError,
        )
        conversion_warnings = node.metadata.get("warnings", [])
        blocking_warnings = [
            warning
            for warning in conversion_warnings
            if warning.get("code") in {
                "TYPE_MAPPING_NOT_FOUND",
                "TVP_TYPE_METADATA_NOT_FOUND",
                "NO_DATA_TYPE_MAPPINGS_FOUND",
                "TABLE_VARIABLE_REQUIRES_REVIEW",
                "STATEMENT_NOT_MAPPED",
                "FUNCTION_HANDLER_NOT_FOUND",
                "FUNCTION_HANDLER_REQUIRES_REVIEW",
                "FUNCTION_SEMANTIC_TRANSLATION_FAILED",
                "DATABASE_MAPPING_REQUIRES_REVIEW",
                "IDENTITY_COLUMN_MAPPING_NOT_FOUND",
                "OUTPUT_MAPPING_NOT_FOUND",
                "OUTPUT_SEMANTIC_TRANSLATION_FAILED",
                "TRANSACTION_CONTEXT_INCOMPATIBLE",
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
        # Scalar result type inference translates the source expression. Build
        # the maps for the source declarations first; generated result
        # parameters are added below and included in the final rebuild.
        self._variable_names = build_variable_name_map(
            node.parameters, node.declarations
        )
        self._transaction_context = node.metadata.get("transaction_context", {})
        self._variable_types = build_variable_type_map(
            node.parameters, node.declarations, self._variable_names
        )
        result_cursors = self._allocate_result_cursors(node)
        scalar_results = self._allocate_scalar_results(node)
        self.generated_result_cursors = result_cursors
        for name in result_cursors:
            node.parameters.append(
                ProcedureParameter(
                    name=name,
                    data_type="refcursor",
                    mode="INOUT",
                    default_value="NULL::refcursor",
                    metadata={
                        "generated_by": "postgres_generator",
                        "reason": "return a source SQL result set",
                    },
                )
            )
        for name, data_type in scalar_results:
            node.parameters.append(
                ProcedureParameter(
                    name=name,
                    data_type=data_type,
                    mode="INOUT",
                    default_value=f"NULL::{data_type}",
                    metadata={
                        "generated_by": "postgres_generator",
                        "reason": "return a scalar source SQL result",
                    },
                )
            )
        # PostgreSQL requires every input-capable parameter after a defaulted
        # parameter to also have a default. INOUT parameters render with
        # DEFAULT NULL when no explicit default is provided, so only keep
        # truly non-defaulted IN/OUT parameters ahead of defaulted ones.
        def _has_effective_default(parameter: ProcedureParameter) -> bool:
            return (
                parameter.default_value is not None
                or parameter.mode.upper() == "INOUT"
            )

        node.parameters = [
            parameter for parameter in node.parameters
            if not _has_effective_default(parameter)
        ] + [
            parameter for parameter in node.parameters
            if _has_effective_default(parameter)
        ]
        self._variable_names = build_variable_name_map(
            node.parameters, node.declarations
        )
        self._transaction_context = node.metadata.get("transaction_context", {})
        self._variable_types = build_variable_type_map(
            node.parameters, node.declarations, self._variable_names
        )
        self._function_handler_options = {
            key: dict(value) if isinstance(value, dict) else value
            for key, value in self._function_handler_options.items()
        }
        for key, value in self._function_handler_options.items():
            if key.casefold() in {"format", "try_convert", "try_cast", "hashbytes"} and isinstance(value, dict):
                value.setdefault("variable_types", self._variable_types)
                if key.casefold() in {"try_convert", "try_cast", "hashbytes"}:
                    value.setdefault(
                        "source_variable_types",
                        available_mappings.get("source_variable_types", {}),
                    )
        table_variables = [
            item
            for item in node.declarations
            if isinstance(item, VariableDeclaration)
            and item.metadata.get("declaration_kind") == "TABLE_VARIABLE"
        ]
        self._table_variable_declarations = {
            item.name.casefold(): item for item in table_variables
        }
        self._result_cursors = iter(result_cursors)
        self._scalar_results = iter(name for name, _ in scalar_results)
        # A result cursor remains open after CALL so the caller can fetch it.
        # Temporary tables used by that query must live until transaction end.
        self._has_opened_result_cursor = False
        self._rendered_table_variable_setups: set[str] = set()
        used_names = {name.casefold() for name in self._variable_names.values()}
        self._diag_sqlstate_var = None
        self._diag_message_var = None
        self._diag_context_var = None
        if self._has_catch_diagnostic_propagation(node.body):
            self._diag_sqlstate_var = self._unique_internal_name(
                "v_returned_sqlstate", " ".join(used_names)
            )
            used_names.add(self._diag_sqlstate_var.casefold())
            self._diag_message_var = self._unique_internal_name(
                "v_message_text", " ".join(used_names)
            )
            used_names.add(self._diag_message_var.casefold())
            configured_ctx = next(
                (
                    options.get("context_variable")
                    for key in ("ERROR_LINE", "ERROR_PROCEDURE")
                    if isinstance(
                        (options := self._function_handler_options.get(key)), dict
                    )
                    and isinstance(options.get("context_variable"), str)
                ),
                None,
            )
            if configured_ctx:
                self._diag_context_var = configured_ctx
            else:
                self._diag_context_var = self._unique_internal_name(
                    "v_error_context", " ".join(used_names)
                )
                used_names.add(self._diag_context_var.casefold())
        self._dynamic_sql_row_name = "v_dynamic_sql_row"
        suffix = 2
        while self._dynamic_sql_row_name.casefold() in used_names:
            self._dynamic_sql_row_name = f"v_dynamic_sql_row_{suffix}"
            suffix += 1
        self._has_dynamic_insert_exec = any(
            statement.statement_type == StatementKind.INSERT
            and isinstance(statement.attributes.get("dynamic_sql_exec"), dict)
            for statement in self._walk_statements(node.body)
        )
        insert_exec_rule = self._syntax_metadata.get("INSERT EXEC", {})
        insert_exec_opts = (
            insert_exec_rule.get("handler_options", {})
            if isinstance(insert_exec_rule, dict)
            else {}
        )
        base_exec_cursor = str(
            (insert_exec_opts or {}).get("cursor_variable_name") or "v_exec_cursor"
        )
        base_exec_row = str(
            (insert_exec_opts or {}).get("row_variable_name") or "v_exec_row"
        )
        self._exec_cursor_name = base_exec_cursor
        suffix = 2
        while self._exec_cursor_name.casefold() in used_names:
            self._exec_cursor_name = f"{base_exec_cursor}_{suffix}"
            suffix += 1
        used_names.add(self._exec_cursor_name.casefold())
        self._exec_row_name = base_exec_row
        suffix = 2
        while self._exec_row_name.casefold() in used_names:
            self._exec_row_name = f"{base_exec_row}_{suffix}"
            suffix += 1
        used_names.add(self._exec_row_name.casefold())
        self._has_insert_exec = any(
            statement.statement_type == StatementKind.INSERT
            and isinstance(statement.attributes.get("exec_call"), dict)
            for statement in self._walk_statements(node.body)
        )

        self._validate_parameter_defaults(node.parameters)
        parameters = [self._render_parameter(item) for item in node.parameters]
        signature = ",\n    ".join(parameters)
        procedure_name = self._qualified_name(node.header.schema, node.header.procedure_name)

        tvp_ddl_lines = self._render_tvp_type_definitions(node)
        lines = [*tvp_ddl_lines, f"CREATE OR REPLACE PROCEDURE {procedure_name}("]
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
        missing_table_setups = [
            item.name
            for item in table_variables
            if item.name.casefold() not in self._rendered_table_variable_setups
        ]
        if missing_table_setups:
            raise PostgreSQLGenerationError(
                "Table-variable declarations have no source-position DECLARE statement: "
                + ", ".join(missing_table_setups)
            )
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
        rule = self._temp_table_rule("@TABLE_VARIABLE")
        create_prefix = self._temp_table_create_prefix(rule)
        commit_clause = self._temp_table_commit_clause(rule)
        drop_before_create = bool(rule.get("drop_before_create", False))
        lines = []
        if drop_before_create:
            drop_rule = self._temp_table_rules.get("TEMP TABLE DROP", {})
            drop_prefix = str(drop_rule.get("target", "")).strip()
            if not drop_prefix:
                raise PostgreSQLGenerationError(
                    "The database mapping for dropping a temporary table is missing."
                )
            lines.append(pad + f"{drop_prefix} pg_temp.{table};")
        lines.append(pad + f"{create_prefix} {table} (")
        lines.extend(
            pad + "    " + column + ("," if index < len(rendered_columns) - 1 else "")
            for index, column in enumerate(rendered_columns)
        )
        lines.append(pad + f"){commit_clause};")
        return lines

    def _temp_table_rule(self, source_key: str) -> dict:
        rule = self._temp_table_rules.get(source_key.upper())
        if not isinstance(rule, dict) or not rule:
            raise PostgreSQLGenerationError(
                f"The database temp-table mapping for {source_key} is missing."
            )
        return rule

    @staticmethod
    def _temp_table_create_prefix(rule: dict) -> str:
        target = str(rule.get("target", "")).strip()
        if not re.fullmatch(r"CREATE\s+TEMP(?:ORARY)?\s+TABLE", target, re.IGNORECASE):
            raise PostgreSQLGenerationError(
                f"Invalid PostgreSQL temporary-table creation mapping: {target!r}."
            )
        return target

    @staticmethod
    def _temp_table_commit_clause(rule: dict) -> str:
        policy = str(rule.get("on_commit", "")).strip().upper()
        if not policy:
            return ""
        if policy not in {"PRESERVE ROWS", "DELETE ROWS", "DROP"}:
            raise PostgreSQLGenerationError(
                f"Invalid temporary-table ON COMMIT policy: {policy!r}."
            )
        return f" ON COMMIT {policy}"

    @staticmethod
    def _temp_table_message(rule: dict, name: str) -> str:
        lines = rule.get("message_lines", [])
        if not isinstance(lines, list):
            raise PostgreSQLGenerationError(
                "Temporary-table message_lines mapping must be a list."
            )
        return "\n".join(
            "-- " + str(line).replace("{name}", name)
            for line in lines
        )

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

    def _render_tvp_type_definitions(self, node: Procedure) -> list[str]:
        """Emit idempotent CREATE TYPE composite DDL blocks from authentic TVP definitions."""
        tvp_rule = self._syntax_metadata.get("TABLE-VALUED PARAMETER (TVP)", {})
        tvp_opts = (
            tvp_rule.get("handler_options", {})
            if isinstance(tvp_rule, dict)
            else {}
        )
        if not isinstance(tvp_rule, dict) or not tvp_opts.get("emit_composite_type_ddl"):
            return []
        dollar_tag = str(tvp_opts.get("type_dollar_tag") or "$sp_tvp$")
        if not re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*\$", dollar_tag):
            dollar_tag = "$sp_tvp$"

        def sql_literal(val: str) -> str:
            return "'" + str(val).replace("'", "''") + "'"

        blocks: list[str] = []
        seen_types: set[str] = set()
        for parameter in node.parameters:
            type_def = parameter.metadata.get("tvp_type_definition")
            if not isinstance(type_def, dict):
                continue
            qualified_type = str(type_def.get("qualified_type") or "").strip()
            columns = type_def.get("columns") or []
            if not qualified_type or not columns or qualified_type.casefold() in seen_types:
                continue
            seen_types.add(qualified_type.casefold())

            rendered_cols = [
                f"            {self._quote(str(col['pg_name'])) if col.get('quoted') else str(col['pg_name'])} {col['data_type']}"
                for col in columns
            ]
            cols_sql = ",\n".join(rendered_cols)
            blocks.extend([
                f"DO {dollar_tag}",
                "BEGIN",
                f"    IF to_regtype({sql_literal(qualified_type)}) IS NULL THEN",
                f"        CREATE TYPE {qualified_type} AS (",
                cols_sql,
                "        );",
                "    END IF;",
                "EXCEPTION",
                "    WHEN duplicate_object THEN NULL;",
                "END;",
                f"{dollar_tag};",
                "",
            ])
        return blocks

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
        default_value = parameter.default_value
        if mode == "INOUT" and default_value is None:
            default_value = "NULL"
        if default_value is not None:
            if mode == "OUT":
                raise PostgreSQLGenerationError(
                    f"OUT parameter {parameter.name} cannot have a default value in PostgreSQL."
                )
            rendered += f" DEFAULT {self._fragment(default_value)}"
        return rendered

    @staticmethod
    def _validate_parameter_defaults(parameters) -> None:
        """Reject signatures PostgreSQL forbids after defaulted input parameters."""
        default_seen = False
        for parameter in parameters:
            mode = parameter.mode.upper()
            if mode not in {"IN", "INOUT"}:
                continue
            has_default = parameter.default_value is not None or mode == "INOUT"
            if default_seen and not has_default:
                raise PostgreSQLGenerationError(
                    "PostgreSQL requires every IN/INOUT parameter after a parameter "
                    "with a default to also have a default."
                )
            default_seen = default_seen or has_default

    def _render_declarations(self, node: Procedure, indent: int) -> list[str]:
        declarations = []
        if self._has_dynamic_insert_exec:
            declarations.append("    " * indent + f"{self._quote(self._dynamic_sql_row_name)} RECORD;")
        if self._has_insert_exec:
            declarations.append("    " * indent + f"{self._quote(self._exec_cursor_name)} refcursor;")
            declarations.append("    " * indent + f"{self._quote(self._exec_row_name)} RECORD;")
        if self._diag_sqlstate_var:
            declarations.append("    " * indent + f"{self._quote(self._diag_sqlstate_var)} TEXT;")
        if self._diag_message_var:
            declarations.append("    " * indent + f"{self._quote(self._diag_message_var)} TEXT;")
        existing_decl_names = {
            self._variable_names.get(item.name.casefold(), item.name.lower()).casefold()
            for item in node.declarations
            if isinstance(item, (VariableDeclaration, CursorDeclaration))
        }
        if (
            self._diag_context_var
            and self._diag_context_var.casefold() not in existing_decl_names
        ):
            declarations.append("    " * indent + f"{self._quote(self._diag_context_var)} TEXT;")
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

    def _render_statements(
        self,
        statements: Iterable[Statement],
        indent: int,
        inside_exception_block: bool = False,
        in_subtransaction: bool = False,
    ) -> list[str]:
        output: list[str] = []
        for statement in statements:
            output.extend(
                self._render_statement(
                    statement,
                    indent,
                    inside_exception_block,
                    in_subtransaction=in_subtransaction,
                )
            )
        return output

    def _render_statement(
        self,
        statement: Statement,
        indent: int,
        inside_exception_block: bool = False,
        in_subtransaction: bool = False,
    ) -> list[str]:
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
            comment_line = statement.metadata.get("raiserror_diagnostic_comment")
            if statement.metadata.get("catch_diagnostic_selects"):
                lines = self._render_throw_with_diagnostics(statement, indent)
                if comment_line:
                    lines.insert(0, "    " * indent + str(comment_line))
                return lines
            translated = statement.metadata.get("postgres_sql")
            if translated is not None:
                lines = self._format_sql_statement(translated, "    " * indent)
                if comment_line:
                    lines.insert(0, "    " * indent + str(comment_line))
                return lines
            rule = statement.parser_rule or statement.statement_type.value
            raise PostgreSQLGenerationError(
                f"Cannot generate PostgreSQL for unsupported MSSQL syntax ({rule}) "
                f"at {self._location(statement)}."
            )

        pad = "    " * indent
        attrs = statement.attributes
        kind = statement.statement_type

        if kind == StatementKind.BLOCK:
            inner = self._render_statements(
                statement.body,
                indent + 1,
                inside_exception_block,
                in_subtransaction=in_subtransaction,
            )
            inner = self._ensure_executable_body(inner, indent + 1)
            return [pad + "BEGIN", *inner, pad + "END;"]
        if kind == StatementKind.DECLARE:
            # Scalar declarations belong in PL/pgSQL's DECLARE section. Table
            # variables become temp tables and must be created where their
            # source DECLARE appears (often inside a TRY/CATCH sub-block).
            rendered = []
            for declaration in attrs.get("declarations", []):
                if (
                    not isinstance(declaration, VariableDeclaration)
                    or declaration.metadata.get("declaration_kind") != "TABLE_VARIABLE"
                ):
                    continue
                key = declaration.name.casefold()
                if key in self._rendered_table_variable_setups:
                    raise PostgreSQLGenerationError(
                        f"Table variable {declaration.name} is declared more than once."
                    )
                rendered.extend(self._render_table_variable_setup(declaration, indent))
                self._rendered_table_variable_setups.add(key)
            return rendered
        if kind == StatementKind.SELECT:
            if statement.metadata.get("catch_before_throw_diagnostic_folded"):
                return []
            sql = self._render_select(statement)
            if statement.metadata.get("rowcount_limit") is not None:
                sql = self._apply_rowcount_limit(
                    sql,
                    statement.statement_type,
                    statement.metadata["rowcount_limit"],
                )
            lines = self._format_sql_statement(sql, pad)
            omitted_cols = statement.metadata.get("omitted_tx_metadata_columns")
            if omitted_cols:
                lines.insert(
                    0,
                    pad
                    + "-- Omitted unsupported SQL Server transaction metadata column(s): "
                    + ", ".join(str(item) for item in omitted_cols)
                    + "; PostgreSQL has no equivalent.",
                )
            return lines
        if kind == StatementKind.UPDATE:
            if isinstance(attrs.get("output_into"), dict):
                sql = self._render_update_output_into(statement)
            else:
                sql = self._render_dml(statement, lambda: self._render_update_from_ir(attrs))
                if attrs.get("dml_output"):
                    sql = self._render_update_output_for_older_postgres(statement, sql)
                    sql = self._open_query_result_cursor(sql)
            if statement.metadata.get("rowcount_limit") is not None:
                sql = self._apply_rowcount_limit(
                    sql,
                    statement.statement_type,
                    statement.metadata["rowcount_limit"],
                )
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.DELETE:
            if isinstance(attrs.get("output_into"), dict):
                sql = self._render_output_into(statement)
            else:
                sql = self._render_dml(statement, lambda: self._render_delete_from_ir(attrs))
            if attrs.get("dml_output"):
                sql = self._open_dml_result_cursor(sql)
            if statement.metadata.get("rowcount_limit") is not None:
                sql = self._apply_rowcount_limit(
                    sql,
                    statement.statement_type,
                    statement.metadata["rowcount_limit"],
                )
            return self._format_sql_statement(sql, pad)
        if kind == StatementKind.INSERT:
            if isinstance(attrs.get("dynamic_sql_exec"), dict):
                return self._render_insert_exec_sp_executesql(attrs, pad)
            if isinstance(attrs.get("exec_call"), dict):
                return self._render_insert_exec_call(attrs, pad)
            if isinstance(attrs.get("output_into"), dict):
                sql = self._render_output_into(statement)
            else:
                sql = self._render_dml(statement, lambda: self._render_insert_from_ir(attrs))
            if attrs.get("dml_output"):
                sql = self._open_dml_result_cursor(sql)
            if statement.metadata.get("rowcount_limit") is not None:
                sql = self._apply_rowcount_limit(
                    sql,
                    statement.statement_type,
                    statement.metadata["rowcount_limit"],
                )
            if not attrs.get("dml_output") and not attrs.get("output_into"):
                sql = self._append_identity_returning(sql, attrs)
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
            then_lines = self._render_statements(
                statement.body,
                indent + 1,
                inside_exception_block,
                in_subtransaction=in_subtransaction,
            )
            result.extend(self._ensure_executable_body(then_lines, indent + 1))
            if statement.else_body:
                result.append(pad + "ELSE")
                else_lines = self._render_statements(
                    statement.else_body,
                    indent + 1,
                    inside_exception_block,
                    in_subtransaction=in_subtransaction,
                )
                result.extend(self._ensure_executable_body(else_lines, indent + 1))
            result.append(pad + "END IF;")
            return result
        if kind == StatementKind.LOOP:
            if attrs.get("loop_type") != "WHILE":
                raise PostgreSQLGenerationError(
                    f"Unsupported loop type {attrs.get('loop_type')!r}."
                )
            result = [pad + f"WHILE {self._fragment(str(attrs.get('condition', 'TRUE')))} LOOP"]
            result.extend(
                self._render_statements(
                    statement.body,
                    indent + 1,
                    inside_exception_block,
                    in_subtransaction=in_subtransaction,
                )
                or ["    " * (indent + 1) + "NULL;"]
            )
            result.append(pad + "END LOOP;")
            return result
        if kind == StatementKind.EXCEPTION and attrs.get("handler_type") == "TX_SUBTRANSACTION":
            sqlstate = str(attrs.get("sqlstate", "PTX01"))
            savepoint_name = attrs.get("savepoint_name")
            handler_action = attrs.get("rollback_handler_action")
            tracker = statement.metadata.get("transaction_depth_tracker")
            body_lines = self._render_statements(
                statement.body, indent + 1, False, in_subtransaction=True
            )
            result = []
            if savepoint_name:
                result.append(pad + f"-- Savepoint {savepoint_name} subtransaction")
            result.append(pad + "BEGIN")
            result.extend(self._ensure_executable_body(body_lines, indent + 1))
            result.append(pad + f"EXCEPTION WHEN SQLSTATE '{sqlstate}' THEN")
            handler_lines = []
            if not savepoint_name and isinstance(tracker, dict) and tracker.get("reset_sql"):
                handler_lines.append("    " * (indent + 1) + f"{tracker['reset_sql']};")
            if handler_action == "RETURN":
                handler_lines.append("    " * (indent + 1) + "RETURN;")
            elif not handler_lines:
                handler_lines.append("    " * (indent + 1) + "NULL;")
            result.extend(handler_lines)
            result.append(pad + "END;")
            return result
        if kind == StatementKind.EXCEPTION and attrs.get("handler_type") == "ERROR_STATUS_GUARD":
            exception_clause = str(
                attrs.get("exception_clause") or "EXCEPTION WHEN OTHERS THEN"
            )
            catch_body = attrs.get("catch_body", [])
            result = [pad + "BEGIN"]
            result.extend(
                self._render_statements(
                    statement.body, indent + 1, False, in_subtransaction=True
                )
                or ["    " * (indent + 1) + "NULL;"]
            )
            result.append(pad + exception_clause)
            catch_lines = self._render_statements(
                catch_body, indent + 1, True, in_subtransaction=True
            )
            result.extend(catch_lines or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END;")
            return result
        if kind == StatementKind.EXCEPTION and attrs.get("handler_type") == "TRY_CATCH":
            try_catch_rule = self._syntax_metadata.get("TRY...CATCH", {})
            if (
                self._syntax_rules.get("TRY...CATCH") != "BEGIN...EXCEPTION"
                or try_catch_rule.get("handler_name") != "try_catch_handler"
            ):
                raise PostgreSQLGenerationError(
                    "No supported database mapping is configured for SQL Server TRY/CATCH."
                )
            result = [pad + "BEGIN"]
            result.extend(
                self._render_statements(
                    statement.body, indent + 1, False, in_subtransaction=True
                )
                or ["    " * (indent + 1) + "NULL;"]
            )
            result.append(pad + "EXCEPTION WHEN OTHERS THEN")
            catch_body = attrs.get("catch_body", [])
            has_folded_diag = self._catch_body_has_folded_diagnostics(catch_body)
            context_variable = next(
                (
                    options.get("context_variable")
                    for key in ("ERROR_LINE", "ERROR_PROCEDURE")
                    if isinstance(
                        (options := self._function_handler_options.get(key)), dict
                    )
                    and isinstance(options.get("context_variable"), str)
                ),
                None,
            )
            diag_assignments = []
            if has_folded_diag and self._diag_sqlstate_var:
                diag_assignments.append(
                    f"{self._quote(self._diag_sqlstate_var)} = RETURNED_SQLSTATE"
                )
            if has_folded_diag and self._diag_message_var:
                diag_assignments.append(
                    f"{self._quote(self._diag_message_var)} = MESSAGE_TEXT"
                )
            ctx_target = context_variable or (
                self._diag_context_var if has_folded_diag else None
            )
            if ctx_target:
                diag_assignments.append(
                    f"{self._quote(ctx_target)} = PG_EXCEPTION_CONTEXT"
                )
            if diag_assignments:
                result.append(
                    "    " * (indent + 1)
                    + "GET STACKED DIAGNOSTICS "
                    + ", ".join(diag_assignments)
                    + ";"
                )
            catch_lines = self._render_statements(
                catch_body, indent + 1, True, in_subtransaction=True
            )
            if statement.metadata.get("propagate_caller_rollback"):
                if catch_lines and catch_lines[-1].strip().upper() == "RETURN;":
                    catch_lines.insert(-1, "    " * (indent + 1) + "RAISE;")
                else:
                    catch_lines.append("    " * (indent + 1) + "RAISE;")
            result.extend(catch_lines or ["    " * (indent + 1) + "NULL;"])
            result.append(pad + "END;")
            if statement.metadata.get("emit_post_try_commit") and not in_subtransaction:
                result.append(pad + "COMMIT;")
            return result
        if kind == StatementKind.ASSIGNMENT:
            omitted_comment = statement.metadata.get("omitted_tx_metadata_comment")
            if omitted_comment:
                return [pad + str(omitted_comment)]
            identity_assignment = statement.metadata.get("identity_assignment")
            if isinstance(identity_assignment, dict):
                return render_identity_assignment(
                    identity_assignment,
                    pad,
                    exp,
                    self._format_sql_statement,
                    PostgreSQLGenerationError,
                )
            mapped_sql = statement.metadata.get("postgres_sql")
            if mapped_sql is not None:
                rendered_assign = self._format_sql_statement(mapped_sql, pad)
                prefix_statements = statement.metadata.get("postgres_prefix_statements")
                if isinstance(prefix_statements, list) and prefix_statements:
                    if inside_exception_block or in_subtransaction:
                        raise PostgreSQLGenerationError(
                            "Transaction pre-statement cannot execute inside a "
                            f"PL/pgSQL EXCEPTION subtransaction: {mapped_sql}"
                        )
                    prefix_lines: list[str] = []
                    for pre_sql in prefix_statements:
                        prefix_lines.extend(
                            self._format_sql_statement(str(pre_sql), pad)
                        )
                    rendered_assign = [*prefix_lines, *rendered_assign]
                if statement.metadata.get("pg_context_line_comment"):
                    rendered_assign.insert(
                        0,
                        pad
                        + "-- PostgreSQL PG_EXCEPTION_CONTEXT reports runtime PL/pgSQL line, "
                        + "not exact SQL Server ERROR_LINE().",
                    )
                return rendered_assign
            sql = str(attrs.get("source_sql", "")).strip().rstrip(";")
            match = re.fullmatch(r"SET\s+(@?[\w$]+)\s*=\s*(.+)", sql, re.IGNORECASE | re.DOTALL)
            if not match:
                raise PostgreSQLGenerationError(f"Cannot translate SET statement: {sql}")
            target = self._target_variable(match.group(1).removeprefix("@"))
            json_subquery = attrs.get("json_subquery")
            if isinstance(json_subquery, Statement):
                json_expression = self._render_json_path_select(json_subquery)
                json_expression = json_expression.replace(
                    "\n", "\n" + pad + "    "
                )
                return [
                    pad + f"{target} := {json_expression};"
                ]
            return [pad + f"{target} := {self._fragment(match.group(2))};"]
        if kind == StatementKind.CALL:
            call = attrs.get("call")
            if isinstance(call, dict):
                rendered_call = self._render_structured_call(call)
            else:
                rendered_call = self._render_call(str(attrs.get("source_sql", "")))
            return [pad + rendered_call + ";"]
        if kind == StatementKind.DYNAMIC_SQL:
            variable = attrs.get("dynamic_sql_variable")
            if isinstance(variable, str) and variable.strip():
                execution = self._dynamic_sql_execution(attrs)
                if execution is not None:
                    query_variable, input_values, output_values, translated = execution
                    using = (
                        " USING " + ", ".join(input_values)
                        if input_values
                        else ""
                    )
                    if output_values:
                        if not translated:
                            raise PostgreSQLGenerationError(
                                "sp_executesql OUTPUT parameters require a translated dynamic query; "
                                "the query is assembled from SQL fragments that the converter "
                                "cannot safely translate yet."
                            )
                        return [
                            pad
                            + f"EXECUTE {query_variable} INTO {', '.join(output_values)}{using};"
                        ]
                else:
                    query_variable = self._target_variable(variable)
                    using = ""
                dynamic_context = attrs.get("dynamic_sql_context", {})
                query_returns_rows = self._dynamic_query_returns_rows(
                    dynamic_context
                )
                if query_returns_rows is False:
                    return [pad + f"EXECUTE {query_variable}{using};"]
                try:
                    cursor_name = next(self._result_cursors)
                except StopIteration as exc:
                    raise PostgreSQLGenerationError(
                        "No result cursor was allocated for dynamic SQL."
                    ) from exc
                self._has_opened_result_cursor = True
                if execution is not None and execution[1]:
                    using = " USING " + ", ".join(execution[1])
                if query_returns_rows is True:
                    return [
                        pad
                        + f"OPEN {self._quote(cursor_name)} FOR EXECUTE {query_variable}{using};"
                    ]
                return [
                    pad + f"IF {query_variable} ~* '^[[:space:]]*(SELECT|WITH)([[:space:]]|$)' THEN",
                    pad + f"    OPEN {self._quote(cursor_name)} FOR EXECUTE {query_variable}{using};",
                    pad + "ELSE",
                    pad + f"    EXECUTE {query_variable}{using};",
                    pad + "END IF;",
                ]
            raise PostgreSQLGenerationError(
                "Dynamic SQL must reference a declared SQL variable or use INSERT ... EXEC sp_executesql."
            )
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
            return self._render_transaction_lines(
                str(attrs.get("source_sql", "")),
                indent,
                inside_exception_block=inside_exception_block,
                in_subtransaction=in_subtransaction,
                transaction_action=statement.metadata.get("transaction_action"),
                depth_tracker=statement.metadata.get("transaction_depth_tracker"),
                savepoint_name=statement.metadata.get("savepoint_name"),
                savepoint_sqlstate=statement.metadata.get("savepoint_sqlstate"),
            )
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
            return self._format_sql_statement(rendered, pad) if rendered else []
        if kind in {StatementKind.CURSOR, StatementKind.GOTO, StatementKind.OTHER, StatementKind.HANDLER}:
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
        table_references = [attrs.get("from")]
        table_references.extend(
            join.get("table")
            for join in attrs.get("joins", [])
            if isinstance(join, dict)
        )
        has_system_time_as_of = any(
            isinstance(table, dict) and table.get("system_time_as_of") is not None
            for table in table_references
        )
        if attrs.get("json_output"):
            sql = self._render_json_path_select(statement)
            # _render_json_path_select returns a scalar expression so it can
            # also be reused by assignments and INSERT sources. A refcursor,
            # however, must be opened FOR a query, not for a bare expression.
            if intent == SelectIntent.RESULT_SET.value:
                sql = f"SELECT {sql}"
        elif intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            sql = self._render_select_from_ir(statement, intent)
        elif has_system_time_as_of:
            # SQLGlot cannot preserve SQL Server's temporal-table semantics;
            # render this query from IR so _render_table applies the period filter.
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
                source_key = "##GLOBAL_TEMP" if into_target.startswith("##") else "#LOCAL_TEMP"
                rule = self._temp_table_rule(source_key)
                target = self._identifier_path(into_target)
                prefix = self._temp_table_create_prefix(rule)
                commit_clause = self._temp_table_commit_clause(rule)
            else:
                target = self._render_table(into_target)
                prefix = "CREATE TABLE"
                commit_clause = ""
            sql = f"{prefix} {target}{commit_clause} AS\n{sql.rstrip().rstrip(';')}"
            if into_target.startswith("#"):
                message = self._temp_table_message(rule, into_target.lstrip("#"))
                if message:
                    sql = f"{message}\n{sql}"

        if intent == SelectIntent.RESULT_SET.value:
            if statement.metadata.get("catch_before_throw_cursor_suppressed"):
                perform_sql = re.sub(
                    r"^\s*SELECT\b",
                    "PERFORM",
                    sql.strip().rstrip(";"),
                    count=1,
                    flags=re.IGNORECASE,
                )
                return (
                    "-- Diagnostic SELECT downgraded to PERFORM before propagating "
                    "exception\n"
                    f"{perform_sql}"
                )
            try:
                cursor_name = next(self._result_cursors)
            except StopIteration as exc:
                raise PostgreSQLGenerationError("No result cursor was allocated for SELECT.") from exc
            sql = f"OPEN {self._quote(cursor_name)} FOR\n    {sql}"
            self._has_opened_result_cursor = True
        elif intent == SelectIntent.SCALAR_RESULT.value:
            try:
                output_name = next(self._scalar_results)
            except StopIteration as exc:
                raise PostgreSQLGenerationError(
                    "No output parameter was allocated for scalar SELECT."
                ) from exc
            columns = attrs.get("columns", [])
            simple_scalar = (
                len(columns) == 1
                and not attrs.get("from")
                and not attrs.get("joins")
                and not attrs.get("where")
                and not attrs.get("group_by")
                and not attrs.get("having")
                and not attrs.get("order_by")
                and attrs.get("top_limit") is None
            )
            if simple_scalar:
                expression = self._render_column_expression(
                    columns[0], translate_tsql=True
                )
                sql = f"{self._quote(output_name)} := {expression}"
            else:
                sql = (
                    f"SELECT * INTO {self._quote(output_name)} FROM (\n"
                    f"{sql}\n) AS scalar_result"
                )
        return sql

    def _render_json_path_select(self, statement: Statement) -> str:
        json_output = statement.attributes.get("json_output", {})
        mapping_key = str(json_output.get("mapping_key", "")).upper()
        mapping = self._source_mappings.get("JSON", {}).get(mapping_key, {})
        metadata = mapping.get("metadata", {})
        options = metadata.get("handler_options", {}) if isinstance(metadata, dict) else {}
        if not isinstance(options, dict):
            raise PostgreSQLGenerationError(
                f"Database JSON mapping {mapping_key!r} has invalid handler_options."
            )
        options = dict(options)
        for option_key in json_output.get("option_mappings", []):
            option_mapping = self._source_mappings.get("JSON", {}).get(
                str(option_key).upper(), {}
            )
            option_metadata = option_mapping.get("metadata", {})
            option_values = (
                option_metadata.get("handler_options", {})
                if isinstance(option_metadata, dict)
                else {}
            )
            if isinstance(option_values, dict):
                options.update(option_values)
        required = {
            "path_separator",
            "object_constructor",
            "array_aggregate",
            "array_mode",
            "null_mode",
            "empty_array_expression",
            "omit_null_function",
            "rows_alias",
            "row_alias",
            "single_row_limit",
            "array_result_template",
            "text_result_template",
        }
        if json_output.get("root") is not None:
            required.add("root_result_template")
        missing = sorted(key for key in required if not options.get(key))
        if missing:
            raise PostgreSQLGenerationError(
                f"Database JSON mapping {mapping_key!r} is missing options: "
                + ", ".join(missing)
            )
        if statement.intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            raise PostgreSQLGenerationError(
                "FOR JSON PATH cannot be combined with SELECT variable assignment in the current IR."
            )

        row_expression = self._json_path_object(
            statement.attributes.get("columns", []), options
        )
        null_mode = str(options["null_mode"]).casefold()
        if null_mode == "omit":
            row_expression = (
                f"{options['omit_null_function']}({row_expression})"
            )
        elif null_mode != "include":
            raise PostgreSQLGenerationError(
                f"Unsupported null_mode in JSON mapping: {null_mode!r}."
            )

        row_alias = self._quote(str(options["row_alias"]))
        rows_alias = self._quote(str(options["rows_alias"]))
        array_mode = str(options["array_mode"]).casefold()
        attrs = statement.attributes
        can_aggregate_directly = array_mode == "array" and not any(
            attrs.get(key)
            for key in ("distinct", "group_by", "having", "top_limit")
        )
        order_items = statement.attributes.get("order_by", [])
        order_columns: list[tuple[str, str]] = []
        projection = f"{row_expression} AS {row_alias}"
        if array_mode == "array" and not can_aggregate_directly:
            for index, item in enumerate(order_items):
                order_sql = str(item).strip()
                suffix = re.match(
                    r"(?is)^(.*?)(?:\s+(ASC|DESC))?(?:\s+NULLS\s+(FIRST|LAST))?$",
                    order_sql,
                )
                if not suffix or not suffix.group(1).strip():
                    raise PostgreSQLGenerationError(
                        f"Cannot safely render FOR JSON PATH ordering: {order_sql!r}."
                    )
                column_alias = self._quote(f"__json_order_{index}")
                projection += (
                    f", {self._fragment(suffix.group(1).strip())} AS {column_alias}"
                )
                direction = f" {suffix.group(2)}" if suffix.group(2) else ""
                nulls = f" NULLS {suffix.group(3)}" if suffix.group(3) else ""
                order_columns.append((column_alias, direction + nulls))
        if array_mode == "single_object":
            is_single_expression = not any(
                attrs.get(key)
                for key in (
                    "from",
                    "joins",
                    "where",
                    "group_by",
                    "having",
                    "order_by",
                    "distinct",
                    "top_limit",
                )
            )
            if is_single_expression:
                # A SELECT of constants without a row source produces exactly
                # one row. WITHOUT_ARRAY_WRAPPER can therefore use the object
                # expression directly instead of wrapping it in two SELECTs.
                result = row_expression
            else:
                inner_select = self._render_select_from_ir(
                    statement, None, projection=projection
                )
                result = (
                    f"(SELECT {rows_alias}.{row_alias} FROM ({inner_select}) AS "
                    f"{rows_alias} {options['single_row_limit']})"
                )
        elif array_mode == "array":
            if can_aggregate_directly:
                aggregate_order = ""
                if order_items:
                    direct_order = []
                    for item in order_items:
                        order_sql = str(item).strip()
                        suffix = re.match(
                            r"(?is)^(.*?)(?:\s+(ASC|DESC))?(?:\s+NULLS\s+(FIRST|LAST))?$",
                            order_sql,
                        )
                        if not suffix or not suffix.group(1).strip():
                            raise PostgreSQLGenerationError(
                                f"Cannot safely render FOR JSON PATH ordering: {order_sql!r}."
                            )
                        direction = f" {suffix.group(2)}" if suffix.group(2) else ""
                        nulls = f" NULLS {suffix.group(3)}" if suffix.group(3) else ""
                        direct_order.append(
                            f"{self._fragment(suffix.group(1).strip())}{direction}{nulls}"
                        )
                    aggregate_order = " ORDER BY " + ", ".join(direct_order)
                aggregate = (
                    f"{options['array_aggregate']}({row_expression}"
                    f"{aggregate_order})"
                )
                array_value = options["array_result_template"].format(
                    aggregate=aggregate,
                    empty_array=options["empty_array_expression"],
                )
                array_query = self._render_select_from_ir(
                    statement,
                    None,
                    projection=array_value,
                    include_order_by=False,
                )
                result = f"({array_query})"
            else:
                inner_select = self._render_select_from_ir(
                    statement, None, projection=projection
                )
                aggregate_order = ""
                if order_columns:
                    aggregate_items = ", ".join(
                        f"{rows_alias}.{column}{sort_order}"
                        for column, sort_order in order_columns
                    )
                    aggregate_order = f" ORDER BY {aggregate_items}"
                aggregate = (
                    f"{options['array_aggregate']}({rows_alias}.{row_alias}"
                    f"{aggregate_order})"
                )
                array_value = options["array_result_template"].format(
                    aggregate=aggregate,
                    empty_array=options["empty_array_expression"],
                )
                result = (
                    f"(SELECT {array_value} FROM ({inner_select}) AS {rows_alias})"
                )
        else:
            raise PostgreSQLGenerationError(
                f"Unsupported array_mode in JSON mapping: {array_mode!r}."
            )

        root_name = json_output.get("root")
        if root_name is not None:
            result = options["root_result_template"].format(
                object_constructor=options["object_constructor"],
                root_literal=self._sql_string_literal(str(root_name)),
                value=result,
            )
        return options["text_result_template"].format(value=result)

    def _json_path_object(self, columns, options: dict) -> str:
        separator = str(options["path_separator"])
        if not separator:
            raise PostgreSQLGenerationError(
                "The database JSON mapping has an empty path separator."
            )
        tree = {}
        for column in columns:
            alias = str(column.get("alias") or "").strip()
            if not alias and column.get("kind") == "COLUMN":
                alias = str(column.get("name") or "").strip()
            if not alias:
                raise PostgreSQLGenerationError(
                    "FOR JSON PATH requires an alias for each expression column."
                )
            path = [part for part in alias.split(separator) if part]
            if not path:
                raise PostgreSQLGenerationError(
                    f"Invalid FOR JSON PATH alias: {alias!r}."
                )
            node = tree
            for part in path[:-1]:
                existing = node.get(part)
                if existing is None:
                    existing = {}
                    node[part] = existing
                if not isinstance(existing, dict):
                    raise PostgreSQLGenerationError(
                        f"Conflicting FOR JSON PATH aliases at {part!r}."
                    )
                node = existing
            if path[-1] in node:
                raise PostgreSQLGenerationError(
                    f"Duplicate FOR JSON PATH alias: {alias!r}."
                )
            node[path[-1]] = self._render_column_expression(
                column, translate_tsql=True
            )

        def render_object(values, depth=0):
            lines = [f"{options['object_constructor']}("]
            item_indent = "    " * (depth + 1)
            closing_indent = "    " * depth
            items = list(values.items())
            for index, (key, value) in enumerate(items):
                comma = "," if index < len(items) - 1 else ""
                key_literal = self._sql_string_literal(key)
                if isinstance(value, dict):
                    nested = render_object(value, depth + 1).splitlines()
                    lines.append(f"{item_indent}{key_literal}, {nested[0]}")
                    lines.extend(f"{item_indent}{line}" for line in nested[1:])
                    if comma:
                        lines[-1] += comma
                else:
                    lines.append(f"{item_indent}{key_literal}, {value}{comma}")
            lines.append(f"{closing_indent})")
            return "\n".join(lines)

        return render_object(tree)

    @staticmethod
    def _sql_string_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def _render_select_from_ir(
        self,
        statement: Statement,
        intent: str | None,
        projection: str | None = None,
        *,
        translate_tsql_expressions: bool = False,
        include_order_by: bool = True,
    ) -> str:
        attrs = statement.attributes
        columns = attrs.get("columns", [])
        if not columns:
            raise PostgreSQLGenerationError("SELECT IR has no columns.")
        from_clause = attrs.get("from")
        openjson_references = self._openjson_renderer.column_references(from_clause)
        rendered_columns = projection or ", ".join(
            self._render_column(
                item,
                translate_tsql=translate_tsql_expressions,
                openjson_references=openjson_references,
            )
            for item in columns
        )
        sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "") + rendered_columns

        if intent == SelectIntent.VARIABLE_ASSIGNMENT.value:
            assignments = [item for item in columns if item.get("kind") == "VARIABLE_ASSIGNMENT"]
            if not assignments:
                raise PostgreSQLGenerationError("SELECT variable assignment has no targets.")
            sql = "SELECT " + ("DISTINCT " if attrs.get("distinct") else "")
            sql += ", ".join(
                self._translate_tsql_expression(
                    str(item.get("expression") or "")
                )
                for item in assignments
            )
            targets = ", ".join(
                self._target_variable(str(item["target"]).removeprefix("@"))
                for item in assignments
            )
            sql += f" INTO {targets}"

        # Push the temporal filter into WHERE only for a single base table.
        # Joined temporal sources keep the derived-table form to preserve join semantics.
        temporal_from = (
            from_clause
            if isinstance(from_clause, dict)
            and from_clause.get("system_time_as_of") is not None
            and not attrs.get("joins")
            else None
        )
        temporal_comment = None
        temporal_predicate = None
        if temporal_from:
            source_table = dict(temporal_from)
            source_table.pop("system_time_as_of", None)
            sql += "\n    FROM " + self._render_table(source_table)
            qualifier = (
                self._quote(str(temporal_from["alias"]))
                if temporal_from.get("alias")
                else self._qualified_name(
                    temporal_from.get("schema"), temporal_from.get("name", "")
                )
            )
            temporal_predicate, temporal_comment = self._render_system_time_filter(
                temporal_from, qualifier
            )
        elif from_clause:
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
        where_clauses = []
        if temporal_predicate:
            where_clauses.append(f"({temporal_predicate})")
        if attrs.get("where"):
            where_clauses.append(f"({self._fragment(str(attrs['where']))})")
        if where_clauses:
            if temporal_comment:
                sql += "\n    " + temporal_comment
            sql += "\n    WHERE " + " AND ".join(where_clauses)
        if attrs.get("group_by"):
            sql += "\n    GROUP BY " + ", ".join(self._fragment(str(item)) for item in attrs["group_by"])
        if attrs.get("having"):
            sql += "\n    HAVING " + self._fragment(str(attrs["having"]))
        if include_order_by and attrs.get("order_by"):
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
        sql = strip_tsql_national_string_prefixes(sql)
        return [pad + sql.replace("\n", "\n" + pad).rstrip().rstrip(";") + ";"]

    def _render_dml(self, statement: Statement, fallback) -> str:
        """Use the converted SQL fragment when present, otherwise render the IR."""
        postgres_sql = statement.metadata.get("postgres_sql")
        if postgres_sql is not None:
            if (
                statement.statement_type == StatementKind.UPDATE
                and not statement.attributes.get("dml_output")
            ):
                postgres_sql = self._unqualify_update_targets(postgres_sql)
            sql = postgres_sql
        else:
            self._ensure_ir_fallback_safe(statement)
            sql = fallback()
        insert_clause = statement.attributes.get("insert_clause")
        if statement.statement_type == StatementKind.INSERT and insert_clause:
            sql = self._inject_insert_clause(sql, str(insert_clause))
        return sql

    @staticmethod
    def _inject_insert_clause(sql: str, clause: str) -> str:
        """Insert a configured clause between an INSERT target and its source."""
        clause = clause.strip()
        if not re.fullmatch(r"[A-Za-z_][\w$]*(?:\s+[A-Za-z_][\w$]*)*", clause):
            raise PostgreSQLGenerationError(
                f"Invalid configured INSERT clause: {clause!r}."
            )
        if re.search(rf"(?i)\b{re.escape(clause).replace(r'\ ', r'\s+')}\b", sql):
            return sql
        match = re.search(
            r"(?is)^(?P<head>\s*INSERT\s+INTO\b[\s\S]*?)"
            r"(?P<source>\s+(?:VALUES|SELECT|WITH|DEFAULT)\b)",
            sql,
        )
        if match is None:
            raise PostgreSQLGenerationError(
                "Could not place the configured clause in the PostgreSQL INSERT."
            )
        return (
            match.group("head").rstrip()
            + " "
            + clause
            + match.group("source")
            + sql[match.end():]
        )

    def _open_dml_result_cursor(self, sql: str) -> str:
        """Expose DML RETURNING rows through a refcursor using one shared wrapper."""
        cursor_name = self._next_result_cursor()
        cte_name = self._unique_internal_name(f"{cursor_name}_output_rows", sql)
        quoted_cte = self._quote(cte_name)
        query = (
            f"WITH {quoted_cte} AS (\n"
            f"    {sql}\n"
            f")\n"
            f"SELECT * FROM {quoted_cte}"
        )
        return self._open_query_result_cursor(query, cursor_name)

    def _open_query_result_cursor(self, query: str, cursor_name: str | None = None) -> str:
        cursor_name = cursor_name or self._next_result_cursor()
        self._has_opened_result_cursor = True
        return f"OPEN {self._quote(cursor_name)} FOR\n    {query}"

    def _next_result_cursor(self) -> str:
        try:
            return next(self._result_cursors)
        except StopIteration as exc:
            raise PostgreSQLGenerationError(
                "No result cursor was allocated for DML OUTPUT."
            ) from exc

    @staticmethod
    def _dynamic_query_returns_rows(context: object) -> bool | None:
        if not isinstance(context, dict):
            return None
        known = context.get("query_returns_rows")
        if isinstance(known, bool):
            return known
        translated_query = context.get("translated_query")
        if not isinstance(translated_query, str) or not translated_query.strip():
            return None
        try:
            parsed = sqlglot.parse_one(translated_query, read="postgres")
        except sqlglot.errors.ParseError:
            return None
        return isinstance(parsed, exp.Select) or bool(parsed.args.get("returning"))

    def _render_update_output_for_older_postgres(
        self, statement: Statement, postgres_sql: str
    ) -> str:
        """Capture UPDATE old/new values without PostgreSQL 18 RETURNING aliases."""
        output_items = statement.metadata.get("dml_output_returning")
        if not isinstance(output_items, list) or not output_items:
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT is missing translated RETURNING expressions."
            )
        try:
            update = sqlglot.parse_one(postgres_sql, read="postgres")
        except Exception as exc:
            raise PostgreSQLGenerationError(
                "Could not parse UPDATE OUTPUT for PostgreSQL 17 row capture."
            ) from exc
        if not isinstance(update, exp.Update):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT did not translate to an UPDATE statement."
            )
        target = update.this
        if not isinstance(target, exp.Table) or target.args.get("joins"):
            raise PostgreSQLGenerationError(
                "PostgreSQL 17 UPDATE OUTPUT currently requires a simple table target."
            )
        if update.args.get("from_"):
            raise PostgreSQLGenerationError(
                "PostgreSQL 17 UPDATE OUTPUT with a source FROM clause is not supported yet."
            )

        old_columns = []
        old_column_keys = set()
        for item in output_items:
            for column in re.findall(r"(?i)\bold_row\.([A-Za-z_][\w$]*)", str(item)):
                if column.casefold() not in old_column_keys:
                    old_columns.append(column)
                    old_column_keys.add(column.casefold())
            if re.search(r"(?i)\bold_row\s*\.\s*\*", str(item)):
                raise PostgreSQLGenerationError(
                    "PostgreSQL 17 UPDATE OUTPUT with DELETED.* requires explicit columns."
                )

        if not old_columns:
            target_alias_sql = self._quote(target.alias or target.name)
            returning = [
                re.sub(r"(?i)\bnew_row\.", f"{target_alias_sql}.", str(item))
                for item in output_items
            ]
            existing_with = update.args.get("with_")
            if existing_with is not None:
                existing_ctes = [
                    item.sql(dialect="postgres")
                    for item in existing_with.expressions
                ]
                recursive = " RECURSIVE" if existing_with.args.get("recursive") else ""
                update.set("with_", None)
            else:
                existing_ctes = []
                recursive = ""
            updated_rows_name = self._unique_internal_name(
                "__mssql_updated_rows", postgres_sql + " " + " ".join(output_items)
            )
            updated_rows_cte = (
                f"{self._quote(updated_rows_name)} AS (\n"
                f"        {update.sql(dialect='postgres').rstrip().rstrip(';')}\n"
                f"        RETURNING {', '.join(returning)}\n"
                "    )"
            )
            return (
                f"WITH{recursive} "
                + ",\n    ".join([*existing_ctes, updated_rows_cte])
                + f"\nSELECT * FROM {self._quote(updated_rows_name)}"
            )

        used_sql = postgres_sql + " " + " ".join(map(str, output_items))
        target_alias = target.alias or target.name
        target_alias_sql = self._quote(target_alias)
        snapshot_name = self._unique_internal_name("__mssql_old_rows", used_sql)
        used_sql += " " + snapshot_name
        snapshot_alias = self._unique_internal_name("__mssql_old", used_sql)
        used_sql += " " + snapshot_alias
        tableoid_name = self._unique_internal_name("__mssql_tableoid", used_sql)
        used_sql += " " + tableoid_name
        ctid_name = self._unique_internal_name("__mssql_ctid", used_sql)
        used_sql += " " + ctid_name

        old_column_aliases = {}
        old_projections = [
            f"{target_alias_sql}.tableoid AS {self._quote(tableoid_name)}",
            f"{target_alias_sql}.ctid AS {self._quote(ctid_name)}",
        ]
        for column in old_columns:
            alias = self._unique_internal_name(f"__old_{column}", used_sql)
            used_sql += " " + alias
            old_column_aliases[column.casefold()] = alias
            old_projections.append(
                f"{target_alias_sql}.{self._identifier_path(column)} AS {self._quote(alias)}"
            )

        where = update.args.get("where")
        where_sql = f" {where.sql(dialect='postgres')}" if where is not None else ""
        target_source = target.copy()
        target_source.set("alias", None)
        old_rows_cte = (
            f"{self._quote(snapshot_name)} AS (\n"
            f"        SELECT {', '.join(old_projections)}\n"
            f"        FROM {target_source.sql(dialect='postgres')} AS {target_alias_sql}"
            f"{where_sql}\n        FOR UPDATE\n    )"
        )

        snapshot_table = exp.Table(
            this=exp.Identifier(this=snapshot_name, quoted=True),
            alias=exp.TableAlias(this=exp.Identifier(this=snapshot_alias, quoted=True)),
        )
        update.set("from_", exp.From(this=snapshot_table))
        identity = exp.And(
            this=exp.EQ(
                this=exp.Column(this=exp.Identifier(this="tableoid"), table=exp.Identifier(this=target_alias)),
                expression=exp.Column(this=exp.Identifier(this=tableoid_name, quoted=True), table=exp.Identifier(this=snapshot_alias, quoted=True)),
            ),
            expression=exp.EQ(
                this=exp.Column(this=exp.Identifier(this="ctid"), table=exp.Identifier(this=target_alias)),
                expression=exp.Column(this=exp.Identifier(this=ctid_name, quoted=True), table=exp.Identifier(this=snapshot_alias, quoted=True)),
            ),
        )
        update.set(
            "where",
            exp.Where(this=identity),
        )

        returning = []
        for item in output_items:
            expression = str(item)
            for column, alias in old_column_aliases.items():
                expression = re.sub(
                    rf"(?i)\bold_row\.{re.escape(column)}\b",
                    f"{self._quote(snapshot_alias)}.{self._quote(alias)}",
                    expression,
                )
            expression = re.sub(
                r"(?i)\bnew_row\.", f"{target_alias_sql}.", expression
            )
            returning.append(expression)
        existing_with = update.args.get("with_")
        if existing_with is not None:
            existing_ctes = [item.sql(dialect="postgres") for item in existing_with.expressions]
            recursive = " RECURSIVE" if existing_with.args.get("recursive") else ""
            update.set("with_", None)
        else:
            existing_ctes = []
            recursive = ""
        updated_rows_name = self._unique_internal_name(
            "__mssql_updated_rows", used_sql + " " + snapshot_name
        )
        update_sql = update.sql(dialect="postgres").rstrip().rstrip(";")
        updated_rows_cte = (
            f"{self._quote(updated_rows_name)} AS (\n"
            f"        {update_sql}\n"
            f"        RETURNING {', '.join(returning)}\n"
            "    )"
        )
        all_ctes = [*existing_ctes, old_rows_cte, updated_rows_cte]
        return (
            f"WITH{recursive} "
            + ",\n    ".join(all_ctes)
            + f"\nSELECT * FROM {self._quote(updated_rows_name)}"
        )

    @staticmethod
    def _apply_rowcount_limit(sql: str, statement_kind: StatementKind, limit: int) -> str:
        """Apply SQL Server SET ROWCOUNT to a translated SELECT or INSERT SELECT."""
        if statement_kind not in {StatementKind.SELECT, StatementKind.INSERT}:
            raise PostgreSQLGenerationError(
                "SET ROWCOUNT on UPDATE or DELETE needs a row-target rewrite, "
                "which is not available for this statement shape."
            )
        try:
            parsed = sqlglot.parse_one(sql, read="postgres")
        except Exception as exc:
            raise PostgreSQLGenerationError(
                "Could not apply SET ROWCOUNT to the translated SQL statement."
            ) from exc

        query = parsed if isinstance(parsed, exp.Select) else (
            parsed.args.get("expression")
            if isinstance(parsed, exp.Insert)
            else None
        )
        if not isinstance(query, exp.Select):
            raise PostgreSQLGenerationError(
                "SET ROWCOUNT can only be applied to SELECT or INSERT ... SELECT."
            )

        limit_expression = exp.Literal.number(limit)
        existing = query.args.get("limit")
        if existing is not None:
            current_limit = existing.expression
            if isinstance(current_limit, exp.Literal) and not current_limit.is_string:
                limit_expression = exp.Literal.number(
                    min(limit, int(current_limit.this))
                )
            else:
                limit_expression = exp.Least(
                    expressions=[current_limit.copy(), limit_expression]
                )
        query.set("limit", exp.Limit(expression=limit_expression))
        return parsed.sql(dialect="postgres")

    @staticmethod
    def _unqualify_update_targets(sql: str) -> str:
        """Remove relation qualifiers from PostgreSQL UPDATE assignment targets."""
        try:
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

    @staticmethod
    def _unique_internal_name(base: str, source_sql: str) -> str:
        """Choose an internal SQL identifier absent from the supplied SQL."""
        used_names = {
            name.casefold()
            for name in re.findall(r"[A-Za-z_][A-Za-z0-9_$]*", source_sql)
        }
        candidate = base
        suffix = 2
        while candidate.casefold() in used_names:
            candidate = f"{base}_{suffix}"
            suffix += 1
        return candidate

    def _render_output_into(self, statement: Statement) -> str:
        """Route INSERT/DELETE OUTPUT INTO through a data-modifying CTE."""
        output = statement.attributes.get("output_into")
        postgres_sql = statement.metadata.get("postgres_sql")
        if not isinstance(output, dict):
            raise PostgreSQLGenerationError(
                "DML OUTPUT INTO requires structured output metadata."
            )
        source_kind = statement.statement_type
        expected_type = exp.Insert if source_kind == StatementKind.INSERT else exp.Delete
        image_name = "INSERTED" if source_kind == StatementKind.INSERT else "DELETED"
        operation = source_kind.value
        if not isinstance(postgres_sql, str):
            if (
                source_kind == StatementKind.DELETE
                and statement.attributes.get("has_cte")
            ):
                raise PostgreSQLGenerationError(
                    "Could not translate DELETE OUTPUT INTO with a CTE; refusing to omit the CTE."
                )
            fallback_statement = deepcopy(statement)
            fallback_statement.original_sql = str(
                output.get("source_sql_without_output")
                or statement.original_sql
                or ""
            )
            fallback = (
                (lambda: self._render_insert_from_ir(fallback_statement.attributes))
                if source_kind == StatementKind.INSERT
                else (lambda: self._render_delete_from_ir(fallback_statement.attributes))
            )
            postgres_sql = self._render_dml(fallback_statement, fallback)
        target_source = str(output.get("target", "")).strip()
        if not target_source:
            raise PostgreSQLGenerationError("INSERT OUTPUT INTO has no destination target.")

        target_variable = target_source.startswith("@")
        declaration = None
        if target_variable:
            target_key = target_source.lstrip("@").casefold()
            declaration = getattr(self, "_table_variable_declarations", {}).get(target_key)
            if declaration is None:
                raise PostgreSQLGenerationError(
                    f"INSERT OUTPUT INTO target {target_source} is not a declared table variable."
                )
        declared_columns = (
            declaration.metadata.get("columns", []) if declaration is not None else []
        )
        raw_columns = output.get("columns")
        if raw_columns is not None:
            if not isinstance(raw_columns, list):
                raise PostgreSQLGenerationError(
                    "INSERT OUTPUT INTO destination columns must be a list."
                )
            destination_columns = [str(column).strip() for column in raw_columns]
        elif declared_columns:
            destination_columns = [
                str(column.get("name", "")).strip() for column in declared_columns
            ]
        else:
            destination_columns = []

        expressions = output.get("expressions")
        if not isinstance(expressions, list) or not expressions:
            raise PostgreSQLGenerationError(
                f"{operation} OUTPUT INTO requires at least one output expression."
            )
        star_pattern = rf"\s*(?:{image_name}\s*\.\s*)?\*\s*"
        star_expressions = [
            bool(re.fullmatch(star_pattern, str(item), re.IGNORECASE))
            for item in expressions
        ]
        if any(star_expressions) and not all(star_expressions):
            raise PostgreSQLGenerationError(
                f"{image_name}.* cannot be mixed with other OUTPUT expressions."
            )
        if destination_columns and not all(star_expressions) and len(destination_columns) != len(expressions):
            raise PostgreSQLGenerationError(
                f"{operation} OUTPUT expression count must match the destination column count."
            )

        try:
            insert = sqlglot.parse_one(postgres_sql, read="postgres")
        except Exception as exc:
            raise PostgreSQLGenerationError(
                f"Could not parse translated {operation} for OUTPUT INTO capture."
            ) from exc
        if not isinstance(insert, expected_type):
            raise PostgreSQLGenerationError(
                f"{operation} OUTPUT INTO did not translate to a PostgreSQL {operation}."
            )
        if insert.args.get("returning"):
            raise PostgreSQLGenerationError(
                f"{operation} OUTPUT INTO cannot be combined with another RETURNING clause."
            )

        target_sql = (
            self._fragment(target_source)
            if target_variable
            else self._identifier_path(target_source)
        )
        if destination_columns:
            if declaration is not None:
                rendered_columns = []
                for name in destination_columns:
                    normalized = name.strip().strip("[]\"").casefold()
                    declaration_column = next(
                        (
                            column
                            for column in declared_columns
                            if str(column.get("name", ""))
                            .strip()
                            .strip("[]\"")
                            .casefold()
                            == normalized
                        ),
                        None,
                    )
                    if declaration_column is None:
                        raise PostgreSQLGenerationError(
                            f"OUTPUT INTO column {name!r} is not declared on table variable {target_source}."
                        )
                    rendered_columns.append(
                        self._table_variable_column_name(declaration_column)
                    )
            else:
                rendered_columns = [self._identifier_path(name) for name in destination_columns]
            target_sql += " (" + ", ".join(rendered_columns) + ")"

        used_sql = postgres_sql + " " + target_source + " " + " ".join(map(str, expressions))
        cte_name = self._unique_internal_name("inserted_output_rows", used_sql)
        if all(star_expressions):
            returning_sql = "*"
            select_sql = "*"
        else:
            projected = []
            selected = []
            for index, source_expression in enumerate(expressions, start=1):
                expression = re.sub(
                    rf"(?i)\b{image_name}\s*\.\s*", "", str(source_expression).strip()
                )
                invalid_image = "DELETED" if image_name == "INSERTED" else "INSERTED"
                if re.search(rf"(?i)\b{invalid_image}\s*\.", expression):
                    raise PostgreSQLGenerationError(
                        f"{operation} OUTPUT INTO cannot reference {invalid_image} rows."
                    )
                translated = self._translate_tsql_expression(expression)
                alias = self._unique_internal_name(f"output_value_{index}", used_sql)
                used_sql += " " + alias
                projected.append(f"{translated} AS {self._quote(alias)}")
                selected.append(self._quote(alias))
            returning_sql = ", ".join(projected)
            select_sql = ", ".join(selected)

        insert_sql = insert.sql(dialect="postgres").rstrip().rstrip(";")
        insert_sql += "\nRETURNING " + returning_sql
        return (
            f"WITH {self._quote(cte_name)} AS (\n"
            f"    {insert_sql}\n"
            f")\n"
            f"INSERT INTO {target_sql}\n"
            f"SELECT {select_sql} FROM {self._quote(cte_name)}"
        )

    def _render_update_output_into(self, statement: Statement) -> str:
        """Capture UPDATE OUTPUT INTO using PostgreSQL 18+ OLD/NEW RETURNING."""
        output = statement.attributes.get("output_into")
        postgres_sql = statement.metadata.get("postgres_sql")
        if not isinstance(output, dict) or not isinstance(postgres_sql, str):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT INTO requires a translated UPDATE and structured output metadata."
            )
        target_source = str(output.get("target", "")).strip()
        if not target_source.startswith("@"):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT INTO currently requires a declared table-variable target."
            )
        target_key = target_source.lstrip("@").casefold()
        declaration = getattr(self, "_table_variable_declarations", {}).get(target_key)
        if declaration is None:
            raise PostgreSQLGenerationError(
                f"UPDATE OUTPUT INTO target {target_source} is not a declared table variable."
            )

        declared_columns = declaration.metadata.get("columns", [])
        if isinstance(output.get("columns"), list):
            destination_columns = [str(item).strip() for item in output["columns"]]
        elif output.get("columns"):
            destination_columns = [
                item.strip()
                for item in str(output["columns"]).strip().strip("() ").split(",")
                if item.strip()
            ]
        else:
            destination_columns = [str(item.get("name", "")) for item in declared_columns]
        expressions = output.get("expressions", [])
        if not expressions or len(expressions) != len(destination_columns):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT expression count must match the table-variable destination columns."
            )
        if any(re.search(r"(?:INSERTED|DELETED)\s*\.\s*\*", str(item), re.IGNORECASE)
               for item in expressions):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT INTO with INSERTED.* or DELETED.* needs explicit output columns."
            )

        try:
            update = sqlglot.parse_one(postgres_sql, read="postgres")
        except Exception as exc:
            raise PostgreSQLGenerationError(
                "Could not parse translated UPDATE for OUTPUT INTO capture."
            ) from exc
        if not isinstance(update, exp.Update):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT INTO did not translate to a PostgreSQL UPDATE statement."
            )

        target = update.this
        if not isinstance(target, exp.Table):
            raise PostgreSQLGenerationError(
                "UPDATE OUTPUT INTO requires a named UPDATE target table."
            )

        readable_target = re.sub(r"[^A-Za-z0-9_$]", "_", target_key).lower()
        if not readable_target or not re.match(r"[A-Za-z_]", readable_target):
            readable_target = "table_variable_" + readable_target
        used_names_sql = postgres_sql + " " + " ".join(map(str, expressions))
        updated_cte_name = self._unique_internal_name(
            f"{readable_target}_updated_rows", used_names_sql
        )
        used_names_sql += " " + updated_cte_name
        target_alias_node = target.args.get("alias")
        if target_alias_node is not None and target_alias_node.this is not None:
            target_alias = target_alias_node.this.copy()
        elif isinstance(target.this, exp.Identifier):
            target_alias = target.this.copy()
            target.set("alias", exp.TableAlias(this=target_alias.copy()))
        else:
            raise PostgreSQLGenerationError(
                "Could not resolve the UPDATE target alias for OUTPUT capture."
            )
        target_alias_sql = target_alias.sql(dialect="postgres")
        target_sql = target.sql(dialect="postgres")

        deleted_columns = []
        deleted_column_keys = set()
        deleted_identifier = re.compile(
            r"\bDELETED\s*\.\s*(?:\[([^\]]+)\]|\"([^\"]+)\"|([A-Za-z_][\w$]*))",
            re.IGNORECASE,
        )
        for source_expression in expressions:
            for part_index, part in enumerate(
                re.split(r"('(?:''|[^'])*')", str(source_expression))
            ):
                if part_index % 2:
                    continue
                for match in deleted_identifier.finditer(part):
                    column = next(group for group in match.groups() if group is not None)
                    if column.casefold() not in deleted_column_keys:
                        deleted_column_keys.add(column.casefold())
                        deleted_columns.append(column)

        # PostgreSQL allows UPDATE ... RETURNING to reference FROM relations.
        # Prefer a joined CTE that already contains the old values (for example,
        # EligibleEmployees.Salary) so common OUTPUT INTO cases need no row IDs.
        old_source_alias = None
        old_source_cte = None
        with_clause = update.args.get("with_")
        from_clause = update.args.get("from_")
        if deleted_columns and with_clause is not None and from_clause is not None:
            cte_columns = {}
            for cte in with_clause.expressions:
                cte_query = cte.this
                if isinstance(cte_query, exp.Subquery):
                    cte_query = cte_query.this
                if isinstance(cte_query, exp.Select):
                    cte_columns[cte.alias_or_name.casefold()] = {
                        item.alias_or_name.casefold()
                        for item in cte_query.expressions
                        if item.alias_or_name
                    }
            for relation in from_clause.find_all(exp.Table):
                relation_name = relation.name.casefold()
                available = cte_columns.get(relation_name, set())
                if all(column.casefold() in available for column in deleted_columns):
                    old_source_cte = next(
                        (
                            cte for cte in with_clause.expressions
                            if cte.alias_or_name.casefold() == relation_name
                        ),
                        None,
                    )
                    if old_source_cte is not None:
                        # Keep the pre-update values as a stable snapshot for
                        # the UPDATE's RETURNING expressions.
                        old_source_cte.set("materialized", True)
                    old_source_alias = (
                        relation.args.get("alias").this.sql(dialect="postgres")
                        if relation.args.get("alias") is not None
                        else relation.this.sql(dialect="postgres")
                    )
                    break

        native_old_new = (
            old_source_alias is None
            and self._target_postgres_major_version() >= 18
        )
        old_cte = None
        old_values_alias = self._unique_internal_name(
            "old_values" if native_old_new else "old_row", used_names_sql
        )
        used_names_sql += " " + old_values_alias
        new_values_alias = None
        if native_old_new:
            new_values_alias = self._unique_internal_name("new_values", used_names_sql)
            used_names_sql += " " + new_values_alias
        old_col_aliases: dict[str, str] = {}
        if old_source_alias is None and not native_old_new:
            old_cte_name = self._unique_internal_name(
                f"{readable_target}_old_rows", used_names_sql
            )
            used_names_sql += " " + old_cte_name
            old_tableoid_name = self._unique_internal_name("old_tableoid", used_names_sql)
            used_names_sql += " " + old_tableoid_name
            old_ctid_name = self._unique_internal_name("old_ctid", used_names_sql)
            used_names_sql += " " + old_ctid_name
            old_projection = [
                f"{target_alias_sql}.tableoid AS {old_tableoid_name}",
                f"{target_alias_sql}.ctid AS {old_ctid_name}",
            ]
            for column in deleted_columns:
                safe_col = self._unique_internal_name(
                    f"old_{re.sub(r'[^A-Za-z0-9_]', '_', column).lower()}",
                    used_names_sql,
                )
                used_names_sql += " " + safe_col
                old_col_aliases[column.casefold()] = safe_col
                old_projection.append(
                    f"{target_alias_sql}.{self._identifier_path(column)} AS {safe_col}"
                )
            old_cte = (
                f"{old_cte_name} AS MATERIALIZED (\n"
                f"SELECT {', '.join(old_projection)} FROM {target_sql}\n)"
            )
            old_table = exp.Table(
                this=exp.Identifier(this=old_cte_name),
                alias=exp.TableAlias(this=exp.Identifier(this=old_values_alias)),
            )
            if from_clause is None:
                update.set("from_", exp.From(this=old_table))
            elif from_clause.this is None:
                from_clause.set("this", old_table)
            else:
                from_clause.this.append("joins", exp.Join(this=old_table, kind="CROSS"))
            row_identity = exp.And(
                this=exp.EQ(
                    this=exp.Column(this=exp.Identifier(this="ctid"), table=target_alias.copy()),
                    expression=exp.Column(this=exp.Identifier(this=old_ctid_name), table=exp.Identifier(this=old_values_alias)),
                ),
                expression=exp.EQ(
                    this=exp.Column(this=exp.Identifier(this="tableoid"), table=target_alias.copy()),
                    expression=exp.Column(this=exp.Identifier(this=old_tableoid_name), table=exp.Identifier(this=old_values_alias)),
                ),
            )
            where_clause = update.args.get("where")
            update.set("where", exp.Where(this=(
                row_identity if where_clause is None else exp.And(
                    this=exp.Paren(this=where_clause.this.copy()), expression=row_identity
                )
            )))

        returning_items = []
        for index, source_expression in enumerate(expressions, start=1):
            expression_parts = re.split(
                r"('(?:''|[^'])*')", str(source_expression).strip()
            )
            for part_index in range(0, len(expression_parts), 2):
                expression_parts[part_index] = re.sub(
                    r"\bINSERTED\s*\.\s*",
                    (new_values_alias or target_alias_sql) + ".",
                    expression_parts[part_index],
                    flags=re.IGNORECASE,
                )
                deleted_prefix = (
                    (old_values_alias if native_old_new else old_source_alias or old_values_alias)
                    + "."
                )
                if old_col_aliases:
                    expression_parts[part_index] = re.sub(
                        r"\bDELETED\s*\.\s*([A-Za-z_][\w$]*)",
                        lambda m: deleted_prefix
                        + old_col_aliases.get(m.group(1).casefold(), m.group(1)),
                        expression_parts[part_index],
                        flags=re.IGNORECASE,
                    )
                else:
                    expression_parts[part_index] = re.sub(
                        r"\bDELETED\s*\.\s*",
                        deleted_prefix,
                        expression_parts[part_index],
                        flags=re.IGNORECASE,
                    )
            expression_sql = "".join(expression_parts)
            returning_items.append(
                f"{self._translate_tsql_expression(expression_sql)} "
                f"AS {self._identifier_path(destination_columns[index - 1])}"
            )

        existing_with = update.args.get("with_")
        existing_ctes = []
        recursive = False
        if existing_with is not None:
            existing_ctes = [
                item.sql(dialect="postgres")
                for item in existing_with.expressions
            ]
            recursive = bool(existing_with.args.get("recursive"))
            update.set("with_", None)

        update_sql = update.sql(dialect="postgres").rstrip().rstrip(";")
        returning_prefix = (
            f"\nRETURNING WITH (OLD AS {old_values_alias}, "
            f"NEW AS {new_values_alias}) "
            if native_old_new
            else "\nRETURNING "
        )
        update_sql += returning_prefix + ", ".join(returning_items)
        updated_cte = f"{updated_cte_name} AS (\n{update_sql}\n)"
        ctes = [*existing_ctes, *([old_cte] if old_cte else []), updated_cte]
        recursive_sql = " RECURSIVE" if recursive else ""

        target_table = self._target_variable(target_key)
        destination_sql = "(" + ", ".join(
            self._identifier_path(column) for column in destination_columns
        ) + ")"
        selected_columns = ", ".join(
            f"{updated_cte_name}.{self._identifier_path(column)}"
            for column in destination_columns
        )
        insert_sql = (
            f"INSERT INTO {self._quote(target_table)} {destination_sql}\n"
            f"SELECT {selected_columns}\n"
            f"FROM {updated_cte_name}"
        )
        return (
            f"WITH{recursive_sql} " + ",\n".join(ctes) + "\n"
            + insert_sql
        )

    def _render_delete_from_ir(self, attrs: dict) -> str:
        sql = f"DELETE FROM {self._render_table(attrs.get('table'))}"
        if attrs.get("where"):
            sql += f" WHERE {self._fragment(str(attrs['where']))}"
        return sql

    def _render_insert_from_ir(self, attrs: dict) -> str:
        table = self._render_table(attrs.get("table"))
        columns = attrs.get("columns")
        source_query = attrs.get("source_query")
        values = attrs.get("values_or_query")
        if not values:
            raise PostgreSQLGenerationError("INSERT IR is missing values or a query.")
        columns_sql = self._render_insert_columns(str(columns)) if columns else ""
        insert_prefix = (
            f"INSERT INTO {table}"
            f"{(' ' + columns_sql) if columns_sql else ''} "
        )
        if isinstance(source_query, Statement):
            query_attrs = source_query.attributes
            source_sql = source_query.original_sql or ""
            if (
                query_attrs.get("has_cte")
                or query_attrs.get("top_percent")
                or query_attrs.get("top_with_ties")
                or re.search(
                    r"\b(OPTION|UNION|EXCEPT|INTERSECT|APPLY|PIVOT|UNPIVOT)\b",
                    source_sql,
                    re.IGNORECASE,
                )
            ):
                raise PostgreSQLGenerationError(
                    "INSERT source SELECT contains features outside the structured IR renderer."
                )
            query_sql = (
                self._render_json_path_select(source_query)
                if query_attrs.get("json_output")
                else self._render_select_from_ir(
                    source_query,
                    None,
                    translate_tsql_expressions=True,
                )
            )
            return insert_prefix + query_sql
        if re.search(r"\bNEXT\s+VALUE\s+FOR\b", str(values), re.IGNORECASE):
            raise PostgreSQLGenerationError(
                "Could not safely translate SQL Server NEXT VALUE FOR expression in INSERT."
            )
        return (
            insert_prefix + self._fragment(str(values))
        )

    def _build_row_loop_insert_sql(self, attrs: dict, row_variable: str, context_label: str) -> str:
        """Build an INSERT ... VALUES (row.col, ...) statement for row-loop cursor/EXECUTE fetches."""
        table = self._render_table(attrs.get("table"))
        columns_raw = attrs.get("columns")
        if not columns_raw:
            raise PostgreSQLGenerationError(
                f"{context_label} requires an explicit target column list."
            )
        columns = [
            item.strip().strip("[]\"`")
            for item in split_sql_commas(str(columns_raw).strip().strip("()"))
            if item.strip()
        ]
        if not columns:
            raise PostgreSQLGenerationError("INSERT ... EXEC target column list is empty.")
        row_values = ", ".join(
            f"{self._quote(row_variable)}.{self._identifier_path(column)}"
            for column in columns
        )
        sql = f"INSERT INTO {table} {self._render_insert_columns(str(columns_raw))} VALUES ({row_values})"
        insert_clause = attrs.get("insert_clause")
        if insert_clause:
            sql = self._inject_insert_clause(sql, str(insert_clause))
        return sql

    def _render_insert_exec_call(self, attrs: dict, pad: str) -> list[str]:
        """Render INSERT INTO tbl (...) EXEC proc using DB-configured CALL + refcursor loop."""
        insert_exec_rule = self._syntax_metadata.get("INSERT EXEC", {})
        if not isinstance(insert_exec_rule, dict) or not insert_exec_rule.get("auto_convert"):
            raise PostgreSQLGenerationError(
                "INSERT ... EXEC requires an enabled database mapping rule for INSERT EXEC."
            )
        opts = insert_exec_rule.get("handler_options", {})
        if not isinstance(opts, dict):
            opts = {}
        cursor_var = self._quote(self._exec_cursor_name)
        row_var = self._exec_row_name
        cursor_param = str(opts.get("cursor_parameter_name") or "p_migration_result_2").strip()
        fetch_direction = str(opts.get("fetch_direction") or "NEXT").strip().upper()
        call_sql = self._render_structured_call(
            attrs["exec_call"],
            extra_cursor_arg=cursor_var,
            extra_cursor_param=cursor_param,
        )
        insert_sql = self._build_row_loop_insert_sql(
            attrs, row_var, "INSERT ... EXEC"
        )
        return [
            pad + f"{call_sql};",
            pad + "LOOP",
            pad + "    " + f"FETCH {fetch_direction} FROM {cursor_var} INTO {self._quote(row_var)};",
            pad + "    " + "EXIT WHEN NOT FOUND;",
            *self._format_sql_statement(insert_sql, pad + "    "),
            pad + "END LOOP;",
            pad + f"CLOSE {cursor_var};",
            pad + f"{cursor_var} := NULL;",
        ]

    def _render_insert_exec_sp_executesql(self, attrs: dict, pad: str) -> list[str]:
        """Render parameterized INSERT ... EXEC sp_executesql using a record loop."""
        call = attrs["dynamic_sql_exec"]
        arguments = call.get("arguments", [])
        if not isinstance(arguments, list) or len(arguments) < 2:
            raise PostgreSQLGenerationError(
                "INSERT ... EXEC sp_executesql requires a SQL variable and parameter declaration."
            )
        query_value = str(arguments[0].get("value", "")).strip()
        query_match = re.fullmatch(r"@?([A-Za-z_][\w$]*)", query_value)
        if not query_match:
            raise PostgreSQLGenerationError(
                "INSERT ... EXEC sp_executesql requires its query text to be a variable."
            )
        query_variable = self._target_variable(query_match.group(1))
        parameter_names = parse_sp_executesql_parameter_names(
            str(arguments[1].get("value", ""))
        )
        named_values = {
            str(item.get("name", "")).casefold(): str(item.get("value", ""))
            for item in arguments[2:]
            if item.get("name")
        }
        if len(named_values) != len(parameter_names):
            raise PostgreSQLGenerationError(
                "Every sp_executesql parameter declared in the SQL string must have a supplied value."
            )
        using = [
            self._fragment(named_values[name.casefold()])
            for name in parameter_names
        ]
        insert_sql = self._build_row_loop_insert_sql(
            attrs, self._dynamic_sql_row_name, "INSERT ... EXEC sp_executesql"
        )
        execute = f"EXECUTE {query_variable}"
        if using:
            execute += " USING " + ", ".join(using)
        return [
            pad + f"FOR {self._quote(self._dynamic_sql_row_name)} IN {execute} LOOP",
            *self._format_sql_statement(insert_sql, pad + "    "),
            pad + "END LOOP;",
        ]

    def _dynamic_sql_execution(self, attrs: dict):
        """Resolve sp_executesql input/output bindings without hardcoded names."""
        call = attrs.get("call")
        if not isinstance(call, dict):
            return None
        if str(call.get("procedure", "")).split(".")[-1].strip("[]").casefold() != "sp_executesql":
            return None
        arguments = call.get("arguments", [])
        if not isinstance(arguments, list) or not arguments:
            raise PostgreSQLGenerationError(
                "sp_executesql requires a query variable."
            )
        query_match = re.fullmatch(
            r"@?([A-Za-z_][\w$]*)", str(arguments[0].get("value", "")).strip()
        )
        if not query_match:
            raise PostgreSQLGenerationError(
                "sp_executesql query text must be stored in a declared variable."
            )
        query_variable = self._target_variable(query_match.group(1))
        # SQL Server permits EXEC sp_executesql @stmt with no parameter
        # declaration. Treat that form as a zero-parameter dynamic statement.
        parameters = (
            parse_sp_executesql_parameters(str(arguments[1].get("value", "")))
            if len(arguments) >= 2 and not arguments[1].get("name")
            else []
        )
        named = {
            str(item.get("name", "")).casefold(): item
            for item in arguments[2:]
            if item.get("name")
        }
        positional = [item for item in arguments[2:] if not item.get("name")]
        positional_index = 0
        input_values = []
        output_values = []
        for parameter in parameters:
            name = str(parameter["name"])
            binding = named.get(name.casefold())
            if binding is None and positional_index < len(positional):
                binding = positional[positional_index]
                positional_index += 1
            if binding is None:
                raise PostgreSQLGenerationError(
                    f"No value was supplied for sp_executesql parameter @{name}."
                )
            value = str(binding.get("value", "")).strip()
            if parameter.get("output"):
                if not binding.get("is_output"):
                    raise PostgreSQLGenerationError(
                        f"sp_executesql parameter @{name} is declared OUTPUT but its argument is not marked OUTPUT."
                    )
                variable_match = re.fullmatch(r"@?([A-Za-z_][\w$]*)", value)
                if not variable_match:
                    raise PostgreSQLGenerationError(
                        f"sp_executesql OUTPUT argument @{name} must be a variable."
                    )
                output_values.append(self._target_variable(variable_match.group(1)))
            else:
                input_values.append(self._fragment(value))
        context = attrs.get("dynamic_sql_context", {})
        translated = bool(
            isinstance(context, dict)
            and (
                context.get("query_translated")
                or (
                    isinstance(context.get("translated_query"), str)
                    and context["translated_query"].strip()
                )
            )
        )
        return query_variable, input_values, output_values, translated

    @staticmethod
    def _walk_statements(statements):
        for statement in statements:
            yield statement
            yield from PostgreSQLGenerator._walk_statements(statement.body)
            yield from PostgreSQLGenerator._walk_statements(statement.else_body)
            catch_body = statement.attributes.get("catch_body", [])
            if isinstance(catch_body, list):
                yield from PostgreSQLGenerator._walk_statements(catch_body)

    def _append_identity_returning(self, sql: str, attrs: dict) -> str:
        captures = attrs.get("identity_returning", [])
        if not captures:
            return sql
        if re.search(r"\bRETURNING\b", sql, re.IGNORECASE):
            raise PostgreSQLGenerationError(
                "Cannot attach SCOPE_IDENTITY mapping because the INSERT already "
                "has a RETURNING clause."
            )
        columns = []
        variables = []
        for capture in captures:
            if not isinstance(capture, dict):
                raise PostgreSQLGenerationError(
                    "Malformed database mapping for SCOPE_IDENTITY capture."
                )
            columns.append(self._identifier_path(str(capture.get("column") or "")))
            variables.append(self._quote(str(capture.get("variable") or "")))
        return (
            sql.rstrip().rstrip(";")
            + "\nRETURNING "
            + ", ".join(columns)
            + " INTO "
            + ", ".join(variables)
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
        known_dynamic_results = self._known_dynamic_query_results(node.body)
        non_wrapper_statements = (
            statement
            for statement in self._walk_statements(node.body)
            if not (
                statement.statement_type == StatementKind.EXCEPTION
                and statement.attributes.get("handler_type") == "TX_SUBTRANSACTION"
            )
        )
        for index, statement in enumerate(non_wrapper_statements, start=1):
            dynamic_context = statement.attributes.get("dynamic_sql_context")
            dynamic_query_returns_rows = self._dynamic_query_returns_rows(
                dynamic_context
            )
            dynamic_variable = statement.attributes.get("dynamic_sql_variable")
            if dynamic_query_returns_rows is None and isinstance(dynamic_variable, str):
                try:
                    target_variable = self._target_variable(dynamic_variable)
                except PostgreSQLGenerationError:
                    target_variable = dynamic_variable
                dynamic_query_returns_rows = known_dynamic_results.get(
                    target_variable.casefold()
                )
                if dynamic_query_returns_rows is not None:
                    dynamic_context = dict(dynamic_context or {})
                    dynamic_context["query_returns_rows"] = dynamic_query_returns_rows
                    statement.attributes["dynamic_sql_context"] = dynamic_context
            if statement_produces_result_cursor(statement, dynamic_query_returns_rows):
                name = f"p_migration_result_{index}"
                while name.lower() in used:
                    name += "_"
                used.add(name.lower())
                result.append(name)
        return result

    def _known_dynamic_query_results(
        self, statements: list[Statement]
    ) -> dict[str, bool]:
        """Infer result shape from literal SQL assigned to dynamic query variables."""
        assignment_pattern = re.compile(
            r"(?is)^\s*(?P<variable>[A-Za-z_][\w$]*)\s*:=\s*"
            r"'(?P<query>(?:''|[^'])*)'\s*;?\s*$"
        )
        candidates: dict[str, set[bool]] = {}
        for statement in self._walk_statements(statements):
            if statement.statement_type != StatementKind.ASSIGNMENT:
                continue
            assignment = statement.metadata.get("postgres_sql")
            if not isinstance(assignment, str):
                continue
            match = assignment_pattern.fullmatch(assignment)
            if not match:
                continue
            query = match.group("query").replace("''", "'")
            result_shape = self._dynamic_query_returns_rows(
                {"translated_query": query}
            )
            if result_shape is not None:
                candidates.setdefault(match.group("variable").casefold(), set()).add(
                    result_shape
                )
        return {
            variable: next(iter(shapes))
            for variable, shapes in candidates.items()
            if len(shapes) == 1
        }

    def _allocate_scalar_results(self, node: Procedure) -> list[tuple[str, str]]:
        used = {parameter.name.lower() for parameter in node.parameters}
        used.update(
            item.name.lower()
            for item in node.declarations
            if hasattr(item, "name") and item.name
        )
        result = []
        non_wrapper_statements = (
            statement
            for statement in self._walk_statements(node.body)
            if not (
                statement.statement_type == StatementKind.EXCEPTION
                and statement.attributes.get("handler_type") == "TX_SUBTRANSACTION"
            )
        )
        for index, statement in enumerate(non_wrapper_statements, start=1):
            if (
                statement.statement_type != StatementKind.SELECT
                or (statement.intent or statement.attributes.get("intent"))
                != SelectIntent.SCALAR_RESULT.value
            ):
                continue
            columns = statement.attributes.get("columns", [])
            alias = columns[0].get("alias") if len(columns) == 1 else None
            suffix = re.sub(r"[^A-Za-z0-9_$]", "_", str(alias or f"result_{index}"))
            name = f"p_{suffix.lower()}"
            while name.lower() in used:
                name += "_"
            used.add(name.lower())
            data_type = (
                self._scalar_result_data_type(columns[0], statement)
                if len(columns) == 1
                else "text"
            )
            result.append((name, data_type))
        return result

    def _scalar_result_data_type(self, column: dict, statement=None) -> str:
        """Use an explicit scalar CAST type for its generated output parameter."""
        source_expression = (
            column.get("source_text") if column.get("kind") == "EXPRESSION" else None
        )
        # Prefer the original SQL retained on the statement. Expression
        # conversion may already have replaced a typed binary CAST with a
        # generic decode() call, which no longer carries the declared type.
        original_sql_candidates = [getattr(statement, "original_sql", None)]
        if statement is not None:
            original_sql_candidates.extend(
                statement.attributes.get(key)
                for key in ("source_sql", "source_query", "query")
            )
        for original_sql in original_sql_candidates:
            if not isinstance(original_sql, str) or not original_sql.strip():
                continue
            cast_match = re.search(
                r"(?is)\bCAST\s*\(.*?\s+AS\s+([A-Za-z_][\w ]*(?:\([^)]*\))?)\s*\)",
                original_sql,
            )
            if cast_match:
                mapped_type, found = self._datatype_converter.convert_with_status(
                    cast_match.group(1).strip()
                )
                if found:
                    return mapped_type
            try:
                source_query = sqlglot.parse_one(original_sql, read="tsql")
                if isinstance(source_query, exp.Select):
                    alias = str(column.get("alias") or "").casefold()
                    projection = next(
                        (
                            item for item in source_query.expressions
                            if (item.alias_or_name or "").casefold() == alias
                        ),
                        source_query.expressions[0]
                        if len(source_query.expressions) == 1
                        else None,
                    )
                    if isinstance(projection, exp.Alias):
                        projection = projection.this
                    if projection is not None:
                        source_expression = projection.sql(dialect="tsql")
                        break
            except sqlglot.errors.ParseError:
                continue
        if not isinstance(source_expression, str) or not source_expression.strip():
            return "text"
        # Prefer the source expression's explicit CAST type and resolve it via
        # the configured MSSQL-to-PostgreSQL datatype mappings. This also covers
        # expressions whose translation becomes a generic function (such as
        # rowversion casts rendered through decode).
        try:
            source_parsed = sqlglot.parse_one(source_expression, read="tsql")
        except sqlglot.errors.ParseError:
            source_parsed = None
        source_cast = (
            source_parsed
            if isinstance(source_parsed, exp.Cast)
            else source_parsed.find(exp.Cast) if source_parsed is not None else None
        )
        if source_cast is not None and source_cast.args.get("to") is not None:
            source_type = source_cast.args["to"].sql(dialect="tsql")
            mapped_type, found = self._datatype_converter.convert_with_status(source_type)
            if found:
                return mapped_type
        translated = self._translate_tsql_expression(source_expression)
        try:
            parsed = sqlglot.parse_one(translated, read="postgres")
        except sqlglot.errors.ParseError:
            return "text"
        cast = parsed if isinstance(parsed, exp.Cast) else parsed.find(exp.Cast)
        if cast is None or cast.args.get("to") is None:
            return "text"
        data_type = cast.args["to"].sql(dialect="postgres")
        # The expression has already gone through database-backed type mapping;
        # use the resulting PostgreSQL declaration as the OUT parameter type.
        return data_type or "text"

    def _walk_statements(self, statements):
        for statement in statements:
            yield statement
            yield from self._walk_statements(statement.body)
            yield from self._walk_statements(statement.else_body)
            yield from self._walk_statements(statement.attributes.get("catch_body", []))

    def _render_column(
        self,
        column,
        *,
        translate_tsql: bool = False,
        openjson_references: dict[tuple[str, str], str] | None = None,
    ) -> str:
        rendered = self._render_column_expression(
            column,
            translate_tsql=translate_tsql,
            openjson_references=openjson_references,
        )
        if column.get("kind") == "VARIABLE_ASSIGNMENT":
            return rendered
        if column.get("alias"):
            rendered += " AS " + self._quote(column["alias"])
        return rendered

    def _render_column_expression(
        self,
        column,
        *,
        translate_tsql: bool = False,
        openjson_references: dict[tuple[str, str], str] | None = None,
    ) -> str:
        kind = column.get("kind")
        if kind == "COLUMN":
            name = str(column.get("name", ""))
            table = str(column.get("table") or "")
            exact_name = (openjson_references or {}).get(
                (table.casefold(), name.casefold())
            )
            rendered = exact_name or self._identifier_path(name)
            if table:
                rendered = self._identifier_path(table) + "." + rendered
        elif kind == "EXPRESSION":
            source = str(column.get("source_text", ""))
            if not translate_tsql:
                return self._fragment(source)
            rendered = self._translate_tsql_expression(source)
        elif kind == "VARIABLE_ASSIGNMENT":
            return self._fragment(str(column.get("expression") or ""))
        elif kind == "STAR":
            return "*"
        else:
            raise PostgreSQLGenerationError(f"Unsupported SELECT column node: {kind!r}.")
        return rendered

    def _translate_tsql_expression(self, source: str) -> str:
        """Translate one T-SQL expression using the loaded database mappings."""
        try:
            translated = transpile_tsql_statement_to_postgres(
                f"SELECT {source}",
                "select",
                variable_names=self._variable_names,
                function_mappings=self._function_mappings,
                variable_types=self._variable_types,
                function_handlers=self._function_handlers,
                datatype_mappings=self._datatype_converter.mappings,
                function_handler_options=self._function_handler_options,
                sequence_value_config=get_sequence_value_config(self._source_mappings),
            )
        except SQLFragmentTranslationError as exc:
            raise PostgreSQLGenerationError(
                f"Could not translate T-SQL expression {source!r}: {exc}"
            ) from exc

        match = re.fullmatch(
            r"\s*SELECT\s+(.+?)\s*;?\s*",
            translated,
            re.IGNORECASE | re.DOTALL,
        )
        if match is None:
            raise PostgreSQLGenerationError(
                f"Could not extract the translated expression from {translated!r}."
            )
        return match.group(1).strip()

    def _render_table(self, table) -> str:
        if isinstance(table, dict):
            if table.get("kind") == "OPENJSON":
                return self._openjson_renderer.render_table(table)
            if table.get("kind") == "TABLE":
                name = self._qualified_name(table.get("schema"), table.get("name", ""))
                as_of = table.get("system_time_as_of")
                if as_of is not None:
                    alias = table.get("alias") or table.get("name", "")
                    if not alias:
                        raise PostgreSQLGenerationError(
                            "FOR SYSTEM_TIME AS OF requires a table name for its generated alias."
                        )
                    rendered_alias = self._quote(str(alias))
                    period_predicate, comment = self._render_system_time_filter(
                        table, rendered_alias
                    )
                    options = self._system_time_mapping_options()
                    return options["table_template"].format(
                        table=name,
                        alias=rendered_alias,
                        predicate=period_predicate,
                        comment=comment,
                    )
                if table.get("alias"):
                    name += " AS " + self._quote(table["alias"])
                return name
            if table.get("kind") == "RAW":
                return self._fragment(str(table.get("source_sql", "")))
        if isinstance(table, str):
            return self._identifier_path(table)
        raise PostgreSQLGenerationError("Table reference is missing or malformed in IR.")

    def _system_time_mapping_options(self) -> dict:
        mapping = self._syntax_metadata.get("SYSTEM_TIME", {})
        options = mapping.get("handler_options", {})
        required_options = {
            "period_start_column",
            "period_end_column",
            "predicate_template",
            "table_template",
            "comment_template",
        }
        missing_options = sorted(
            key for key in required_options if not options.get(key)
        )
        if missing_options:
            raise PostgreSQLGenerationError(
                "SYSTEM_TIME database mapping is missing handler options: "
                + ", ".join(missing_options)
            )
        return options

    def _render_system_time_filter(self, table: dict, alias: str) -> tuple[str, str]:
        options = self._system_time_mapping_options()
        timestamp = self._fragment(str(table["system_time_as_of"]))
        start_column = self._quote(str(options["period_start_column"]))
        end_column = self._quote(str(options["period_end_column"]))
        predicate = options["predicate_template"].format(
            alias=alias,
            start_column=start_column,
            end_column=end_column,
            timestamp=timestamp,
        )
        comment = options["comment_template"].format(
            start_column=start_column,
            end_column=end_column,
        )
        return predicate, comment

    def _render_insert_columns(self, columns: str) -> str:
        values = columns.strip()
        if values.startswith("(") and values.endswith(")"):
            values = values[1:-1].strip()
        names = [item.strip() for item in values.split(",") if item.strip()]
        if not names:
            raise PostgreSQLGenerationError("INSERT column list is empty.")
        return "(" + ", ".join(self._identifier_path(name) for name in names) + ")"

    def _render_structured_call(
        self,
        call: dict,
        *,
        extra_cursor_arg: str | None = None,
        extra_cursor_param: str | None = None,
    ) -> str:
        procedure = call.get("procedure")
        arguments = call.get("arguments", [])
        if not isinstance(procedure, str) or not procedure.strip():
            raise PostgreSQLGenerationError("EXEC call IR has no procedure name.")
        if not isinstance(arguments, list):
            raise PostgreSQLGenerationError("EXEC call IR arguments must be a list.")

        rendered_arguments = []
        named_argument_seen = False
        for argument in arguments:
            if not isinstance(argument, dict):
                raise PostgreSQLGenerationError("EXEC call argument IR is malformed.")
            value = argument.get("value")
            if not isinstance(value, str) or not value.strip():
                raise PostgreSQLGenerationError("EXEC call argument has no value.")
            if argument.get("is_output") and not re.fullmatch(
                r"\s*@?[A-Za-z_][\w$]*\s*", value
            ):
                raise PostgreSQLGenerationError(
                    "SQL Server OUTPUT arguments must be variables to translate to PostgreSQL CALL."
                )

            rendered_value = self._fragment(value)
            name = argument.get("name")
            if name:
                named_argument_seen = True
                clean_name = str(name).strip().lstrip("@").lower()
                if not clean_name.startswith("p_"):
                    clean_name = f"p_{clean_name}"
                rendered_arguments.append(
                    f"{self._quote(clean_name)} => {rendered_value}"
                )
            else:
                if named_argument_seen:
                    raise PostgreSQLGenerationError(
                        "A positional EXEC argument cannot follow a named argument "
                        "in PostgreSQL CALL."
                    )
                rendered_arguments.append(rendered_value)

        if extra_cursor_arg:
            if named_argument_seen:
                cursor_param = (extra_cursor_param or "p_migration_result_2").strip()
                rendered_arguments.append(
                    f"{self._quote(cursor_param)} => {extra_cursor_arg}"
                )
            else:
                rendered_arguments.append(extra_cursor_arg)

        return (
            f"CALL {self._identifier_path(procedure)}"
            f"({', '.join(rendered_arguments)})"
        )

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
                value = re.sub(r"\s+(?:OUTPUT|OUT)\s*$", "", value, flags=re.IGNORECASE)
                args.append(self._fragment(value))
        return f"CALL {procedure}({', '.join(args)})"

    def _render_transaction_lines(
        self,
        source_sql: str,
        indent: int,
        *,
        inside_exception_block: bool = False,
        in_subtransaction: bool = False,
        transaction_action: str | None = None,
        depth_tracker: dict[str, str] | None = None,
        savepoint_name: str | None = None,
        savepoint_sqlstate: str | None = None,
    ) -> list[str]:
        pad = "    " * indent
        tracker = depth_tracker if isinstance(depth_tracker, dict) else None
        if transaction_action == "dynamic_commit":
            if inside_exception_block or in_subtransaction:
                raise PostgreSQLGenerationError(
                    "COMMIT is invalid inside a PL/pgSQL EXCEPTION subtransaction."
                )
            if tracker and tracker.get("decrement_sql") and tracker.get("variable"):
                return [
                    f"{pad}{tracker['decrement_sql']};",
                    f"{pad}IF {tracker['variable']} = 0 THEN",
                    f"{pad}    COMMIT;",
                    f"{pad}END IF;",
                ]
            return [f"{pad}COMMIT;"]

        rendered = self._render_transaction(
            source_sql,
            inside_exception_block,
            in_subtransaction=in_subtransaction,
            transaction_action=transaction_action,
            savepoint_name=savepoint_name,
            savepoint_sqlstate=savepoint_sqlstate,
        )
        lines = [pad + rendered + (";" if not rendered.startswith("--") else "")]
        if not tracker:
            return lines

        if transaction_action in {"comment_begin", "comment_nested_begin"}:
            if tracker.get("increment_sql"):
                lines.append(f"{pad}{tracker['increment_sql']};")
        elif transaction_action in {
            "omit_nested_commit",
            "omit_caller_owned_commit",
            "defer_subtx_commit",
            "commit",
        }:
            if tracker.get("decrement_sql"):
                lines.insert(0, f"{pad}{tracker['decrement_sql']};")
        elif transaction_action in {
            "rollback",
            "raise_subtx_rollback",
            "omit_exception_rollback",
            "omit_with_propagation",
        }:
            if tracker.get("reset_sql"):
                lines.insert(0, f"{pad}{tracker['reset_sql']};")
        return lines

    def _render_transaction(
        self,
        source_sql: str,
        inside_exception_block: bool = False,
        in_subtransaction: bool = False,
        transaction_action: str | None = None,
        savepoint_name: str | None = None,
        savepoint_sqlstate: str | None = None,
    ) -> str:
        if transaction_action == "incompatible":
            raise PostgreSQLGenerationError(
                f"Transaction statement cannot be safely converted in this context: {source_sql}"
            )
        if transaction_action == "comment_begin":
            return "-- Transaction scope is controlled by the PostgreSQL CALL context"
        if transaction_action == "comment_nested_begin":
            return "-- Nested BEGIN TRANSACTION tracked in outer PostgreSQL transaction scope"
        if transaction_action == "omit_nested_commit":
            return "-- Nested COMMIT omitted; outer transaction controls PostgreSQL commit"
        if transaction_action == "begin_savepoint_subtx":
            label = f" {savepoint_name}" if savepoint_name else ""
            return f"-- Savepoint{label} mapped to enclosing PL/pgSQL subtransaction"
        if transaction_action == "omit_unused_savepoint":
            label = f" {savepoint_name}" if savepoint_name else ""
            return f"-- Savepoint{label} has no rollback target; omitted"
        if transaction_action == "raise_savepoint_rollback":
            return f"RAISE SQLSTATE '{savepoint_sqlstate or 'PS001'}'"
        if transaction_action == "omit_caller_owned_commit":
            return (
                "-- Internal COMMIT omitted because caller owns the transaction "
                "for open REF CURSOR results"
            )
        if transaction_action == "defer_subtx_commit":
            return (
                "-- COMMIT deferred out of PL/pgSQL EXCEPTION subtransaction; "
                "manage transaction completion at caller/CALL scope"
            )
        if transaction_action == "omit_exception_rollback":
            return (
                "-- ROLLBACK omitted inside a PostgreSQL exception block; "
                "subtransaction rolled back automatically"
            )
        if transaction_action == "omit_with_propagation":
            return (
                "-- ROLLBACK omitted; propagating exception aborts the caller transaction"
            )
        if transaction_action == "omit_unreachable_rollback":
            return (
                "-- Unreachable ROLLBACK omitted after preceding exception-raising statement in TRY"
            )
        if transaction_action == "raise_subtx_rollback":
            return "RAISE SQLSTATE 'PTX01'"
        if transaction_action == "commit":
            if inside_exception_block or in_subtransaction:
                raise PostgreSQLGenerationError(
                    "COMMIT is invalid inside a PL/pgSQL EXCEPTION subtransaction."
                )
            return "COMMIT"
        if transaction_action == "rollback":
            if inside_exception_block or in_subtransaction:
                raise PostgreSQLGenerationError(
                    "ROLLBACK is invalid inside a PL/pgSQL EXCEPTION subtransaction."
                )
            return "ROLLBACK"

        normalized = re.sub(r"\s+", " ", source_sql.strip().rstrip(";")).upper()
        match = re.fullmatch(
            r"(?:BEGIN|COMMIT|ROLLBACK)(?: TRAN(?:SACTION)?)?(?: (\w+))?", normalized
        )
        if not match:
            raise PostgreSQLGenerationError(f"Cannot translate transaction statement: {source_sql}")
        if match.group(1) and normalized.startswith("ROLLBACK"):
            raise PostgreSQLGenerationError(
                f"Savepoint rollback {source_sql!r} is not supported in PL/pgSQL; use BEGIN ... EXCEPTION subtransactions."
            )
        if normalized.startswith("BEGIN"):
            return "-- Transaction scope is controlled by the PostgreSQL CALL context"
        if inside_exception_block or in_subtransaction:
            operation = normalized.split(" ", 1)[0]
            if inside_exception_block:
                return (
                    f"-- {operation} omitted inside a PostgreSQL exception block; "
                    "manage transaction scope at CALL level"
                )
            if operation == "COMMIT":
                return (
                    "-- COMMIT omitted inside a PL/pgSQL EXCEPTION subtransaction"
                )
            raise PostgreSQLGenerationError(
                f"{operation} is invalid inside a PL/pgSQL TRY subtransaction block."
            )
        if normalized.startswith("COMMIT"):
            return "COMMIT"
        return "ROLLBACK"

    @staticmethod
    def _ensure_executable_body(lines: list[str], indent: int) -> list[str]:
        """Ensure PL/pgSQL blocks/branches have at least one executable statement."""
        pad = "    " * indent
        if not lines or all(line.lstrip().startswith("--") or not line.strip() for line in lines):
            return [*lines, f"{pad}NULL;"]
        return lines

    def _render_temp_object(self, source_sql: str) -> str:
        sql = self._fragment(source_sql)
        create_match = re.match(
            r"\s*CREATE\s+TABLE\s+(##|#)([A-Za-z_][\w$]*)",
            sql,
            re.IGNORECASE,
        )
        create_temp = re.match(r"\s*CREATE\s+TABLE\s+#", sql, re.IGNORECASE)
        drop_temp = re.match(r"\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#", sql, re.IGNORECASE)
        drop_match = re.match(
            r"\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(##|#)([A-Za-z_][\w$]*)",
            sql,
            re.IGNORECASE,
        )
        if drop_match:
            marker = drop_match.group(1)
            temp_rule = self._temp_table_rule(
                "##GLOBAL_TEMP" if marker == "##" else "#LOCAL_TEMP"
            )
            if (
                str(temp_rule.get("on_commit", "")).strip().upper() == "DROP"
                and not temp_rule.get("drop_before_create", False)
            ):
                # ON COMMIT DROP owns the lifetime of this temp table.
                return ""
        if drop_temp and self._has_opened_result_cursor:
            # The open refcursor may still be reading this relation after the
            # procedure returns. ON COMMIT DROP below performs the cleanup
            # after the caller fetches and closes the cursor.
            return ""
        if re.match(r"\s*DROP\s+TABLE\b", sql, re.IGNORECASE) and not drop_temp:
            # SQL Server's single-statement DROP TABLE form is also valid in
            # PostgreSQL. _fragment above still converts bracketed identifiers.
            return sql.rstrip().rstrip(";")
        drop_before_create_sql = ""
        if create_temp:
            if create_match is None:
                raise PostgreSQLGenerationError(
                    f"Cannot safely read SQL Server temp table name from: {source_sql}"
                )
            marker, name = create_match.groups()
            source_key = "##GLOBAL_TEMP" if marker == "##" else "#LOCAL_TEMP"
            rule = self._temp_table_rule(source_key)
            if rule.get("drop_before_create", False):
                drop_rule = self._temp_table_rule("TEMP TABLE DROP")
                drop_prefix = str(drop_rule.get("target", "")).strip()
                if not re.fullmatch(r"DROP\s+TABLE\s+IF\s+EXISTS", drop_prefix, re.IGNORECASE):
                    raise PostgreSQLGenerationError(
                        f"Invalid PostgreSQL temporary-table drop mapping: {drop_prefix!r}."
                    )
                drop_before_create_sql = f"{drop_prefix} pg_temp.{name};"
            create_prefix = self._temp_table_create_prefix(rule)
            sql = self._map_temp_table_types(sql)
            sql = re.sub(
                r"\bCREATE\s+TABLE\s+#{1,2}",
                create_prefix + " ",
                sql,
                count=1,
                flags=re.IGNORECASE,
            )
            commit_clause = self._temp_table_commit_clause(rule)
            if commit_clause and not re.search(r"\bON\s+COMMIT\b", sql, re.IGNORECASE):
                sql = sql.rstrip().rstrip(";") + commit_clause
        elif drop_temp:
            rule = self._temp_table_rule("TEMP TABLE DROP")
            drop_prefix = str(rule.get("target", "")).strip()
            if not re.fullmatch(r"DROP\s+TABLE\s+IF\s+EXISTS", drop_prefix, re.IGNORECASE):
                raise PostgreSQLGenerationError(
                    f"Invalid PostgreSQL temporary-table drop mapping: {drop_prefix!r}."
                )
            sql = re.sub(
                r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?#{1,2}",
                drop_prefix + " ",
                sql,
                count=1,
                flags=re.IGNORECASE,
            )
        if sql == source_sql:
            raise PostgreSQLGenerationError(f"Cannot translate temporary object statement: {source_sql}")
        sql = sql.rstrip(";")
        if create_match:
            message = self._temp_table_message(rule, name)
            prefix_parts = [part for part in (message, drop_before_create_sql, sql) if part]
            return "\n".join(prefix_parts)
        return sql

    def _has_catch_diagnostic_propagation(self, statements: list[Statement]) -> bool:
        for statement in self._walk_statements(statements):
            if statement.metadata.get("catch_diagnostic_selects"):
                return True
        return False

    @classmethod
    def _catch_body_has_folded_diagnostics(cls, statements: list[Statement]) -> bool:
        for item in statements:
            if item.metadata.get("catch_diagnostic_selects"):
                return True
            if item.statement_type == StatementKind.EXCEPTION and item.attributes.get("handler_type") == "TRY_CATCH":
                continue
            if item.body and cls._catch_body_has_folded_diagnostics(item.body):
                return True
            if item.else_body and cls._catch_body_has_folded_diagnostics(item.else_body):
                return True
        return False

    def _render_throw_with_diagnostics(
        self, statement: Statement, indent: int
    ) -> list[str]:
        pad = "    " * indent
        diag_selects = statement.metadata.get("catch_diagnostic_selects") or []
        format_parts = ["pg_sqlstate=%s", "pg_message_text=%s"]
        format_args = [
            self._quote(self._diag_sqlstate_var),
            f"COALESCE(NULLIF({self._quote(self._diag_message_var)}, ''), SQLERRM)",
        ]
        static_notes: list[str] = []
        col_idx = 0
        for sel in diag_selects:
            if not isinstance(sel, Statement):
                continue
            for col in sel.attributes.get("columns", []) or []:
                col_idx += 1
                if not isinstance(col, dict):
                    continue
                unsupported_tx = col.get("unsupported_tx_metadata")
                role = col.get("diag_role")
                if unsupported_tx == "XACT_STATE()":
                    static_notes.append("mssql_xact_state=UNSUPPORTED_IN_POSTGRESQL")
                    continue
                if unsupported_tx == "@@TRANCOUNT":
                    static_notes.append("mssql_trancount=UNSUPPORTED_IN_POSTGRESQL")
                    continue
                if role == "error_number":
                    static_notes.append(
                        "mssql_error_number=UNSUPPORTED_IN_POSTGRESQL (see pg_sqlstate)"
                    )
                    continue
                if role == "error_severity":
                    static_notes.append("mssql_error_severity=UNSUPPORTED_IN_POSTGRESQL")
                    continue
                if role == "error_state":
                    static_notes.append("mssql_error_state=UNSUPPORTED_IN_POSTGRESQL")
                    continue
                if role == "error_message":
                    continue
                if role == "error_line":
                    expr = self._render_column_expression(col, translate_tsql=True)
                    format_parts.append(
                        "pg_context_line=%s (PG_EXCEPTION_CONTEXT; differs from MSSQL ERROR_LINE)"
                    )
                    format_args.append(f"COALESCE(({expr})::text, 'UNKNOWN')")
                    continue
                alias = col.get("alias") or col.get("column") or f"col_{col_idx}"
                safe_label = str(alias).replace("'", "''").replace("%", "%%")
                expr = self._render_column_expression(col, translate_tsql=True)
                format_parts.append(f"{safe_label}=%s")
                format_args.append(f"COALESCE(({expr})::text, 'NULL')")
        format_parts.extend(static_notes)
        detail_sql = (
            "format('" + ", ".join(format_parts) + "', " + ", ".join(format_args) + ")"
        )
        base_sql = str(statement.metadata.get("postgres_sql") or "RAISE").strip().rstrip(";")
        errcode_expr = (
            f"COALESCE(NULLIF({self._quote(self._diag_sqlstate_var)}, ''), 'P0001')"
        )
        if base_sql.upper() == "RAISE":
            message_expr = (
                f"COALESCE(NULLIF({self._quote(self._diag_message_var)}, ''), SQLERRM)"
            )
            raise_sql = (
                "RAISE EXCEPTION USING\n"
                f"    ERRCODE = {errcode_expr},\n"
                f"    MESSAGE = {message_expr},\n"
                f"    DETAIL = {detail_sql}"
            )
        else:
            raise_sql = f"{base_sql}, DETAIL = {detail_sql}"
        comment = (
            "-- Diagnostic SELECT cannot return a REFCURSOR across an uncaught RAISE in PostgreSQL;\n"
            "-- propagating captured error metadata via exception DETAIL instead.\n"
        )
        return self._format_sql_statement(comment + raise_sql, pad)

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
        sql = strip_tsql_national_string_prefixes(sql)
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
        name = re.sub(r"^tempdb\s*\.\s*\.\s*##", "##", name.strip(), flags=re.IGNORECASE)
        parts = re.findall(r"\[([^\]]+)\]|([^\.\[\]]+)", name.strip())
        values = [(left or right).strip() for left, right in parts]
        values = [part.lstrip("#") if part.startswith("#") else part for part in values]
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
