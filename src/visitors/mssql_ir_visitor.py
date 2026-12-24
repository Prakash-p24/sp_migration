"""Build the shared, recursive IR from MSSQL ANTLR parse trees."""

import re

from src.generated.mssql.TSqlParser import TSqlParser
from src.generated.mssql.TSqlParserVisitor import TSqlParserVisitor
from src.ir.enums import SelectIntent, StatementKind
from src.ir.expressions import RawExpression
from src.ir.nodes import SourceLocation
from src.ir.procedure import (
    Procedure,
    ProcedureHeader,
    ProcedureParameter,
    VariableDeclaration,
)
from src.ir.semantic import SelectIntentAnalyzer
from src.ir.statements import Statement, UnsupportedStatement


class MSSQLIRVisitor(TSqlParserVisitor):
    """Translate source syntax to common IR while preserving unknown syntax."""

    def visitTsql_file(self, ctx: TSqlParser.Tsql_fileContext) -> list[Procedure]:
        inline_table_types = self._collect_inline_table_types(ctx)
        procedures: list[Procedure] = []
        for node in self._walk(ctx):
            if isinstance(node, TSqlParser.Create_or_alter_procedureContext):
                procedure = self.visitCreate_or_alter_procedure(node)
                if inline_table_types:
                    procedure.metadata["table_type_definitions"] = {
                        key: dict(value)
                        for key, value in inline_table_types.items()
                    }
                procedures.append(procedure)
        return procedures

    def visitCreate_or_alter_procedure(
        self, ctx: TSqlParser.Create_or_alter_procedureContext
    ) -> Procedure:
        name = ctx.procName
        schema = name.schema.getText() if name.schema else None
        procedure = Procedure(
            header=ProcedureHeader(
                procedure_name=name.procedure.getText(),
                schema=schema,
                source_dialect="mssql",
                target_dialect="postgres",
                procedure_type="PROCEDURE",
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
                metadata={"source_operation": ctx.proc.text},
            ),
            parameters=[self.visitProcedure_param(param) for param in ctx.procedure_param()],
            location=self._location(ctx),
            original_sql=self._source_text(ctx),
            metadata={
                "source_language": "TSQL",
                "source_function_calls": self._collect_function_calls(ctx),
            },
        )
        for clause in ctx.sql_clauses():
            statement = self._build_clause(clause, procedure)
            if statement is not None:
                procedure.body.append(statement)
        procedure.exception_handlers = self._collect_exception_handlers(procedure.body)
        return procedure

    def visitProcedure_param(
        self, ctx: TSqlParser.Procedure_paramContext
    ) -> ProcedureParameter:
        type_schema = (
            self._source_text(ctx.type_schema).strip()
            if getattr(ctx, "type_schema", None)
            else None
        )
        is_readonly = bool(ctx.READONLY())
        data_type_metadata: dict[str, Any] = {}
        metadata: dict[str, Any] = {}
        if type_schema:
            data_type_metadata["type_schema"] = type_schema
        if is_readonly:
            metadata["is_readonly"] = True
            metadata["parameter_kind"] = "TABLE_VALUED_PARAMETER"
        return ProcedureParameter(
            name=ctx.LOCAL_ID().getText().lstrip("@"),
            data_type=ctx.data_type().getText(),
            # SQL Server OUTPUT parameters can be read and written, so map them
            # to PostgreSQL INOUT parameters.
            mode="INOUT" if ctx.OUT() or ctx.OUTPUT() else "IN",
            default_value=self._source_text(ctx.default_val)
            if ctx.default_val
            else None,
            data_type_metadata=data_type_metadata,
            location=self._location(ctx),
            original_sql=self._source_text(ctx),
            metadata=metadata,
        )

    def _build_clause(self, clause, procedure: Procedure) -> Statement | None:
        """Build one clause, dispatching through grammar wrappers as needed."""
        dml = clause.dml_clause()
        if dml:
            return self._build_dml(dml)

        other = clause.another_statement()
        if other:
            declaration = other.declare_statement()
            if declaration:
                declared = self._declarations(declaration)
                procedure.declarations.extend(declared)
                return Statement(
                    statement_type=StatementKind.DECLARE,
                    attributes={"declarations": declared},
                    location=self._location(clause),
                    original_sql=self._source_text(clause),
                )
            for method_name, kind in (
                ("execute_statement", StatementKind.CALL),
                ("cursor_statement", StatementKind.CURSOR),
                ("transaction_statement", StatementKind.TRANSACTION),
                ("set_statement", StatementKind.ASSIGNMENT),
            ):
                method = getattr(other, method_name, None)
                context = method() if method else None
                if context:
                    sql = self._source_text(context)
                    if kind == StatementKind.CALL and sql.lstrip().upper().startswith(
                        ("EXECUTE IMMEDIATE", "PREPARE", "DEALLOCATE")
                    ):
                        kind = StatementKind.DYNAMIC_SQL
                    if kind == StatementKind.CALL and re.match(
                        r"(?is)^\s*EXEC(?:UTE)?\s*\(\s*@?[A-Za-z_][\w$]*\s*\)",
                        sql,
                    ):
                        kind = StatementKind.DYNAMIC_SQL
                    if kind == StatementKind.CALL and "SP_EXECUTESQL" in sql.upper():
                        kind = StatementKind.DYNAMIC_SQL
                    attributes = {"source_sql": sql}
                    if kind == StatementKind.TRANSACTION:
                        attributes.update(self._transaction_attributes(context))
                    if kind in {StatementKind.CALL, StatementKind.DYNAMIC_SQL}:
                        call = self._execute_call_attributes(context)
                        if call is not None:
                            attributes["call"] = call
                    if kind == StatementKind.DYNAMIC_SQL:
                        dynamic_variable = re.search(
                            r"(?is)^\s*EXEC(?:UTE)?\s*\(?\s*"
                            r"(?:sp_executesql\s+)?@(?P<name>[A-Za-z_][\w$]*)\s*\)?",
                            sql,
                        )
                        if dynamic_variable:
                            attributes["dynamic_sql_variable"] = (
                                dynamic_variable.group("name")
                            )
                        elif (
                            call is not None
                            and str(call.get("procedure", ""))
                            .split(".")[-1]
                            .strip("[]")
                            .casefold()
                            == "sp_executesql"
                        ):
                            # Schema-qualified calls such as
                            # EXEC sys.sp_executesql @sql do not match the
                            # simple EXEC @sql regex above. The parsed call
                            # already identifies the query-text argument.
                            arguments = call.get("arguments", [])
                            if arguments:
                                query_text = str(arguments[0].get("value", "")).strip()
                                query_variable = re.fullmatch(
                                    r"@?([A-Za-z_][\w$]*)", query_text
                                )
                                if query_variable:
                                    attributes["dynamic_sql_variable"] = (
                                        query_variable.group(1)
                                    )
                    if kind == StatementKind.ASSIGNMENT and context.expression():
                        nested_query = next(
                            (
                                item.select_statement()
                                for item in self._walk(context.expression())
                                if isinstance(item, TSqlParser.SubqueryContext)
                            ),
                            None,
                        )
                        if nested_query and nested_query.for_clause() and nested_query.for_clause().JSON():
                            attributes["json_subquery"] = self._select(nested_query)
                    return Statement(
                        statement_type=kind,
                        attributes=attributes,
                        location=self._location(context),
                        original_sql=sql,
                        metadata={"source_dialect": "mssql"},
                    )
            return self._unsupported(clause, "another_statement")

        control = self._find_outer_control(clause)
        if control is None:
            print_statement = next(
                (
                    node
                    for node in self._walk(clause)
                    if isinstance(node, TSqlParser.Print_statementContext)
                ),
                None,
            )
            if print_statement and print_statement.expression():
                return Statement(
                    statement_type=StatementKind.OUTPUT,
                    attributes={
                        "output_kind": "PRINT",
                        "message": self._source_text(print_statement.expression()),
                    },
                    location=self._location(print_statement),
                    original_sql=self._source_text(print_statement),
                    metadata={"source_dialect": "mssql"},
                )
            if clause.ddl_clause():
                source_sql = self._source_text(clause.ddl_clause())
                normalized = source_sql.lstrip().upper()
                if normalized.startswith(("CREATE TABLE #", "DROP TABLE")):
                    return Statement(
                        statement_type=StatementKind.TEMPORARY_OBJECT,
                        attributes={"source_sql": source_sql},
                        location=self._location(clause),
                        original_sql=source_sql,
                        metadata={"source_dialect": "mssql"},
                    )
            return self._unsupported(clause, "sql_clauses")
        return self._build_control(control, procedure)

    @classmethod
    def _collect_function_calls(cls, procedure_context) -> list[dict[str, str]]:
        """Collect function calls from parsed T-SQL nodes, not raw text patterns."""
        calls = []
        seen = set()
        for node in cls._walk(procedure_context):
            if not isinstance(node, TSqlParser.Function_callContext):
                continue
            if (
                isinstance(node, TSqlParser.BUILT_IN_FUNCContext)
                and isinstance(
                    node.built_in_functions(), TSqlParser.NEXT_VALUE_FORContext
                )
            ):
                # NEXT VALUE FOR is a sequence expression, not a scalar
                # function name to resolve through function mappings.
                continue
            if isinstance(node, TSqlParser.SCALAR_FUNCTIONContext):
                name_context = node.scalar_function_name()
                raw_name = name_context.getText() if name_context else node.start.text
                kind = "SCALAR_FUNCTION"
            else:
                raw_name = node.start.text
                kind = type(node).__name__.removesuffix("Context")
            name = raw_name.split(".")[-1].strip("[]").upper()
            key = (name, kind)
            if name and key not in seen:
                calls.append({
                    "name": name,
                    "kind": kind,
                    "location": f"{node.start.line}:{node.start.column}",
                })
                seen.add(key)
        return calls

    def _build_control(self, node, procedure: Procedure) -> Statement:
        if isinstance(node, TSqlParser.Block_statementContext):
            return Statement(
                statement_type=StatementKind.BLOCK,
                body=self._build_clauses(node.sql_clauses(), procedure),
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.If_statementContext):
            clauses = node.sql_clauses()
            return Statement(
                statement_type=StatementKind.IF,
                attributes={
                    "condition": self._source_text(node.search_condition()),
                    "condition_expression": self._condition_expression(
                        node.search_condition()
                    ),
                },
                body=self._build_clauses(clauses[:1], procedure),
                else_body=self._build_clauses(clauses[1:], procedure),
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.While_statementContext):
            clauses = node.sql_clauses()
            body = self._build_clauses(clauses, procedure)
            if node.BREAK():
                body.append(Statement(statement_type=StatementKind.BREAK))
            if node.CONTINUE():
                body.append(Statement(statement_type=StatementKind.CONTINUE))
            return Statement(
                statement_type=StatementKind.LOOP,
                attributes={
                    "loop_type": "WHILE",
                    "condition": self._source_text(node.search_condition()),
                    "condition_expression": self._condition_expression(
                        node.search_condition()
                    ),
                },
                body=body,
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.Try_catch_statementContext):
            try_clauses = []
            catch_clauses = []
            end_try = node.getToken(TSqlParser.END, 0)
            split_index = end_try.symbol.tokenIndex if end_try else -1
            for child in self._children(node):
                if isinstance(child, TSqlParser.Sql_clausesContext):
                    if child.start.tokenIndex < split_index:
                        try_clauses.append(child)
                    else:
                        catch_clauses.append(child)
            return Statement(
                statement_type=StatementKind.EXCEPTION,
                attributes={
                    "handler_type": "TRY_CATCH",
                    "catch_body": self._build_clauses(catch_clauses, procedure),
                },
                body=self._build_clauses(try_clauses, procedure),
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.Return_statementContext):
            return Statement(
                statement_type=StatementKind.RETURN,
                attributes={"value": self._source_text(node.expression())}
                if node.expression()
                else {},
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.Break_statementContext):
            return Statement(statement_type=StatementKind.BREAK, original_sql=self._source_text(node))
        if isinstance(node, TSqlParser.Continue_statementContext):
            return Statement(statement_type=StatementKind.CONTINUE, original_sql=self._source_text(node))
        if isinstance(node, TSqlParser.Goto_statementContext):
            return Statement(
                statement_type=StatementKind.GOTO,
                attributes={"target": self._source_text(node)},
                original_sql=self._source_text(node),
                location=self._location(node),
            )

        if isinstance(node, TSqlParser.Throw_statementContext):
            message_context = node.throw_message()
            statement = self._unsupported(
                node,
                type(node).__name__,
                kind=StatementKind.EXCEPTION,
            )
            statement.attributes.update({
                "throw_is_rethrow": message_context is None,
                "throw_message": (
                    self._source_text(message_context)
                    if message_context is not None
                    else None
                ),
            })
            return statement

        if isinstance(node, TSqlParser.Raiseerror_statementContext):
            statement = self._unsupported(
                node,
                type(node).__name__,
                kind=StatementKind.EXCEPTION,
            )
            is_legacy = node.LR_BRACKET() is None
            with_options = [
                opt
                for opt, token in (
                    ("LOG", node.LOG()),
                    ("SETERROR", node.SETERROR()),
                    ("NOWAIT", node.NOWAIT()),
                )
                if token is not None
            ]
            if is_legacy:
                statement.attributes.update({
                    "raiserror_is_legacy": True,
                    "raiserror_is_msg_id": True,
                    "raiserror_with_options": with_options,
                })
                return statement

            msg_text = node.msg.text if node.msg is not None else None
            msg_is_id = bool(msg_text and re.fullmatch(r"\d+", msg_text))
            severity_text = (
                self._source_text(node.severity) if node.severity is not None else None
            )
            state_text = (
                self._source_text(node.state_) if node.state_ is not None else None
            )
            format_args: list[str] = []
            seen_state = False
            for child in node.children or []:
                if child is node.state_:
                    seen_state = True
                    continue
                if not seen_state:
                    continue
                symbol = getattr(child, "symbol", None)
                if symbol is not None and symbol.type in {
                    TSqlParser.RR_BRACKET,
                    TSqlParser.WITH,
                }:
                    break
                if symbol is not None and symbol.type == TSqlParser.COMMA:
                    continue
                if isinstance(child, TSqlParser.Constant_LOCAL_IDContext) or (
                    symbol is not None and symbol.type == TSqlParser.NULL_
                ):
                    format_args.append(self._source_text(child))

            statement.attributes.update({
                "raiserror_is_legacy": False,
                "raiserror_is_msg_id": msg_is_id,
                "raiserror_message": msg_text,
                "raiserror_severity": severity_text,
                "raiserror_state": state_text,
                "raiserror_args": format_args,
                "raiserror_with_options": with_options,
            })
            return statement

        kind = StatementKind.OTHER
        return self._unsupported(node, type(node).__name__, kind=kind)

    def _transaction_attributes(
        self, context: TSqlParser.Transaction_statementContext
    ) -> dict:
        """Extract dialect-neutral transaction action and optional identifier from ANTLR."""
        if context.SAVE():
            action = "SAVEPOINT"
        elif context.BEGIN():
            action = "BEGIN"
        elif context.COMMIT():
            action = "COMMIT"
        elif context.ROLLBACK():
            action = "ROLLBACK"
        else:
            action = "OTHER"
        name_node = context.id_() or context.LOCAL_ID()
        return {
            "tx_action": action,
            "tx_name": self._source_text(name_node).strip() if name_node else None,
            "distributed": bool(context.DISTRIBUTED()),
        }

    def _execute_call_attributes(self, execute_context) -> dict | None:
        """Preserve static EXEC arguments and their OUTPUT markers in the IR."""
        body = execute_context.execute_body()
        if (
            body is None
            or body.func_proc_name_server_database_schema() is None
            or getattr(body, "return_status", None) is not None
        ):
            return None

        procedure = self._source_text(body.func_proc_name_server_database_schema())
        args_context = body.execute_statement_arg()
        arguments = []
        if args_context is not None:
            for item in self._walk(args_context):
                if isinstance(item, TSqlParser.Execute_statement_arg_namedContext):
                    parameter = item.value
                    name = item.name.text.lstrip("@") if item.name else None
                elif isinstance(item, TSqlParser.Execute_statement_arg_unnamedContext):
                    parameter = item.value
                    name = None
                else:
                    continue

                value = self._source_text(parameter).strip()
                is_output = bool(parameter.OUTPUT() or parameter.OUT())
                if is_output:
                    value = re.sub(
                        r"\s+(?:OUTPUT|OUT)\s*$",
                        "",
                        value,
                        flags=re.IGNORECASE,
                    )
                arguments.append({
                    "name": name,
                    "value": value,
                    "is_output": is_output,
                })

        return {"procedure": procedure, "arguments": arguments}

    def _build_dml(self, node) -> Statement:
        if node.select_statement_standalone():
            return self._select(node.select_statement_standalone())
        if node.update_statement():
            ctx = node.update_statement()
            assignments = {}
            assignment_expressions = {}
            for item in ctx.update_elem():
                text = self._source_text(item)
                if "=" in text:
                    target, value = text.split("=", 1)
                    assignments[target.strip()] = value.strip()
                    if item.expression():
                        assignment_expressions[target.strip()] = self._raw_expression(
                            item.expression()
                        )
            attributes = {
                "table": self._source_text(ctx.ddl_object())
                if ctx.ddl_object()
                else self._source_text(ctx.rowset_function_limited()),
                "set": assignments,
                "set_expressions": assignment_expressions,
                **({"where": self._source_text(ctx.search_condition())}
                   if ctx.search_condition() else {}),
                **({"where_expression": self._raw_expression(ctx.search_condition())}
                   if ctx.search_condition() else {}),
            }
            if ctx.output_clause():
                output_clause = ctx.output_clause()
                if not output_clause.INTO():
                    self._capture_dml_output(ctx, output_clause, attributes)
                else:
                    output_target = (
                        output_clause.LOCAL_ID().getText()
                        if output_clause.LOCAL_ID()
                        else self._source_text(output_clause.table_name())
                        if output_clause.table_name()
                        else None
                    )
                    if not output_clause.LOCAL_ID():
                        attributes["unsupported_output_clause"] = self._source_text(
                            output_clause
                        )
                    else:
                        output_columns = (
                            [
                                self._source_text(item)
                                for item in output_clause.column_name_list().id_()
                            ]
                            if output_clause.column_name_list()
                            else None
                        )
                        output_expressions = [
                            self._source_text(
                                item.expression() or item.asterisk()
                            )
                            for item in output_clause.output_dml_list_elem()
                        ]
                        source_sql = self._source_text(ctx)
                        output_sql = self._source_text(output_clause)
                        attributes["output_into"] = {
                            "target": output_target,
                            "columns": output_columns,
                            "expressions": output_expressions,
                            "source_sql_without_output": source_sql.replace(
                                output_sql, "", 1
                            ),
                        }
            return Statement(
                statement_type=StatementKind.UPDATE,
                attributes=attributes,
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        if node.insert_statement():
            ctx = node.insert_statement()
            insert_value = ctx.insert_statement_value()
            attributes = {
                "table": self._source_text(ctx.ddl_object())
                if ctx.ddl_object()
                else "",
                "columns": self._source_text(ctx.insert_column_name_list())
                if ctx.insert_column_name_list()
                else None,
                "values_or_query": self._source_text(insert_value),
            }
            output_clause = ctx.output_clause()
            if output_clause:
                if output_clause.INTO():
                    output_target = (
                        output_clause.LOCAL_ID().getText()
                        if output_clause.LOCAL_ID()
                        else self._source_text(output_clause.table_name())
                        if output_clause.table_name()
                        else None
                    )
                    if not output_target:
                        attributes["unsupported_output_clause"] = self._source_text(
                            output_clause
                        )
                    else:
                        output_columns = (
                            [
                                self._source_text(item)
                                for item in output_clause.column_name_list().id_()
                            ]
                            if output_clause.column_name_list()
                            else None
                        )
                        output_sql = self._source_text(output_clause)
                        source_sql = self._source_text(ctx)
                        attributes["output_into"] = {
                            "target": output_target,
                            "columns": output_columns,
                            "expressions": [
                                self._source_text(
                                    item.expression() or item.asterisk()
                                )
                                for item in output_clause.output_dml_list_elem()
                            ],
                            "source_sql_without_output": source_sql.replace(
                                output_sql, "", 1
                            ),
                        }
                else:
                    self._capture_dml_output(ctx, output_clause, attributes)
            execute_context = (
                insert_value.execute_statement()
                if insert_value and insert_value.execute_statement()
                else None
            )
            if execute_context:
                execute_call = self._execute_call_attributes(execute_context)
                if execute_call:
                    proc_name = (
                        str(execute_call.get("procedure", ""))
                        .split(".")[-1]
                        .strip("[]")
                        .casefold()
                    )
                    if proc_name == "sp_executesql":
                        attributes["dynamic_sql_exec"] = execute_call
                    else:
                        attributes["exec_call"] = execute_call
            derived_table = insert_value.derived_table() if insert_value else None
            subqueries = derived_table.subquery() if derived_table else []
            if (
                len(subqueries) == 1
                and any(
                    isinstance(item, TSqlParser.Open_jsonContext)
                    for item in self._walk(derived_table)
                )
            ):
                attributes["source_query"] = self._select(
                    subqueries[0].select_statement()
                )
            return Statement(
                statement_type=StatementKind.INSERT,
                attributes=attributes,
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        if node.delete_statement():
            ctx = node.delete_statement()
            # The grammar attaches the CTE to Delete_statementContext, not
            # Dml_clauseContext. Preserve that entire context so translation
            # sees the CTE and its DELETE as one statement.
            with_expression = getattr(ctx, "with_expression", None)
            has_cte = callable(with_expression) and bool(with_expression())
            attributes = {
                "table": self._source_text(ctx.delete_statement_from()),
                **({"where": self._source_text(ctx.search_condition())}
                   if ctx.search_condition() else {}),
                **({"has_cte": True} if has_cte else {}),
            }
            output_clause = ctx.output_clause()
            if output_clause:
                output_sql = self._source_text(output_clause)
                if output_clause.INTO():
                    output_target = (
                        output_clause.LOCAL_ID().getText()
                        if output_clause.LOCAL_ID()
                        else self._source_text(output_clause.table_name())
                        if output_clause.table_name()
                        else None
                    )
                    if not output_target:
                        attributes["unsupported_output_clause"] = output_sql
                    else:
                        output_columns = (
                            [
                                self._source_text(item)
                                for item in output_clause.column_name_list().id_()
                            ]
                            if output_clause.column_name_list()
                            else None
                        )
                        source_sql = self._source_text(ctx)
                        attributes["output_into"] = {
                            "target": output_target,
                            "columns": output_columns,
                            "expressions": [
                                self._source_text(
                                    item.expression() or item.asterisk()
                                )
                                for item in output_clause.output_dml_list_elem()
                            ],
                            "source_sql_without_output": source_sql.replace(
                                output_sql, "", 1
                            ),
                        }
                else:
                    self._capture_dml_output(ctx, output_clause, attributes)
            return Statement(
                statement_type=StatementKind.DELETE,
                attributes=attributes,
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        if node.merge_statement():
            ctx = node.merge_statement()
            return Statement(
                statement_type=StatementKind.MERGE,
                attributes={
                    "target": self._source_text(ctx.ddl_object()),
                    "source_and_actions": self._source_text(ctx),
                },
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        return self._unsupported(node, "dml_clause")

    def _capture_dml_output(self, statement_ctx, output_clause, attributes) -> None:
        """Keep no-INTO OUTPUT expressions and source SQL together for translation."""
        output_sql = self._source_text(output_clause)
        attributes["dml_output"] = [
            {
                "expression": self._source_text(item.expression() or item.asterisk()),
                "alias": self._source_text(item.as_column_alias())
                if item.as_column_alias()
                else None,
            }
            for item in output_clause.output_dml_list_elem()
        ]
        attributes["source_sql_without_output"] = self._source_text(
            statement_ctx
        ).replace(output_sql, "", 1)

    def _select(self, ctx) -> Statement:
        select_statement = (
            ctx.select_statement()
            if callable(getattr(ctx, "select_statement", None))
            else ctx
        )
        query_expression = select_statement.query_expression()
        query = query_expression.query_specification()
        elements = query.columns.selectElement
        assignment_targets = [element.LOCAL_ID().getText() for element in elements if element.LOCAL_ID()]
        intent = SelectIntentAnalyzer.analyze(
            has_variable_assignment=bool(assignment_targets),
            has_into_table=bool(query.into),
        )
        if (
            intent == SelectIntent.RESULT_SET
            and not query.from_
            and len(elements) == 1
        ):
            intent = SelectIntent.SCALAR_RESULT
        order_by = []
        if query_expression.select_order_by_clause():
            order_clause = query_expression.select_order_by_clause().order_by_clause()
            if order_clause:
                order_by = [self._source_text(item) for item in order_clause.order_bys]
        attrs = {
            "columns": [self._column_reference(element) for element in elements],
            "distinct": bool(
                query.allOrDistinct
                and query.allOrDistinct.text.upper() == "DISTINCT"
            ),
            "from": None,
            "joins": [],
            "where": self._source_text(query.where) if query.where else None,
            "group_by": [self._source_text(item) for item in query.groupBys],
            "having": self._source_text(query.having) if query.having else None,
            "order_by": order_by,
        }
        for_clause = select_statement.for_clause()
        if for_clause and for_clause.JSON():
            root_name = None
            root_tokens = for_clause.ROOT()
            string_tokens = for_clause.STRING()
            if root_tokens and string_tokens:
                root_name = string_tokens[0].getText().strip("'").replace("''", "'")
            option_mappings = []
            if for_clause.INCLUDE_NULL_VALUES():
                option_mappings.append("FOR JSON INCLUDE_NULL_VALUES")
            if for_clause.WITHOUT_ARRAY_WRAPPER():
                option_mappings.append("FOR JSON WITHOUT_ARRAY_WRAPPER")
            if root_tokens:
                option_mappings.append("FOR JSON ROOT")
            attrs["json_output"] = {
                "mapping_key": "FOR JSON PATH" if for_clause.PATH() else "FOR JSON AUTO",
                "option_mappings": option_mappings,
                "root": root_name,
            }
        with_expression = getattr(ctx, "with_expression", None)
        if callable(with_expression) and with_expression():
            attrs["has_cte"] = True
        if query.from_:
            non_ansi = query.from_.non_ansi_join()
            table_sources = non_ansi.source if non_ansi else query.from_.source
            if table_sources:
                attrs["from"], attrs["joins"] = self._table_source_ir(table_sources[0])
                # Comma-separated sources are legacy cross joins in T-SQL.
                for source in table_sources[1:]:
                    attrs["joins"].append({
                        "type": "CROSS",
                        "table": self._table_reference(source.table_source_item()),
                        "condition": None,
                    })
        if query.top:
            top = query.top
            if top.top_count():
                count = top.top_count()
                attrs["top_limit"] = (
                    count.DECIMAL().getText()
                    if count.DECIMAL()
                    else self._source_text(count.expression())
                )
                attrs["top_percent"] = False
            elif top.top_percent():
                percent = top.top_percent()
                attrs["top_limit"] = (
                    percent.percent_constant.text
                    if percent.percent_constant
                    else self._source_text(percent.topper_expression)
                )
                attrs["top_percent"] = True
            attrs["top_with_ties"] = bool(top.TIES())
        if assignment_targets:
            attrs["assignment_targets"] = assignment_targets
        if query.into:
            attrs["into"] = self._source_text(query.into)
        return Statement(
            statement_type=StatementKind.SELECT,
            intent=intent.value,
            attributes=attrs,
            location=self._location(ctx),
            original_sql=self._source_text(ctx),
        )

    def _column_reference(self, ctx) -> dict:
        source = self._source_text(ctx).strip()
        if ctx.LOCAL_ID():
            return {
                "kind": "VARIABLE_ASSIGNMENT",
                "target": ctx.LOCAL_ID().getText().lstrip("@"),
                "expression": self._source_text(ctx.expression()).strip()
                if ctx.expression()
                else None,
            }

        alias = None
        if ctx.expression_elem():
            expression_elem = ctx.expression_elem()
            alias_context = expression_elem.as_column_alias()
            if alias_context:
                col_alias_ctx = alias_context.column_alias() if hasattr(alias_context, "column_alias") else None
                alias = self._source_text(col_alias_ctx or alias_context).strip().strip("[]")
            source = self._source_text(expression_elem.expressionAs).strip()

        identifier = r"(?:\[[^\]]+\]|[A-Za-z_][\w$]*)"
        match = re.fullmatch(
            rf"\s*(?P<first>{identifier})(?:\s*\.\s*(?P<second>{identifier}))?\s*",
            source,
        )
        if match:
            qualifier = match.group("first").strip("[]") if match.group("second") else None
            name = (match.group("second") or match.group("first")).strip("[]")
            return {"kind": "COLUMN", "name": name, "table": qualifier, "alias": alias}
        return {"kind": "EXPRESSION", "source_text": source, "alias": alias}

    def _table_reference(self, ctx) -> dict:
        open_json = ctx.open_json() if hasattr(ctx, "open_json") else None
        if open_json:
            return self._openjson_table_reference(open_json)

        temporal_clause = (
            ctx.for_system_time_clause()
            if hasattr(ctx, "for_system_time_clause")
            else None
        )

        source = self._source_text(ctx).strip()
        alias_from_context = None
        if temporal_clause:
            full_table_name = ctx.full_table_name()
            source = self._source_text(full_table_name).strip()
            alias_context = ctx.as_table_alias()
            if alias_context:
                alias_from_context = (
                    self._source_text(alias_context.table_alias()).strip().strip("[]")
                )
        identifier = r"(?:\[[^\]]+\]|[A-Za-z_][\w$]*)"
        match = re.fullmatch(
            rf"\s*(?P<first>{identifier})(?:\s*\.\s*(?P<second>{identifier}))?"
            rf"(?:\s+(?:AS\s+)?(?P<alias>{identifier}))?\s*",
            source,
            flags=re.IGNORECASE,
        )
        if not match:
            return {"kind": "RAW", "source_sql": source}
        first = match.group("first").strip("[]")
        second = match.group("second")
        alias = alias_from_context or match.group("alias")
        if second:
            schema, name = first, second.strip("[]")
        else:
            schema, name = None, first
        if alias:
            alias = alias.strip("[]")
        table = {"kind": "TABLE", "name": name, "schema": schema, "alias": alias}
        if temporal_clause:
            expression = temporal_clause.expression()
            table["system_time_as_of"] = self._source_text(expression).strip()
        return table

    def _openjson_table_reference(self, ctx) -> dict:
        """Keep OPENJSON table-source details structured for target rendering."""
        expressions = ctx.expression()
        columns = []
        declaration = ctx.json_declaration()
        if declaration:
            for item in declaration.json_col:
                column = item.column_declaration()
                path_token = column.STRING()
                path = path_token.getText() if path_token else None
                if path:
                    path = path[1:-1].replace("''", "'")
                columns.append({
                    "name": self._source_text(column.id_()).strip().strip("[]"),
                    "data_type": self._source_text(column.data_type()).strip(),
                    "path": path,
                    "as_json": bool(item.JSON()),
                })

        alias_context = ctx.as_table_alias()
        alias = None
        if alias_context:
            alias = self._source_text(alias_context.table_alias()).strip().strip("[]")

        return {
            "kind": "OPENJSON",
            "expression": self._source_text(expressions[0]).strip(),
            "path": self._source_text(expressions[1]).strip()
            if len(expressions) > 1
            else None,
            "columns": columns,
            "alias": alias,
        }

    def _table_source_ir(self, ctx) -> tuple[dict, list[dict]]:
        """Represent a table source and its supported ANSI joins in SELECT IR."""
        base = self._table_reference(ctx.table_source_item())
        joins = []
        for part in ctx.join_part():
            join = part.join_on()
            if join is None:
                cross_join = part.cross_join()
                if cross_join:
                    joins.append({
                        "type": "CROSS",
                        "table": self._table_reference(cross_join.table_source_item()),
                        "condition": None,
                    })
                    continue
                # Preserve unsupported join forms so generation fails clearly.
                joins.append({"type": "UNSUPPORTED", "source_sql": self._source_text(part)})
                continue
            source_table = self._table_reference(join.source.table_source_item())
            join_type = (
                join.join_type.text.upper() if join.join_type
                else "INNER"
            )
            joins.append({
                "type": join_type,
                "table": source_table,
                "condition": self._source_text(join.cond),
            })
            if join.source.join_part():
                joins.append({
                    "type": "UNSUPPORTED",
                    "source_sql": self._source_text(join.source),
                })
        return base, joins

    def _build_clauses(self, clauses, procedure: Procedure) -> list[Statement]:
        if clauses is None:
            return []
        if isinstance(clauses, TSqlParser.Sql_clausesContext):
            clauses = [clauses]
        result = []
        for clause in clauses:
            statement = self._build_clause(clause, procedure)
            if statement is not None:
                result.append(statement)
        return result

    @staticmethod
    def _collect_exception_handlers(statements: list[Statement]) -> list[Statement]:
        handlers: list[Statement] = []
        for statement in statements:
            if (
                statement.statement_type == StatementKind.EXCEPTION
                and statement.attributes.get("handler_type")
            ):
                handlers.append(statement)
            handlers.extend(
                MSSQLIRVisitor._collect_exception_handlers(statement.body)
            )
            handlers.extend(
                MSSQLIRVisitor._collect_exception_handlers(statement.else_body)
            )
            handlers.extend(
                MSSQLIRVisitor._collect_exception_handlers(
                    statement.attributes.get("catch_body", [])
                )
            )
        return handlers

    def _declarations(self, ctx) -> list:
        declarations = []
        for item in ctx.declare_local():
            declarations.append(
                VariableDeclaration(
                    name=item.LOCAL_ID().getText().lstrip("@"),
                    data_type=item.data_type().getText(),
                    initial_value=self._source_text(item.expression())
                    if item.expression()
                    else None,
                    location=self._location(item),
                    original_sql=self._source_text(item),
                )
            )
        if not declarations and ctx.LOCAL_ID() and ctx.data_type():
            declarations.append(
                VariableDeclaration(
                    name=ctx.LOCAL_ID().getText().lstrip("@"),
                    data_type=ctx.data_type().getText(),
                    location=self._location(ctx),
                    original_sql=self._source_text(ctx),
                )
            )
        if not declarations and ctx.LOCAL_ID():
            table_type = ctx.table_type_definition()
            type_context = table_type or ctx.table_name() or ctx.xml_type_definition()
            if type_context:
                metadata = {"declaration_kind": "COMPLEX"}
                if table_type:
                    columns, unsupported_features = self._extract_table_type_columns(
                        table_type.column_def_table_constraints()
                    )
                    if table_type.table_type_indices():
                        unsupported_features.append(
                            "Table-variable indexes and table constraints are not supported"
                        )
                    metadata = {
                        "declaration_kind": "TABLE_VARIABLE",
                        "columns": columns,
                        "unsupported_features": unsupported_features,
                    }
                declarations.append(
                    VariableDeclaration(
                        name=ctx.LOCAL_ID().getText().lstrip("@"),
                        data_type=self._source_text(type_context),
                        location=self._location(ctx),
                        original_sql=self._source_text(ctx),
                        metadata=metadata,
                    )
                )
        return declarations

    @staticmethod
    def _extract_table_type_columns(constraints) -> tuple[list[dict], list[str]]:
        columns: list[dict] = []
        unsupported_features: list[str] = []
        if constraints:
            for item in constraints.column_def_table_constraint():
                column = item.column_definition()
                if column is None or column.data_type() is None:
                    unsupported_features.append(
                        f"Unsupported table-type definition: {item.getText()}"
                    )
                    continue
                column_name = column.id_().getText()
                if column.column_definition_element():
                    unsupported_features.append(
                        f"Unsupported column features for {column_name}"
                    )
                columns.append(
                    {
                        "name": column_name,
                        "data_type": column.data_type().getText(),
                        "quoted": column_name.startswith(("[", '"')),
                    }
                )
        return columns, unsupported_features

    def _collect_inline_table_types(
        self, ctx: TSqlParser.Tsql_fileContext
    ) -> dict[str, dict]:
        """Extract inline CREATE TYPE ... AS TABLE definitions from the same T-SQL batch."""
        definitions: dict[str, dict] = {}
        for node in self._walk(ctx):
            if not isinstance(node, TSqlParser.Create_typeContext):
                continue
            constraints = node.column_def_table_constraints()
            if constraints is None or getattr(node, "name", None) is None:
                continue
            raw_name = self._source_text(node.name).strip()
            parts = [
                part.strip().strip('[]"')
                for part in raw_name.split(".")
                if part.strip()
            ]
            if not parts:
                continue
            type_schema = parts[-2] if len(parts) >= 2 else None
            type_name = parts[-1]
            columns, unsupported_features = self._extract_table_type_columns(constraints)
            entry = {
                "schema": type_schema,
                "name": type_name,
                "columns": columns,
                "unsupported_features": unsupported_features,
            }
            qualified = f"{type_schema}.{type_name}" if type_schema else type_name
            definitions[qualified.casefold()] = entry
            definitions.setdefault(type_name.casefold(), entry)
        return definitions

    def _find_outer_control(self, clause):
        control_types = (
            TSqlParser.Block_statementContext,
            TSqlParser.If_statementContext,
            TSqlParser.While_statementContext,
            TSqlParser.Try_catch_statementContext,
            TSqlParser.Return_statementContext,
            TSqlParser.Break_statementContext,
            TSqlParser.Continue_statementContext,
            TSqlParser.Goto_statementContext,
            TSqlParser.Throw_statementContext,
            TSqlParser.Raiseerror_statementContext,
        )
        pending = list(reversed(self._children(clause)))
        while pending:
            node = pending.pop()
            if isinstance(node, control_types):
                return node
            pending.extend(reversed(self._children(node)))
        return None

    @staticmethod
    def _unsupported(ctx, parser_rule: str, kind=StatementKind.UNSUPPORTED):
        return UnsupportedStatement(
            statement_type=kind,
            parser_rule=parser_rule,
            attributes={"source_sql": MSSQLIRVisitor._source_text(ctx)},
            original_sql=MSSQLIRVisitor._source_text(ctx),
            location=MSSQLIRVisitor._location(ctx),
            metadata={"source_dialect": "mssql", "unsupported": True},
        )

    @classmethod
    def _raw_expression(cls, ctx):
        if ctx is None:
            return None
        text = cls._source_text(ctx)
        return RawExpression(
            source_text=text,
            location=cls._location(ctx),
            original_sql=text,
            metadata={"source_dialect": "mssql", "expression_unclassified": True},
        )

    @classmethod
    def _condition_expression(cls, ctx):
        expression = cls._raw_expression(ctx)
        if expression is None:
            return None

        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import SqlglotError

        try:
            parsed = sqlglot.parse_one(
                f"SELECT {expression.source_text}",
                read="tsql",
            )
        except SqlglotError:
            return expression

        condition = parsed.expressions[0] if isinstance(parsed, exp.Select) else None
        boolean_nodes = (
            exp.And,
            exp.Or,
            exp.Not,
            exp.EQ,
            exp.NEQ,
            exp.GT,
            exp.GTE,
            exp.In,
            exp.LT,
            exp.LTE,
        )
        supported_nodes = (
            *boolean_nodes,
            exp.Paren,
            exp.Parameter,
            exp.Var,
            exp.Literal,
            exp.Boolean,
            exp.Null,
            exp.Column,
            exp.Identifier,
            exp.Tuple,
        )
        if (
            isinstance(condition, boolean_nodes)
            and all(isinstance(node, supported_nodes) for node in condition.walk())
        ):
            expression.metadata["expression_unclassified"] = False
        return expression

    @staticmethod
    def _children(node):
        return list(node.getChildren()) if hasattr(node, "getChildren") else []

    @classmethod
    def _walk(cls, node):
        pending = [node]
        while pending:
            current = pending.pop()
            yield current
            pending.extend(reversed(cls._children(current)))

    @staticmethod
    def _source_text(ctx) -> str:
        if ctx is None:
            return ""
        if ctx.start and ctx.stop:
            get_input_stream = getattr(ctx.start, "getInputStream", None)
            input_stream = get_input_stream() if get_input_stream else None
            if input_stream is not None:
                return input_stream.getText(ctx.start.start, ctx.stop.stop)
        return ctx.parser.getTokenStream().getText(ctx.start, ctx.stop)

    @staticmethod
    def _location(ctx) -> SourceLocation:
        token = getattr(ctx, "start", None)
        return SourceLocation(line=token.line, column=token.column) if token else None
