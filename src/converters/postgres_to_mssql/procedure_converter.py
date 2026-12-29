"""Convert PostgreSQL procedure IR into MSSQL-target procedure IR."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields, is_dataclass
import re

from src.converters.postgres_to_mssql.datatype_converter import (
    PostgreSQLDataTypeConverter,
    is_postgres_array_type,
    normalize_postgres_type_name,
)
from src.converters.postgres_to_mssql.control_flow_converter import (
    PostgreSQLControlFlowConverter,
)
from src.converters.postgres_to_mssql.expression_converter import map_typed_default
from src.converters.postgres_to_mssql.sqlglot_transpiler import (
    extract_postgres_data_types,
)
from src.converters.postgres_to_mssql.statement_converter import (
    PostgreSQLStatementConverter,
    build_variable_name_map,
    build_variable_type_map,
    normalize_postgres_variable_name,
)
from src.database.metadata_reader import load_procedure_mappings
from src.ir.enums import StatementKind
from src.ir.procedure import (
    CursorDeclaration,
    Procedure,
    VariableDeclaration,
)
from src.ir.statements import Statement


class PostgreSQLProcedureConverter:
    """Map PostgreSQL common IR to MSSQL-target IR across all T-SQL scenarios.

    Database mappings are resolved in reverse direction; ``datatype_mappings``
    provides per-call overrides for context-specific type choices. AST handlers
    handle PostgreSQL-specific functions, operators, JSON, dynamic SQL, loops,
    and exception handling.
    """

    def __init__(self, datatype_mappings: dict[str, str] | None = None):
        self.datatype_mappings = {
            normalize_postgres_type_name(str(source)): str(target).strip()
            for source, target in (datatype_mappings or {}).items()
            if target is not None and str(target).strip()
        }

    def convert(
        self,
        node: Procedure,
        datatype_mappings: dict[str, str] | None = None,
    ) -> Procedure:
        """Return a copied procedure with MSSQL types, statements, and metadata."""
        if not isinstance(node, Procedure):
            raise TypeError("PostgreSQLProcedureConverter expects a Procedure IR node.")

        explicit_overrides = dict(self.datatype_mappings)
        if datatype_mappings:
            explicit_overrides.update({
                normalize_postgres_type_name(str(source)): str(target).strip()
                for source, target in datatype_mappings.items()
                if target is not None and str(target).strip()
            })

        converted = deepcopy(node)
        warnings: list[dict[str, str]] = []

        source_types = self._collect_source_types(converted)
        if PostgreSQLControlFlowConverter.contains_numeric_for(converted.body):
            source_types.add("INTEGER")
        control_flow_keys = PostgreSQLControlFlowConverter.mapping_lookup_keys(
            converted.body
        )
        diagnostics_keys = self._collect_diagnostics_items(converted.body)
        strict_into_keys = self._collect_strict_into_constructs(converted.body)
        procedure_body_sql = self._collect_procedure_sql(converted)
        source_functions = {
            item.get("name", "")
            for item in node.metadata.get("source_function_calls", [])
            if item.get("name")
        }
        # PostgreSQL regex operators are not ordinary function calls, but the
        # target regex implementation and its translation rules are seeded as
        # REGEXP_INSTR handler metadata. Load that capability when the source
        # procedure uses any of the four regex operators.
        if re.search(r"(?<!~)(?:!~\*?|~\*?)", procedure_body_sql):
            source_functions.add("REGEXP_INSTR")
        # DATE_PART's seeded handler options also configure SQLGlot's special
        # EXTRACT and INTERVAL AST rewrites. Load that rule even though EXTRACT
        # is not represented as an ordinary function call by SQLGlot.
        source_functions.add("DATE_PART")

        mapping_request = {
            "source_types": source_types,
            "syntax_constructs": (),
            "outputs": self._collect_output_constructs(converted.body),
            "functions": source_functions,
            "source_constructs": control_flow_keys | diagnostics_keys | strict_into_keys,
            "source_sql": procedure_body_sql,
            "direction": "reverse",
        }
        loaded_mappings = load_procedure_mappings(
            node.header.source_dialect or "postgres",
            node.header.target_dialect or "mssql",
            **mapping_request,
        )
        # Function handlers can declare which literal arguments contain type
        # names. Resolve those types from the same reverse DATA_TYPE mappings
        # before constructing the datatype converter used by the handlers.
        handler_argument_types = self._collect_handler_type_arguments(
            converted, loaded_mappings.function_handler_options
        )
        additional_types = handler_argument_types - source_types
        if additional_types:
            source_types.update(additional_types)
            mapping_request["source_types"] = source_types
            loaded_mappings = load_procedure_mappings(
                node.header.source_dialect or "postgres",
                node.header.target_dialect or "mssql",
                **mapping_request,
            )

        # Locale is runtime/migration context, not a format-string constant.
        # Callers may attach an explicit SQL Server culture and monetary
        # symbols to the procedure IR; pass that context to TO_CHAR handlers.
        numeric_format_context = node.metadata.get("numeric_format_context")
        if isinstance(numeric_format_context, dict):
            loaded_mappings.function_handler_options = deepcopy(
                loaded_mappings.function_handler_options
            )
            to_char_options = loaded_mappings.function_handler_options.setdefault(
                "TO_CHAR", {}
            )
            to_char_options["culture_context"] = deepcopy(numeric_format_context)

        # Build type mappings only from database reverse mappings and explicit overrides.
        type_mappings = {**loaded_mappings.data_types, **explicit_overrides}
        selected_ambiguities: dict[str, dict[str, object]] = {}
        for source, candidates in loaded_mappings.data_type_ambiguities.items():
            if source in explicit_overrides:
                selected_ambiguities[source] = {
                    "candidates": candidates,
                    "selected": explicit_overrides[source],
                    "selection": "explicit_override",
                }
            else:
                selected_ambiguities[source] = {
                    "candidates": candidates,
                    "selected": type_mappings.get(source),
                    "selection": "mapping_priority",
                }

        unresolved_ambiguities: dict[str, dict[str, list[str]]] = {}
        for category, mappings in loaded_mappings.mapping_ambiguities.items():
            kept = {}
            for source, candidates in mappings.items():
                if category == "DATA_TYPE":
                    if normalize_postgres_type_name(source) == normalize_postgres_type_name("refcursor"):
                        # Refcursor is replaced by a direct result set, so no
                        # MSSQL parameter type needs to be selected for it.
                        continue
                    if normalize_postgres_type_name(source) in explicit_overrides:
                        continue
                # Function/syntax/operator ambiguities in reverse DB lookup are handled
                # by dedicated PG->MSSQL AST handlers when available.
                if (
                    category in {"FUNCTION", "FUNCTION_REVERSE"}
                    and source.strip().upper().removesuffix("()")
                    in loaded_mappings.function_handlers
                ):
                    continue
                kept[source] = candidates
            if kept:
                unresolved_ambiguities[category] = kept

        for category, mappings in unresolved_ambiguities.items():
            for source, candidates in mappings.items():
                warnings.append(
                    self._warning(
                        "AMBIGUOUS_REVERSE_MAPPING",
                        f"No reverse mapping was selected for {category} construct {source!r}; "
                        f"equally ranked candidates are {candidates!r}.",
                        None,
                    )
                )

        # Only warn on handler_required functions that we do not handle natively in PG->MSSQL.
        for function_name in sorted(loaded_mappings.handler_required):
            clean_fn = function_name.strip().upper().removesuffix("()")
            if clean_fn in loaded_mappings.function_handlers:
                continue
            warnings.append(
                self._warning(
                    "POSTGRES_FUNCTION_MAPPING_REQUIRES_REVIEW",
                    f"PostgreSQL function {function_name!r} requires a specialized MSSQL mapping that is not available in this reverse path.",
                    None,
                )
            )

        datatype_converter = PostgreSQLDataTypeConverter(
            mappings=type_mappings,
            overrides=explicit_overrides,
        )
        integer_data_type = (
            datatype_converter.overrides.get("INTEGER")
            or datatype_converter.db_mappings.get("INTEGER")
        )
        variable_names = build_variable_name_map(
            converted.parameters, converted.declarations
        )
        variable_types = build_variable_type_map(
            converted.parameters, converted.declarations, datatype_converter
        )
        parameter_modes = {
            str(param.name).strip().strip('"').casefold(): str(param.mode).upper()
            for param in converted.parameters
            if getattr(param, "name", None)
        }
        function_mappings = loaded_mappings.function_mappings
        function_handlers = loaded_mappings.function_handlers
        operator_mappings = loaded_mappings.operator_mappings
        cursor_output_source = None
        cursor_output_type = None
        for source, rule in loaded_mappings.mapping_rules.get("DATA_TYPE", {}).items():
            metadata = rule.get("metadata", {}) if isinstance(rule, dict) else {}
            if isinstance(metadata, dict) and metadata.get("cursor_output") is True:
                cursor_output_source = normalize_postgres_type_name(str(source))
                cursor_output_type = rule.get("target")
                break
        # refcursor is a PostgreSQL result-set mechanism. It is not a SQL
        # Server parameter type because the corresponding SELECT is emitted
        # directly as a procedure result set.
        if cursor_output_source is None:
            cursor_output_source = normalize_postgres_type_name("refcursor")

        generated_declarations: list = []
        temp_table_names: set[str] = set()
        cursor_output_parameters: set[str] = set()
        statement_converter = PostgreSQLStatementConverter(
            datatype_converter=datatype_converter,
            variable_names=variable_names,
            variable_types=variable_types,
            parameter_modes=parameter_modes,
            function_mappings=function_mappings,
            function_handlers=function_handlers,
            function_handler_options=loaded_mappings.function_handler_options,
            time_zone_rules=loaded_mappings.mapping_rules.get("DATE_TIME", {}),
            output_mappings=loaded_mappings.outputs,
            operator_mappings=operator_mappings,
            temp_table_rules=loaded_mappings.temp_table_rules,
            warnings=warnings,
            generated_declarations=generated_declarations,
            temp_table_names=temp_table_names,
            control_flow_mappings=loaded_mappings.source_mappings,
            integer_data_type=integer_data_type,
            cursor_output_parameters=cursor_output_parameters,
        )

        # Convert parameters
        for parameter in converted.parameters:
            raw_parameter_type = normalize_postgres_type_name(parameter.data_type)
            is_cursor_output = (
                cursor_output_source is not None
                and raw_parameter_type == cursor_output_source
            )
            if is_cursor_output:
                parameter.metadata["cursor_output"] = True
                cursor_output_parameters.add(
                    str(parameter.name).strip().strip('"').casefold()
                )
            else:
                parameter.data_type = self._convert_data_type(
                    parameter.data_type,
                    datatype_converter,
                    warnings,
                    parameter.name,
                    parameter.location,
                )
            mode_upper = parameter.mode.upper()
            if mode_upper == "VARIADIC":
                warnings.append(
                    self._warning(
                        "VARIADIC_PARAMETER_UNSUPPORTED",
                        f"PostgreSQL variadic parameter {parameter.name!r} has no direct MSSQL procedure equivalent.",
                        parameter.location,
                    )
                )
            elif mode_upper not in {"IN", "OUT", "INOUT"}:
                warnings.append(
                    self._warning(
                        "PARAMETER_MODE_UNSUPPORTED",
                        f"MSSQL does not support parameter mode {parameter.mode!r} for {parameter.name!r}.",
                        parameter.location,
                    )
                )
            if parameter.default_value and not is_cursor_output:
                parameter.default_value = map_typed_default(
                    parameter.default_value,
                    parameter.data_type,
                    statement_converter.expression_converter,
                    loaded_mappings.typed_default_mappings,
                )

        # Convert declarations (variables & cursors)
        for declaration in converted.declarations:
            if isinstance(declaration, VariableDeclaration):
                if declaration.metadata.get("unsupported"):
                    warnings.append(
                        self._warning(
                            "POSTGRES_DECLARATION_UNSUPPORTED",
                            f"PostgreSQL declaration {declaration.name!r} could not be parsed safely.",
                            declaration.location,
                        )
                    )
                    continue
                declaration.data_type = self._convert_data_type(
                    declaration.data_type,
                    datatype_converter,
                    warnings,
                    declaration.name,
                    declaration.location,
                )
                if declaration.initial_value:
                    declaration.initial_value = map_typed_default(
                        declaration.initial_value,
                        declaration.data_type,
                        statement_converter.expression_converter,
                        loaded_mappings.typed_default_mappings,
                    )
            elif isinstance(declaration, CursorDeclaration) and declaration.query:
                translated_cursor_query = statement_converter._translate_sql(
                    declaration.query,
                    declaration.location,
                    feature="cursor query",
                )
                if translated_cursor_query is not None:
                    declaration.query = translated_cursor_query

        # Convert body statements (handles control flow, loops, exceptions, DML, dynamic SQL, temp tables, etc.)
        converted.body = statement_converter.convert_sequence(converted.body)
        converted.body.extend(statement_converter.build_temp_table_cleanup_statements())
        statement_converter.finalize_generated_declarations()
        if generated_declarations:
            converted.declarations.extend(generated_declarations)

        # Any exception handlers that were converted to TSQL_TRY_CATCH inside body no longer remain unhandled.
        if self._all_exception_blocks_converted(converted.body):
            converted.exception_handlers = []
        else:
            converted.exception_handlers = statement_converter.convert_sequence(
                converted.exception_handlers,
                inside_exception_handler=True,
            )

        # SQL fragments already reference the mapped T-SQL variable names.
        # Keep the IR declarations in sync so the generator declares those same
        # names instead of restoring PostgreSQL's conventional p_ prefix.
        for parameter in converted.parameters:
            if not parameter.metadata.get("cursor_output"):
                parameter.name = normalize_postgres_variable_name(parameter.name)
        for declaration in converted.declarations:
            if isinstance(declaration, VariableDeclaration):
                declaration.name = normalize_postgres_variable_name(declaration.name)
        pending_statements = list(converted.body)
        while pending_statements:
            statement = pending_statements.pop()
            for declaration in statement.attributes.get("declarations", []) or []:
                if isinstance(declaration, VariableDeclaration):
                    declaration.name = normalize_postgres_variable_name(
                        declaration.name
                    )
            pending_statements.extend(getattr(statement, "body", []) or [])
            pending_statements.extend(getattr(statement, "else_body", []) or [])

        converted.header.source_dialect = node.header.source_dialect or "postgres"
        converted.header.target_dialect = "mssql"

        applied_types = list({
            (item["source"], item["target"]): item
            for item in datatype_converter.applied_mappings
        }.values())

        converted.metadata = {
            "source": {
                "dialect": node.header.source_dialect or "postgres",
                "language": node.metadata.get("routine_language", "PLPGSQL"),
                "original_sql": node.original_sql,
            },
            "target": {
                "dialect": "mssql",
                "language": "TSQL",
                "procedure_type": converted.header.procedure_type,
            },
            "conversion": {
                "status": "partial" if warnings else "mapped",
                "pipeline_stage": "ir_conversion",
                "generator_executed": False,
                "message": (
                    "PostgreSQL procedure IR was mapped to MSSQL-target IR. SQL generation has not been performed."
                    if not warnings
                    else "PostgreSQL procedure IR was mapped where supported. Review the warnings before SQL generation."
                ),
            },
            "conversion_mappings": {
                "available": {
                    "data_types": type_mappings,
                    "functions": function_mappings,
                    "function_handlers": function_handlers,
                    "operators": operator_mappings,
                    "ambiguous_reverse_choices": selected_ambiguities,
                    "mapping_origins": loaded_mappings.data_type_origins,
                    "mapping_rules": loaded_mappings.mapping_rules,
                    "mapping_ambiguities": unresolved_ambiguities,
                    "variable_names": variable_names,
                    **(
                        {"cursor_output_type": cursor_output_type}
                        if cursor_output_type
                        else {}
                    ),
                },
                "applied": {"data_types": applied_types},
            },
            "validation": {
                "status": "passed",
                "scope": "IR structure and mapping trace; generated SQL was not validated",
                "errors": [],
            },
            "warnings": warnings,
            "unsupported_features": list(warnings),
        }
        return converted

    @staticmethod
    def _all_exception_blocks_converted(statements: list[Statement]) -> bool:
        """Return True when no unconverted PG_EXCEPTION handlers remain in the body."""
        for stmt in statements:
            if (
                stmt.statement_type == StatementKind.EXCEPTION
                and stmt.attributes.get("handler_type") == "PG_EXCEPTION"
            ):
                return False
            if stmt.statement_type == StatementKind.BLOCK and stmt.attributes.get(
                "has_exception_handler"
            ):
                return False
            if not PostgreSQLProcedureConverter._all_exception_blocks_converted(stmt.body):
                return False
            if not PostgreSQLProcedureConverter._all_exception_blocks_converted(stmt.else_body):
                return False
            catch_body = stmt.attributes.get("catch_body")
            if isinstance(catch_body, list) and not PostgreSQLProcedureConverter._all_exception_blocks_converted(
                catch_body
            ):
                return False
        return True

    def _convert_data_type(
        self,
        source_type: str | None,
        datatype_converter: PostgreSQLDataTypeConverter,
        warnings: list[dict[str, str]],
        name: str,
        location,
    ) -> str | None:
        raw = str(source_type or "").strip()
        if not raw:
            warnings.append(
                self._warning(
                    "POSTGRES_DATA_TYPE_MISSING",
                    f"No PostgreSQL data type was recorded for {name!r}.",
                    location,
                )
            )
            return source_type
        if is_postgres_array_type(raw):
            warnings.append(
                self._warning(
                    "POSTGRES_ARRAY_TYPE_REQUIRES_REVIEW",
                    f"PostgreSQL array type {source_type!r} has no direct MSSQL type equivalent.",
                    location,
                )
            )
            return source_type

        target, found = datatype_converter.convert_with_status(raw)
        if not found:
            warnings.append(
                self._warning(
                    "POSTGRES_DATA_TYPE_NOT_MAPPED",
                    f"PostgreSQL data type {source_type!r} has no configured MSSQL mapping.",
                    location,
                )
            )
            return source_type
        return target

    @classmethod
    def _collect_source_types(cls, procedure: Procedure) -> set[str]:
        found: set[str] = set()

        def visit(item):
            if isinstance(item, Statement):
                source_sql = item.original_sql or item.attributes.get("source_sql", "")
                if source_sql:
                    found.update(extract_postgres_data_types(str(source_sql)))
            if isinstance(item, dict):
                for key, child in item.items():
                    if key == "data_type" and isinstance(child, str) and child.strip():
                        found.add(child)
                    visit(child)
            elif isinstance(item, (list, tuple)):
                for child in item:
                    visit(child)
            elif is_dataclass(item):
                for field_ in fields(item):
                    child = getattr(item, field_.name)
                    if field_.name == "data_type" and isinstance(child, str) and child.strip():
                        found.add(child)
                    visit(child)

        visit(procedure.parameters)
        visit(procedure.declarations)
        visit(procedure.body)
        return found

    @classmethod
    def _collect_handler_type_arguments(
        cls,
        procedure: Procedure,
        function_handler_options: dict[str, dict],
    ) -> set[str]:
        """Collect literal type arguments declared by database handler metadata."""
        configured_indexes = {
            str(function_name).strip().upper().removesuffix("()"): {
                index
                for index in options.get("type_argument_indexes", [])
                if isinstance(index, int) and index >= 0
            }
            for function_name, options in function_handler_options.items()
            if isinstance(options, dict)
            and isinstance(options.get("type_argument_indexes", []), list)
        }
        configured_indexes = {
            name: indexes for name, indexes in configured_indexes.items() if indexes
        }
        if not configured_indexes:
            return set()

        try:
            import sqlglot
            from sqlglot import exp
        except ImportError:  # pragma: no cover - SQLGlot is a required dependency
            return set()

        types: set[str] = set()
        pending = list(procedure.body)
        while pending:
            statement = pending.pop()
            source_sql = str(
                statement.original_sql
                or statement.attributes.get("source_sql")
                or ""
            ).strip().rstrip(";").strip()
            open_for = re.match(
                r'(?is)^OPEN\s+(?:"(?:""|[^"])+"|[\w$]+)\s+FOR\s+(?P<query>[\s\S]+)$',
                source_sql,
            )
            if open_for:
                source_sql = open_for.group("query").strip()
            if source_sql:
                try:
                    roots = sqlglot.parse(
                        source_sql,
                        read="postgres",
                        error_level=sqlglot.errors.ErrorLevel.IGNORE,
                    )
                except Exception:
                    roots = []
                for root in roots:
                    if root is None:
                        continue
                    for function in root.find_all(exp.Func):
                        name = (
                            str(function.this)
                            if isinstance(function, exp.Anonymous)
                            else str(function.sql_name() or "")
                        ).strip().upper().removesuffix("()")
                        indexes = configured_indexes.get(name, set())
                        if not indexes:
                            continue
                        arguments = list(function.args.get("expressions") or [])
                        this_arg = function.args.get("this")
                        if this_arg is not None and not isinstance(
                            function, exp.Anonymous
                        ):
                            arguments.insert(0, this_arg)
                        for index in indexes:
                            if index >= len(arguments):
                                continue
                            argument = arguments[index]
                            if isinstance(argument, exp.Literal) and argument.is_string:
                                value = str(argument.this).strip()
                                if value:
                                    types.add(value)
            pending.extend(statement.body)
            pending.extend(statement.else_body)
            pending.extend(
                child
                for child in statement.attributes.get("catch_body", []) or []
                if isinstance(child, Statement)
            )
        return types

    @classmethod
    def _collect_procedure_sql(cls, procedure: Procedure) -> str:
        chunks: list[str] = []

        def visit(statements):
            for stmt in statements:
                sql = stmt.original_sql or stmt.attributes.get("source_sql")
                if isinstance(sql, str) and sql.strip():
                    chunks.append(sql)
                visit(stmt.body)
                visit(stmt.else_body)
                for handler in stmt.attributes.get("exception_handlers", []) or []:
                    if isinstance(handler, Statement):
                        visit([handler])

        visit(procedure.body)
        return "\n".join(chunks)

    @classmethod
    def _collect_diagnostics_items(cls, statements: list[Statement]) -> set[str]:
        """Find PostgreSQL diagnostics names needed for reverse mapping lookup."""
        items: set[str] = set()
        pending = list(statements)
        while pending:
            statement = pending.pop()
            source_sql = str(
                statement.attributes.get("source_sql")
                or statement.original_sql
                or ""
            )
            match = re.match(
                r"(?is)^GET\s+(?:(?:CURRENT|STACKED)\s+)?DIAGNOSTICS\s+(.+)$",
                source_sql.strip().rstrip(";"),
            )
            if match:
                items.update(
                    item.upper()
                    for item in re.findall(
                        r"(?i)(?::=|=)\s*([A-Za-z_][A-Za-z0-9_]*)",
                        match.group(1),
                    )
                )
            pending.extend(statement.body)
            pending.extend(statement.else_body)
            pending.extend(
                item
                for item in statement.attributes.get("catch_body", []) or []
                if isinstance(item, Statement)
            )
        return items

    @classmethod
    def _collect_output_constructs(cls, statements: list[Statement]) -> set[str]:
        """Collect procedural output levels needed for database mapping lookup."""
        outputs: set[str] = set()
        pending = list(statements)
        while pending:
            statement = pending.pop()
            if statement.statement_type == StatementKind.OUTPUT:
                level = str(statement.attributes.get("raise_level", "NOTICE")).upper()
                outputs.add(f"RAISE {level}")
            pending.extend(statement.body)
            pending.extend(statement.else_body)
            pending.extend(
                item
                for item in statement.attributes.get("catch_body", []) or []
                if isinstance(item, Statement)
            )
            pending.extend(
                item
                for item in statement.attributes.get("exception_handlers", []) or []
                if isinstance(item, Statement)
            )
        # The seeded RAISE NOTICE mapping provides the shared PRINT handler and
        # target for all nonexception RAISE levels.
        return {"RAISE NOTICE"} if outputs else set()

    @classmethod
    def _collect_strict_into_constructs(cls, statements: list[Statement]) -> set[str]:
        """Request metadata when a SELECT INTO STRICT statement is present."""
        found = False
        pending = list(statements)
        while pending:
            statement = pending.pop()
            source_sql = str(
                statement.attributes.get("source_sql")
                or statement.original_sql
                or ""
            )
            if (
                statement.statement_type == StatementKind.SELECT
                and re.search(r"(?is)\bINTO\s+STRICT\b", source_sql)
            ):
                found = True
            pending.extend(statement.body)
            pending.extend(statement.else_body)
            pending.extend(
                item
                for item in statement.attributes.get("catch_body", []) or []
                if isinstance(item, Statement)
            )
            pending.extend(
                item
                for item in statement.attributes.get("exception_handlers", []) or []
                if isinstance(item, Statement)
            )
        return {"SELECT INTO STRICT"} if found else set()

    @staticmethod
    def _warning(code: str, message: str, location) -> dict[str, str]:
        location_text = (
            f"{location.line}:{location.column}" if location is not None else "unknown"
        )
        return {"code": code, "message": message, "location": location_text}
