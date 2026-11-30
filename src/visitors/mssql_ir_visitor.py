"""Build the shared, recursive IR from MSSQL ANTLR parse trees."""

import re

from src.generated.mssql.TSqlParser import TSqlParser
from src.generated.mssql.TSqlParserVisitor import TSqlParserVisitor
from src.ir.enums import ExpressionKind, SelectIntent, StatementKind
from src.ir.expressions import (
    BinaryExpression,
    CaseExpression,
    CaseWhenClause,
    ColumnReference,
    ComparisonExpression,
    Literal,
    RawExpression,
    UnaryExpression,
    VariableReference,
)
from src.ir.nodes import IRNode, SourceLocation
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
        return [
            self.visitCreate_or_alter_procedure(node)
            for node in self._walk(ctx)
            if isinstance(node, TSqlParser.Create_or_alter_procedureContext)
        ]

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
            metadata={"source_language": "TSQL"},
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
        return ProcedureParameter(
            name=ctx.LOCAL_ID().getText().lstrip("@"),
            data_type=ctx.data_type().getText(),
            mode="OUT" if ctx.OUT() or ctx.OUTPUT() else "IN",
            default_value=self._source_text(ctx.default_val)
            if ctx.default_val
            else None,
            location=self._location(ctx),
            original_sql=self._source_text(ctx),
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
                # Local variables are stored once in procedure.declarations (authoritative for PL/pgSQL)
                return None

            set_stmt = other.set_statement()
            if set_stmt:
                sql = self._source_text(set_stmt)
                target = None
                operator = "="
                value = None
                if set_stmt.LOCAL_ID():
                    target = set_stmt.LOCAL_ID().getText().lstrip("@")
                elif set_stmt.id_():
                    target = self._source_text(set_stmt.id_()).strip("[]@")

                if set_stmt.assignment_operator():
                    operator = set_stmt.assignment_operator().getText()
                elif set_stmt.EQUAL():
                    operator = "="

                if set_stmt.expression():
                    expr_ctx = set_stmt.expression()
                    value = self._parse_expression_node(expr_ctx)

                attrs = {
                    "source_sql": sql,
                }
                if target is not None:
                    attrs["target"] = target
                    attrs["operator"] = operator
                    attrs["value"] = value

                return Statement(
                    statement_type=StatementKind.ASSIGNMENT,
                    attributes=attrs,
                    location=self._location(set_stmt),
                    original_sql=sql,
                    metadata={"source_dialect": "mssql"},
                )

            for method_name, kind in (
                ("execute_statement", StatementKind.CALL),
                ("cursor_statement", StatementKind.CURSOR),
                ("transaction_statement", StatementKind.TRANSACTION),
            ):
                method = getattr(other, method_name, None)
                context = method() if method else None
                if context:
                    sql = self._source_text(context)
                    if kind == StatementKind.CALL and sql.lstrip().upper().startswith(
                        ("EXECUTE IMMEDIATE", "PREPARE", "DEALLOCATE")
                    ):
                        kind = StatementKind.DYNAMIC_SQL
                    if kind == StatementKind.CALL and "SP_EXECUTESQL" in sql.upper():
                        kind = StatementKind.DYNAMIC_SQL
                    return Statement(
                        statement_type=kind,
                        attributes={"source_sql": sql},
                        location=self._location(context),
                        original_sql=sql,
                        metadata={"source_dialect": "mssql"},
                    )
            return self._unsupported(clause, "another_statement")

        control = self._find_outer_control(clause)
        if control is None:
            if clause.ddl_clause():
                source_sql = self._source_text(clause.ddl_clause())
                normalized = source_sql.lstrip().upper()
                if normalized.startswith(("CREATE TABLE #", "DROP TABLE #")):
                    return Statement(
                        statement_type=StatementKind.TEMPORARY_OBJECT,
                        attributes={"source_sql": source_sql},
                        location=self._location(clause),
                        original_sql=source_sql,
                        metadata={"source_dialect": "mssql"},
                    )
            return self._unsupported(clause, "sql_clauses")
        return self._build_control(control, procedure)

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
            condition = self._build_condition(node.search_condition())
            return Statement(
                statement_type=StatementKind.IF,
                attributes={
                    "condition": condition,
                },
                body=self._build_clauses(clauses[:1], procedure),
                else_body=self._build_clauses(clauses[1:], procedure),
                location=self._location(node),
                original_sql=self._source_text(node),
            )

        if isinstance(node, TSqlParser.While_statementContext):
            clause = node.sql_clauses()
            body = self._build_clauses([clause] if clause else [], procedure)
            if node.BREAK():
                body.append(Statement(statement_type=StatementKind.BREAK))
            if node.CONTINUE():
                body.append(Statement(statement_type=StatementKind.CONTINUE))
            condition = self._build_condition(node.search_condition())
            return Statement(
                statement_type=StatementKind.LOOP,
                attributes={
                    "loop_type": "WHILE",
                    "condition": condition,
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

        if isinstance(node, TSqlParser.Print_statementContext):
            source_sql = self._source_text(node).strip()
            expr_ctx = node.expression()
            if expr_ctx:
                raw_text = self._source_text(expr_ctx).strip()
            elif node.LOCAL_ID():
                tokens = node.LOCAL_ID()
                raw_text = (
                    tokens[0].getText()
                    if isinstance(tokens, list)
                    else node.LOCAL_ID(0).getText()
                )
            elif node.DOUBLE_QUOTE_ID():
                raw_text = node.DOUBLE_QUOTE_ID().getText()
            else:
                raw_text = re.sub(r"^(?i:PRINT)\s+", "", source_sql).rstrip(";").strip()

            expr_node = self._parse_simple_operand(raw_text)
            return Statement(
                statement_type=StatementKind.PRINT,
                attributes={
                    "expression": expr_node,
                    "source_sql": source_sql,
                },
                location=self._location(node),
                original_sql=source_sql,
                metadata={"source_dialect": "mssql"},
            )

        kind = StatementKind.EXCEPTION if isinstance(
            node,
            (TSqlParser.Throw_statementContext, TSqlParser.Raiseerror_statementContext),
        ) else StatementKind.OTHER
        return self._unsupported(node, type(node).__name__, kind=kind)

    def _build_dml(self, node) -> Statement:
        if node.select_statement_standalone():
            return self._select(node.select_statement_standalone())
        if node.update_statement():
            ctx = node.update_statement()
            table_raw = (
                self._source_text(ctx.ddl_object()).strip()
                if ctx.ddl_object()
                else self._source_text(ctx.rowset_function_limited()).strip()
            )
            table_name = table_raw.split(".")[-1].strip("[]") if table_raw else ""

            assignments = {}
            for item in ctx.update_elem():
                target = None
                if item.full_column_name():
                    target = self._source_text(item.full_column_name()).strip().strip("[]")
                elif item.LOCAL_ID():
                    target = item.LOCAL_ID().getText().lstrip("@")
                else:
                    text = self._source_text(item)
                    if "=" in text:
                        target = text.split("=", 1)[0].strip().strip("[]")

                if target:
                    if item.expression():
                        assignments[target] = self._parse_expression_node(item.expression())
                    else:
                        text = self._source_text(item)
                        if "=" in text:
                            val_str = text.split("=", 1)[1].strip()
                            assignments[target] = self._parse_expression_node(val_str)

            attrs = {
                "table": table_name,
                "set": assignments,
            }
            if ctx.search_condition():
                attrs["where"] = self._build_condition(ctx.search_condition())

            return Statement(
                statement_type=StatementKind.UPDATE,
                attributes=attrs,
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        if node.insert_statement():
            ctx = node.insert_statement()
            table_raw = (
                self._source_text(ctx.ddl_object()).strip()
                if ctx.ddl_object()
                else ""
            )
            table_name = table_raw.split(".")[-1].strip("[]") if table_raw else ""

            columns = []
            if ctx.insert_column_name_list():
                col_list_ctx = ctx.insert_column_name_list()
                if (
                    hasattr(col_list_ctx, "insert_column_id")
                    and col_list_ctx.insert_column_id()
                ):
                    columns = [
                        self._source_text(c).strip().strip("[]")
                        for c in col_list_ctx.insert_column_id()
                    ]
                else:
                    raw_cols = self._source_text(col_list_ctx).strip().strip("()")
                    columns = [
                        c.strip().strip("[]")
                        for c in raw_cols.split(",")
                        if c.strip()
                    ]

            values = []
            val_ctx = ctx.insert_statement_value()
            if val_ctx and val_ctx.table_value_constructor():
                tvc = val_ctx.table_value_constructor()
                expr_lists = tvc.expression_list_()
                if expr_lists:
                    row = expr_lists[0] if isinstance(expr_lists, list) else expr_lists
                    for expr in row.expression():
                        values.append(self._parse_expression_node(expr))

            attrs = {
                "table": table_name,
                "columns": columns,
                "values": values,
            }
            if columns and values and len(columns) != len(values):
                attrs["validation"] = {"column_value_mismatch": True}

            return Statement(
                statement_type=StatementKind.INSERT,
                attributes=attrs,
                location=self._location(ctx),
                original_sql=self._source_text(ctx),
            )
        if node.delete_statement():
            ctx = node.delete_statement()
            table_raw = ""
            from_ctx = ctx.delete_statement_from()
            if from_ctx:
                if from_ctx.ddl_object():
                    table_raw = self._source_text(from_ctx.ddl_object()).strip()
                elif from_ctx.LOCAL_ID():
                    table_raw = from_ctx.LOCAL_ID().getText().lstrip("@")
                else:
                    table_raw = self._source_text(from_ctx).strip()
            table_name = table_raw.split(".")[-1].strip("[]") if table_raw else ""

            attrs = {
                "table": table_name,
            }
            if ctx.search_condition():
                attrs["where"] = self._build_condition(ctx.search_condition())

            return Statement(
                statement_type=StatementKind.DELETE,
                attributes=attrs,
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

    def _select(self, ctx) -> Statement:
        query = ctx.select_statement().query_expression().query_specification()
        elements = query.columns.selectElement
        assignment_targets = [element.LOCAL_ID().getText() for element in elements if element.LOCAL_ID()]
        intent = SelectIntentAnalyzer.analyze(
            has_variable_assignment=bool(assignment_targets),
            has_into_table=bool(query.into),
        )
        select_context = ctx.select_statement()
        order_by = []
        if select_context.select_order_by_clause():
            order_clause = select_context.select_order_by_clause().order_by_clause()
            if order_clause:
                order_by = [self._source_text(item) for item in order_clause.order_bys]
        attrs = {
            "columns": [self._column_reference(element) for element in elements],
            "distinct": bool(
                query.allOrDistinct
                and query.allOrDistinct.text.upper() == "DISTINCT"
            ),
            "from": self._table_reference(query.from_) if query.from_ else None,
            "joins": [],
            "where": self._build_condition(query.where) if query.where else None,
            "group_by": [self._source_text(item) for item in query.groupBys],
            "having": self._source_text(query.having) if query.having else None,
            "order_by": order_by,
        }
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
        case_node = None
        if ctx.expression_elem():
            expression_elem = ctx.expression_elem()
            alias_context = expression_elem.as_column_alias()
            if alias_context:
                if hasattr(alias_context, "column_alias") and alias_context.column_alias():
                    alias = alias_context.column_alias().getText().strip("[]")
                else:
                    alias = re.sub(
                        r"^(?i:AS)\s+", "", self._source_text(alias_context)
                    ).strip().strip("[]")
            source = self._source_text(expression_elem.expressionAs).strip()
            case_ctx = self._find_first_node(
                expression_elem.expressionAs, TSqlParser.Case_expressionContext
            )
            if case_ctx:
                case_node = self._parse_case_expression(case_ctx)

        if case_node:
            from src.ir.serializer import to_dict
            res = to_dict(case_node)
            res["alias"] = alias
            return res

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
        source = self._source_text(ctx).strip()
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
        alias = match.group("alias")
        if second:
            schema, name = first, second.strip("[]")
        else:
            schema, name = None, first
        if alias:
            alias = alias.strip("[]")
        return {"kind": "TABLE", "name": name, "schema": schema, "alias": alias}

    def _build_clauses(self, clauses, procedure: Procedure) -> list[Statement]:
        if clauses is None:
            return []
        if not isinstance(clauses, (list, tuple)):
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
            type_context = (
                ctx.table_type_definition()
                or ctx.table_name()
                or ctx.xml_type_definition()
            )
            if type_context:
                declarations.append(
                    VariableDeclaration(
                        name=ctx.LOCAL_ID().getText().lstrip("@"),
                        data_type=self._source_text(type_context),
                        location=self._location(ctx),
                        original_sql=self._source_text(ctx),
                        metadata={"declaration_kind": "COMPLEX"},
                    )
                )
        return declarations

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
            TSqlParser.Print_statementContext,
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
    def _parse_simple_operand(cls, text: str) -> IRNode:
        text = text.strip()
        if not text:
            return RawExpression(source_text="")

        if text.startswith("@"):
            return VariableReference(name=text.lstrip("@"))

        if (text.startswith("'") and text.endswith("'")) or (
            text.startswith('"') and text.endswith('"')
        ):
            return Literal(value=text[1:-1], literal_type="STRING")

        if re.fullmatch(r"[-+]?\d+", text):
            return Literal(value=text, literal_type="INTEGER")

        if re.fullmatch(r"[-+]?\d*\.\d+", text):
            return Literal(value=text, literal_type="NUMERIC")

        if re.fullmatch(r"(?i:TRUE|FALSE)", text):
            return Literal(value=text.upper(), literal_type="BOOLEAN")

        if re.fullmatch(r"(?i:NULL)", text):
            return Literal(value="NULL", literal_type="NULL")

        identifier = r"(?:\[[^\]]+\]|[A-Za-z_][\w$]*)"
        match = re.fullmatch(
            rf"\s*(?:(?P<qualifier>{identifier})\s*\.\s*)?(?P<name>{identifier})\s*",
            text,
        )
        if match:
            qualifier = (
                match.group("qualifier").strip("[]")
                if match.group("qualifier")
                else None
            )
            name = match.group("name").strip("[]")
            return ColumnReference(name=name, qualifier=qualifier)

        return RawExpression(source_text=text)

    @staticmethod
    def _find_first_node(node, target_type):
        if isinstance(node, target_type):
            return node
        if hasattr(node, "getChildren"):
            for child in node.getChildren():
                found = MSSQLIRVisitor._find_first_node(child, target_type)
                if found is not None:
                    return found
        return None

    def _parse_expression_node(self, ctx) -> IRNode:
        if ctx is None:
            return RawExpression(source_text="")

        if isinstance(ctx, str):
            text = ctx.strip()
            arith_match = re.search(r"^(.*?)\s*([\+\-\*/%])\s*(.*)$", text)
            if arith_match:
                left_part = arith_match.group(1).strip()
                op = arith_match.group(2).strip()
                right_part = arith_match.group(3).strip()
                if left_part and right_part:
                    return BinaryExpression(
                        operator=op,
                        left=self._parse_simple_operand(left_part),
                        right=self._parse_simple_operand(right_part),
                        kind=ExpressionKind.BINARY,
                        original_sql=text,
                    )
            return self._parse_simple_operand(text)

        case_ctx = self._find_first_node(ctx, TSqlParser.Case_expressionContext)
        if case_ctx is not None:
            return self._parse_case_expression(case_ctx)

        if hasattr(ctx, "op") and ctx.op and hasattr(ctx, "expression"):
            exprs = ctx.expression()
            if len(exprs) == 2:
                op_text = ctx.op.text.strip()
                left_expr = self._parse_expression_node(exprs[0])
                right_expr = self._parse_expression_node(exprs[1])
                return BinaryExpression(
                    operator=op_text,
                    left=left_expr,
                    right=right_expr,
                    kind=ExpressionKind.BINARY,
                    location=self._location(ctx),
                    original_sql=self._source_text(ctx).strip(),
                )

        text = self._source_text(ctx).strip()
        arith_match = re.search(r"^(.*?)\s*([\+\-\*/%])\s*(.*)$", text)
        if arith_match:
            left_part = arith_match.group(1).strip()
            op = arith_match.group(2).strip()
            right_part = arith_match.group(3).strip()
            if left_part and right_part:
                return BinaryExpression(
                    operator=op,
                    left=self._parse_simple_operand(left_part),
                    right=self._parse_simple_operand(right_part),
                    kind=ExpressionKind.BINARY,
                    location=self._location(ctx),
                    original_sql=text,
                )

        return self._parse_simple_operand(text)

    def _parse_case_expression(self, case_ctx) -> CaseExpression:
        when_clauses = []
        operand = None
        if hasattr(case_ctx, "caseExpr") and case_ctx.caseExpr:
            operand = self._parse_expression_node(case_ctx.caseExpr)

        if (
            hasattr(case_ctx, "switch_search_condition_section")
            and case_ctx.switch_search_condition_section()
        ):
            for s in case_ctx.switch_search_condition_section():
                cond = self._build_condition(s.search_condition())
                then_val = self._parse_expression_node(s.expression())
                when_clauses.append(CaseWhenClause(condition=cond, then=then_val))

        if (
            hasattr(case_ctx, "switch_section")
            and case_ctx.switch_section()
        ):
            for s in case_ctx.switch_section():
                exprs = s.expression()
                when_val = (
                    self._parse_expression_node(exprs[0])
                    if len(exprs) > 0
                    else None
                )
                then_val = (
                    self._parse_expression_node(exprs[1])
                    if len(exprs) > 1
                    else None
                )
                if operand is not None:
                    cond = ComparisonExpression(
                        operator="=",
                        left=operand,
                        right=when_val,
                        source_text=f"{self._source_text(case_ctx.caseExpr)} = {self._source_text(exprs[0]) if len(exprs) > 0 else ''}",
                    )
                else:
                    cond = when_val
                when_clauses.append(CaseWhenClause(condition=cond, then=then_val))

        else_val = (
            self._parse_expression_node(case_ctx.elseExpr)
            if hasattr(case_ctx, "elseExpr") and case_ctx.elseExpr
            else None
        )

        source_sql = self._source_text(case_ctx).strip()
        return CaseExpression(
            operand=operand,
            when_clauses=when_clauses,
            else_clause=else_val,
            kind=ExpressionKind.CASE,
            location=self._location(case_ctx),
            original_sql=source_sql,
        )

    def _build_condition(self, ctx) -> IRNode | None:
        if ctx is None:
            return None

        source_text = self._source_text(ctx).strip()

        # Handle parentheses: (condition)
        if (
            hasattr(ctx, "search_condition")
            and ctx.search_condition()
            and len(ctx.search_condition()) == 1
            and not (hasattr(ctx, "NOT") and ctx.NOT())
        ):
            return self._build_condition(ctx.search_condition(0))

        # Handle NOT condition
        if hasattr(ctx, "NOT") and ctx.NOT() and ctx.search_condition(0):
            return UnaryExpression(
                operator="NOT",
                operand=self._build_condition(ctx.search_condition(0)),
                location=self._location(ctx),
                original_sql=source_text,
            )

        # Handle AND / OR binary conditions
        if hasattr(ctx, "search_condition") and len(ctx.search_condition()) >= 2:
            op = "AND" if (hasattr(ctx, "AND") and ctx.AND()) else "OR"
            return BinaryExpression(
                operator=op,
                left=self._build_condition(ctx.search_condition(0)),
                right=self._build_condition(ctx.search_condition(1)),
                location=self._location(ctx),
                original_sql=source_text,
            )

        # Handle predicate
        pred = (
            ctx.predicate()
            if hasattr(ctx, "predicate") and ctx.predicate()
            else None
        )
        if pred:
            if pred.comparison_operator() and len(pred.expression()) >= 2:
                op = self._source_text(pred.comparison_operator()).strip()
                left_text = self._source_text(pred.expression(0)).strip()
                right_text = self._source_text(pred.expression(1)).strip()
                return ComparisonExpression(
                    operator=op,
                    left=self._parse_simple_operand(left_text),
                    right=self._parse_simple_operand(right_text),
                    source_text=source_text,
                    location=self._location(pred),
                    original_sql=source_text,
                )

            if pred.IS() and pred.expression():
                null_part = self._source_text(pred.null_notnull()).strip().upper()
                op = "IS NOT NULL" if "NOT" in null_part else "IS NULL"
                left_text = self._source_text(pred.expression(0)).strip()
                return ComparisonExpression(
                    operator=op,
                    left=self._parse_simple_operand(left_text),
                    right=None,
                    source_text=source_text,
                    location=self._location(pred),
                    original_sql=source_text,
                )

        # Regex fallback for comparison operators: <=, >=, <>, !=, =, <, >
        comp_match = re.search(
            r"^(.*?)\s*(<=|>=|<>|!=|=|<|>)\s*(.*)$",
            source_text,
        )
        if comp_match:
            left_text = comp_match.group(1).strip()
            op = comp_match.group(2).strip()
            right_text = comp_match.group(3).strip()
            return ComparisonExpression(
                operator=op,
                left=self._parse_simple_operand(left_text),
                right=self._parse_simple_operand(right_text),
                source_text=source_text,
                location=self._location(ctx),
                original_sql=source_text,
            )

        return RawExpression(
            source_text=source_text,
            location=self._location(ctx),
            original_sql=source_text,
        )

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
