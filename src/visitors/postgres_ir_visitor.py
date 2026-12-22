"""Build common procedure IR from PostgreSQL ANTLR parse trees."""

from dataclasses import dataclass
import re

from src.generated.postgres.PostgreSQLParser import PostgreSQLParser as Grammar
from src.generated.postgres.PostgreSQLParserVisitor import PostgreSQLParserVisitor
from src.ir.enums import SelectIntent, StatementKind
from src.ir.nodes import SourceLocation
from src.ir.procedure import (
    CursorDeclaration,
    Procedure,
    ProcedureHeader,
    ProcedureParameter,
    VariableDeclaration,
)
from src.ir.statements import Statement, UnsupportedStatement


@dataclass(frozen=True)
class _Token:
    text: str
    start: int
    end: int
    kind: str

    @property
    def upper(self) -> str:
        return self.text.upper() if self.kind == "WORD" else self.text


class PostgreSQLIRVisitor(PostgreSQLParserVisitor):
    """Translate PostgreSQL procedure definitions and PL/pgSQL structure to IR."""

    def visitRoot(self, ctx: Grammar.RootContext) -> list[Procedure]:
        return [
            self._procedure(node)
            for node in self._walk(ctx)
            if isinstance(node, Grammar.CreatefunctionstmtContext)
            and node.PROCEDURE() is not None
        ]

    def _procedure(self, ctx: Grammar.CreatefunctionstmtContext) -> Procedure:
        schema, name = self._qualified_name(ctx.func_name().getText())
        options = ctx.createfunc_opt_list().createfunc_opt_item()
        language = None
        body_context = None
        option_text = []

        for option in options:
            option_text.append(self._source_text(option))
            if option.LANGUAGE() is not None:
                language_context = option.nonreservedword_or_sconst()
                language = self._plain_value(language_context.getText())
            if option.func_as() is not None and body_context is None:
                strings = option.func_as().sconst()
                if strings:
                    body_context = strings[0]

        body_source = self._routine_body(body_context) if body_context else None
        location = self._location(ctx)
        procedure = Procedure(
            header=ProcedureHeader(
                procedure_name=name,
                schema=schema,
                source_dialect="postgres",
                target_dialect="",
                procedure_type="PROCEDURE",
                location=location,
                original_sql=self._source_text(ctx),
                metadata={
                    "source_operation": (
                        "CREATE OR REPLACE" if ctx.or_replace_() else "CREATE"
                    ),
                    "language": language,
                    "options": option_text,
                },
            ),
            parameters=self._parameters(ctx),
            location=location,
            original_sql=self._source_text(ctx),
            metadata={
                "source_language": "POSTGRESQL",
                "routine_language": language,
                "routine_body": body_source,
            },
        )
        if body_source is None:
            procedure.body.append(
                self._unsupported_body(
                    "No supported AS routine body was found.",
                    language,
                    body_context,
                    location,
                )
            )
        elif language and language.casefold() not in {"plpgsql", "sql"}:
            procedure.body.append(
                self._unsupported_body(
                    f"Routine language {language!r} is not parsed by this visitor.",
                    language,
                    body_context,
                    location,
                    body_source,
                )
            )
        else:
            body_location = self._routine_body_location(body_context)
            self.source = body_source
            self.procedure = procedure
            self.base_location = body_location
            self.tokens = self._tokenize(body_source)
            self.index = 0
            procedure.body.extend(self._parse_body())
            if not procedure.body:
                procedure.body.append(
                    self._unsupported_body(
                        "The routine body did not contain any recognized statements.",
                        language,
                        body_context,
                        location,
                        body_source,
                    )
                )
        procedure.exception_handlers = self._collect_exception_handlers(procedure.body)
        procedure.metadata["source_function_calls"] = self._collect_function_calls(
            procedure.body
        )
        return procedure

    def _unsupported_body(
        self, reason, language, body_context, fallback_location, body_source=None
    ):
        return UnsupportedStatement(
            parser_rule="PostgreSQLRoutineBody",
            attributes={
                "source_sql": body_source or "",
                "language": language,
                "unsupported_reason": reason,
            },
            location=self._location(body_context) if body_context else fallback_location,
            original_sql=self._source_text(body_context) if body_context else None,
            metadata={
                "unsupported_reason": reason,
                "language": language,
                "source_dialect": "postgres",
            },
        )

    def _parameters(self, ctx: Grammar.CreatefunctionstmtContext):
        parameter_list = ctx.func_args_with_defaults().func_args_with_defaults_list()
        if parameter_list is None:
            return []

        parameters = []
        for index, argument in enumerate(parameter_list.func_arg_with_default(), start=1):
            arg = argument.func_arg()
            name_context = arg.param_name()
            arg_class = arg.arg_class()
            type_context = arg.func_type()
            name = self._plain_identifier(name_context.getText()) if name_context else f"arg_{index}"
            mode = self._parameter_mode(arg_class.getText() if arg_class else "IN")
            default_context = argument.a_expr()
            parameters.append(
                ProcedureParameter(
                    name=name,
                    data_type=self._source_text(type_context),
                    mode=mode,
                    default_value=self._source_text(default_context) if default_context else None,
                    location=self._location(argument),
                    original_sql=self._source_text(argument),
                    metadata={
                        "source_mode": arg_class.getText() if arg_class else "IN",
                        "source_name_missing": name_context is None,
                    },
                )
            )
        return parameters

    @staticmethod
    def _parameter_mode(value: str) -> str:
        normalized = value.upper()
        if normalized in {"IN", "OUT", "INOUT", "VARIADIC"}:
            return normalized
        if normalized.startswith("IN") and "OUT" in normalized:
            return "INOUT"
        return normalized

    @staticmethod
    def _qualified_name(value: str) -> tuple[str | None, str]:
        """Split a possibly quoted PostgreSQL routine name into schema/name."""
        parts = []
        start = 0
        quoted = False
        index = 0
        while index < len(value):
            char = value[index]
            if char == '"':
                if quoted and index + 1 < len(value) and value[index + 1] == '"':
                    index += 1
                else:
                    quoted = not quoted
            elif char == "." and not quoted:
                parts.append(value[start:index])
                start = index + 1
            index += 1
        parts.append(value[start:])
        decoded = [PostgreSQLIRVisitor._plain_identifier(part) for part in parts]
        return (".".join(decoded[:-1]) or None, decoded[-1])

    @staticmethod
    def _plain_identifier(value: str) -> str:
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            return value[1:-1].replace('""', '"')
        return value

    @staticmethod
    def _plain_value(value: str) -> str:
        value = value.strip()
        if value.startswith("'") and value.endswith("'"):
            return value[1:-1].replace("''", "'")
        return value

    @staticmethod
    def _routine_body(ctx) -> str:
        literal = ctx.anysconst()
        dollar_text = literal.DollarText()
        if dollar_text:
            return "".join(token.getText() for token in dollar_text)

        for terminal_name in (
            "StringConstant",
            "UnicodeEscapeStringConstant",
            "EscapeStringConstant",
        ):
            terminal = getattr(literal, terminal_name)()
            if terminal is None:
                continue
            raw = terminal.getText()
            if terminal_name == "StringConstant":
                raw = raw[1:-1]
            elif terminal_name == "UnicodeEscapeStringConstant":
                raw = raw[2:-1]
            elif terminal_name == "EscapeStringConstant":
                raw = raw[2:-1]
            return raw.replace("''", "'")
        return ""

    @staticmethod
    def _routine_body_location(ctx) -> SourceLocation | None:
        if ctx is None:
            return None
        literal = ctx.anysconst()
        dollar_open = literal.BeginDollarStringConstant()
        if dollar_open is not None:
            token = dollar_open.symbol
            return SourceLocation(
                line=token.line,
                column=token.column + len(token.text),
            )
        for name in (
            "StringConstant",
            "UnicodeEscapeStringConstant",
            "EscapeStringConstant",
        ):
            terminal = getattr(literal, name)()
            if terminal is not None:
                token = terminal.symbol
                prefix_length = 2 if name != "StringConstant" else 1
                return SourceLocation(
                    line=token.line,
                    column=token.column + prefix_length,
                )
        return PostgreSQLIRVisitor._location(ctx)

    @classmethod
    def _collect_exception_handlers(cls, statements):
        handlers = []
        for statement in statements:
            handlers.extend(statement.attributes.get("exception_handlers", []))
            if statement.statement_type == StatementKind.EXCEPTION and statement.attributes.get("handler_type"):
                handlers.append(statement)
            handlers.extend(cls._collect_exception_handlers(statement.body))
            handlers.extend(cls._collect_exception_handlers(statement.else_body))
        return handlers

    @classmethod
    def _collect_function_calls(cls, statements):
        try:
            import sqlglot
            from sqlglot import exp
        except ImportError:
            return []

        calls = []
        seen = set()
        for statement in cls._walk_statements(statements):
            attributes = statement.attributes
            candidates = [attributes.get("source_sql", "")]
            for key in ("condition", "expression", "value", "header"):
                value = attributes.get(key)
                if isinstance(value, str) and value.strip():
                    candidates.append(value)
            for source in candidates:
                if not source or not source.strip():
                    continue
                sql = source.strip().rstrip(";")
                open_for = re.match(
                    r'(?is)^\s*OPEN\s+(?:"(?:""|[^"])+"|[\w$]+)\s+FOR\s+(?P<query>[\s\S]+)$',
                    sql,
                )
                if open_for:
                    sql = open_for.group("query").strip()
                elif sql.upper().startswith("PERFORM "):
                    sql = "SELECT " + sql[8:]
                elif not re.match(
                    r"(?is)^\s*(SELECT|INSERT|UPDATE|DELETE|MERGE|WITH)\b", sql
                ):
                    sql = "SELECT " + sql
                try:
                    roots = sqlglot.parse(sql, read="postgres")
                except Exception:
                    continue
                for root in roots:
                    if root is None:
                        continue
                    for function in root.find_all(exp.Func):
                        # SQLGlot stores some PostgreSQL built-ins under an
                        # internal canonical name (for example, TO_CHAR as
                        # TIME_TO_STR). Serialize the node with the source
                        # dialect so mapping lookup sees the function spelling
                        # that appeared in PostgreSQL SQL.
                        rendered_function = function.sql(dialect="postgres")
                        source_name = re.match(
                            r'\s*(?:"((?:""|[^"])*)"|([A-Za-z_][A-Za-z0-9_$]*))\s*\(',
                            rendered_function,
                        )
                        name = (
                            source_name.group(1).replace('""', '"')
                            if source_name and source_name.group(1) is not None
                            else source_name.group(2)
                            if source_name
                            else (
                                function.name
                                if isinstance(function, exp.Anonymous)
                                else function.sql_name()
                            )
                        )
                        name = str(name or "").strip().upper()
                        if not name or name in seen:
                            continue
                        calls.append({
                            "name": name,
                            "kind": "FUNCTION_CALL",
                            "location": cls._location_text(statement.location),
                        })
                        seen.add(name)
        return calls

    @classmethod
    def _walk_statements(cls, statements):
        for statement in statements:
            yield statement
            yield from cls._walk_statements(statement.body)
            yield from cls._walk_statements(statement.else_body)
            for handler in statement.attributes.get("exception_handlers", []):
                yield handler
                yield from cls._walk_statements(handler.body)

    @staticmethod
    def _location_text(location) -> str:
        if location is None:
            return "unknown"
        return f"{location.line}:{location.column}"

    @staticmethod
    def _source_text(ctx) -> str:
        if ctx is None or ctx.start is None or ctx.stop is None:
            return ""
        input_stream = ctx.start.getInputStream()
        if input_stream is not None:
            return input_stream.getText(ctx.start.start, ctx.stop.stop)
        return ctx.parser.getTokenStream().getText(ctx.start, ctx.stop)

    @staticmethod
    def _location(ctx) -> SourceLocation | None:
        token = getattr(ctx, "start", None) if ctx is not None else None
        if token is None:
            return None
        return SourceLocation(line=token.line, column=token.column)

    @staticmethod
    def _walk(node):
        pending = [node]
        while pending:
            current = pending.pop()
            yield current
            if hasattr(current, "getChildCount"):
                pending.extend(
                    current.getChild(index)
                    for index in range(current.getChildCount() - 1, -1, -1)
                )

    _MULTI_OPERATORS = ("::", ":=", "=>", "<=", ">=", "<>", "!=", "||", "..")

    def _parse_body(self):
        if not self.tokens:
            return []
        statements = self._parse_sequence(set())
        if self.index < len(self.tokens):
            start = self.tokens[self.index].start
            statements.append(
                self._unsupported(
                    start,
                    len(self.source),
                    "Unparsed PL/pgSQL routine-body text remains.",
                    "routine_body_tail",
                )
            )
        return statements
    def _parse_sequence(self, stop_words: set[str]) -> list[Statement]:
        statements = []
        while self.index < len(self.tokens):
            if self._is_stop(stop_words):
                break
            before = self.index
            statement = self._parse_statement()
            if statement is not None:
                statements.append(statement)
            if self.index == before:
                token = self.tokens[self.index]
                self.index += 1
                statements.append(
                    self._unsupported(token.start, token.end, "Could not parse this PL/pgSQL token.", "token")
                )
        return statements

    def _parse_statement(self) -> Statement | None:
        word = self._word()
        if word in {"DECLARE", "BEGIN"}:
            return self._parse_block()
        if word == "IF":
            return self._parse_if()
        if word in {"WHILE", "FOR", "FOREACH", "LOOP"}:
            return self._parse_loop()
        if word == "CASE":
            return self._parse_case()
        return self._parse_simple_statement()

    def _parse_block(self) -> Statement:
        start_index = self.index
        declarations = []
        if self._word() == "DECLARE":
            self.index += 1
            while self.index < len(self.tokens) and self._word() != "BEGIN":
                start = self.index
                declaration_text = self._read_statement_text()
                if not declaration_text:
                    break
                declaration = self._declaration(declaration_text, start)
                declarations.append(declaration)
                self.procedure.declarations.append(declaration)

        if self._word() != "BEGIN":
            start = self.tokens[start_index].start
            end = self.tokens[self.index - 1].end if self.index else len(self.source)
            return self._unsupported(start, end, "Block is missing BEGIN.", "block")

        self.index += 1
        body = self._parse_sequence({"EXCEPTION", "END"})
        exception_handlers = []
        if self._word() == "EXCEPTION":
            exception_start = self.tokens[self.index].start
            self.index += 1
            while self._word() == "WHEN":
                handler_start = self.index
                self.index += 1
                condition = self._read_until_word({"THEN"})
                if self._word() == "THEN":
                    self.index += 1
                handler_body = self._parse_sequence({"WHEN", "END"})
                exception_handlers.append(
                    Statement(
                        statement_type=StatementKind.EXCEPTION,
                        attributes={
                            "handler_type": "PG_EXCEPTION",
                            "condition": condition.strip(),
                            "catch_body": handler_body,
                        },
                        body=handler_body,
                        location=self._body_location(self.tokens[handler_start].start),
                        original_sql=self._span(handler_start, self.index),
                        metadata={"source_dialect": "postgres"},
                    )
                )
            if not exception_handlers:
                exception_handlers.append(
                    self._unsupported(
                        exception_start,
                        self.tokens[self.index - 1].end,
                        "Could not parse PostgreSQL EXCEPTION handlers.",
                        "exception_clause",
                    )
                )

        if self._word() == "END":
            self.index += 1
            if self._word() and self._word() not in {"IF", "LOOP", "CASE"}:
                self.index += 1  # Optional block label.
            self._consume(";")

        start = self.tokens[start_index].start
        end = self.tokens[self.index - 1].end if self.index else start
        if declarations:
            declaration_source = "\n".join(
                item.original_sql or "" for item in declarations
            )
            body.insert(
                0,
                Statement(
                    statement_type=StatementKind.DECLARE,
                    attributes={"declarations": declarations},
                    location=declarations[0].location,
                    original_sql=declaration_source,
                    metadata={"source_dialect": "postgres"},
                ),
            )
        for handler in exception_handlers:
            handler.attributes.setdefault("block_location", self._body_location(start))
        return Statement(
            statement_type=StatementKind.BLOCK,
            attributes={
                "declarations": declarations,
                "exception_handlers": exception_handlers,
                "has_exception_handler": bool(exception_handlers),
            },
            body=body,
            location=self._body_location(start),
            original_sql=self.source[start:end],
            metadata={"source_dialect": "postgres"},
        )

    def _parse_if(self, elsif: bool = False) -> Statement:
        start_index = self.index
        start = self.tokens[self.index].start
        self.index += 1  # IF or ELSIF
        condition = self._read_until_word({"THEN"})
        if self._word() == "THEN":
            self.index += 1
        body = self._parse_sequence({"ELSIF", "ELSE", "END"})
        else_body = []
        if self._word() == "ELSIF":
            else_body.append(self._parse_if(elsif=True))
        elif self._word() == "ELSE":
            self.index += 1
            else_body = self._parse_sequence({"END"})
        if self._word() == "END":
            self.index += 1
            if self._word() == "IF":
                self.index += 1
            self._consume(";")
        end = self.tokens[self.index - 1].end
        return Statement(
            statement_type=StatementKind.IF,
            attributes={
                "condition": condition.strip(),
                "condition_expression": self._raw_expression(condition.strip(), start),
                "branch_type": "ELSIF" if elsif else "IF",
            },
            body=body,
            else_body=else_body,
            location=self._body_location(start),
            original_sql=self.source[start:end],
            metadata={"source_dialect": "postgres"},
        )

    def _parse_loop(self) -> Statement:
        start_index = self.index
        start = self.tokens[self.index].start
        loop_type = self._word()
        self.index += 1
        if loop_type == "LOOP":
            header = ""
        else:
            header = self._read_until_word({"LOOP"})
        if self._word() == "LOOP":
            self.index += 1
        body = self._parse_sequence({"END"})
        if self._word() == "END":
            self.index += 1
            if self._word() == "LOOP":
                self.index += 1
            if self._word() and self._word() != ";":
                self.index += 1  # Optional loop label.
            self._consume(";")
        end = self.tokens[self.index - 1].end
        attrs = {"loop_type": loop_type, "header": header.strip()}
        if loop_type == "WHILE":
            attrs["condition"] = header.strip()
            attrs["condition_expression"] = self._raw_expression(header.strip(), start)
        elif loop_type == "FOR":
            attrs["iterator"] = header.strip()
        return Statement(
            statement_type=StatementKind.LOOP,
            attributes=attrs,
            body=body,
            location=self._body_location(start),
            original_sql=self.source[start:end],
            metadata={"source_dialect": "postgres"},
        )

    def _parse_case(self) -> Statement:
        start = self.tokens[self.index].start
        start_index = self.index
        depth = 0
        while self.index < len(self.tokens):
            word = self._word()
            if word == "CASE":
                depth += 1
            elif word == "END":
                depth -= 1
                self.index += 1
                if depth == 0:
                    if self._word() == "CASE":
                        self.index += 1
                    self._consume(";")
                    break
                continue
            self.index += 1
        end = self.tokens[self.index - 1].end
        return self._unsupported(
            start,
            end,
            "PL/pgSQL CASE statements require manual conversion review.",
            "case_statement",
            source_sql=self.source[start:end],
        )

    def _parse_simple_statement(self) -> Statement | None:
        start_index = self.index
        start = self.tokens[self.index].start
        sql = self._read_statement_text().strip()
        if not sql:
            return None
        upper = sql.lstrip().upper()
        first = upper.split(None, 1)[0].rstrip(";")
        location = self._body_location(start)
        common = {
            "attributes": {"source_sql": sql},
            "location": location,
            "original_sql": sql,
            "metadata": {"source_dialect": "postgres"},
        }

        if first in {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE", "WITH"}:
            kind = self._dml_kind(sql)
            if kind is None:
                return self._unsupported(
                    start, start + len(sql), "Could not identify the SQL statement type.", "sql_statement", source_sql=sql
                )
            intent = SelectIntent.RESULT_SET.value if kind == StatementKind.SELECT else None
            return Statement(statement_type=kind, intent=intent, **common)

        if first == "PERFORM":
            common["attributes"] = {
                "source_sql": sql,
                "expression": re.sub(r"(?is)^PERFORM\s+", "", sql).rstrip(";"),
            }
            return Statement(
                statement_type=StatementKind.SELECT,
                intent="DISCARD_RESULT",
                **common,
            )

        if first == "CALL":
            return Statement(statement_type=StatementKind.CALL, **common)
        if first == "EXECUTE":
            return Statement(statement_type=StatementKind.DYNAMIC_SQL, **common)
        if first == "RETURN":
            value = re.sub(r"(?is)^RETURN\s*", "", sql).rstrip(";").strip()
            return Statement(
                statement_type=StatementKind.RETURN,
                attributes={
                    "source_sql": sql,
                    "value": value or None,
                    "return_kind": "NEXT" if value.upper().startswith("NEXT ") else (
                        "QUERY" if value.upper().startswith("QUERY ") else "RETURN"
                    ),
                },
                location=location,
                original_sql=sql,
                metadata={"source_dialect": "postgres"},
            )
        if first == "RAISE":
            level_match = re.match(r"(?is)^RAISE\s+(DEBUG|LOG|INFO|NOTICE|WARNING|EXCEPTION)\b", sql)
            level = level_match.group(1).upper() if level_match else "EXCEPTION"
            kind = StatementKind.OUTPUT if level in {"DEBUG", "LOG", "INFO", "NOTICE", "WARNING"} else StatementKind.EXCEPTION
            return Statement(
                statement_type=kind,
                attributes={"source_sql": sql, "raise_level": level, "message": sql},
                location=location,
                original_sql=sql,
                metadata={"source_dialect": "postgres"},
            )
        if first in {"EXIT", "CONTINUE"}:
            condition = re.match(rf"(?is)^{first}\s+WHEN\s+(.+)$", sql)
            return Statement(
                statement_type=StatementKind.BREAK if first == "EXIT" else StatementKind.CONTINUE,
                attributes={"source_sql": sql, "condition": condition.group(1) if condition else None},
                location=location,
                original_sql=sql,
                metadata={"source_dialect": "postgres"},
            )
        if first in {"OPEN", "FETCH", "CLOSE"}:
            return Statement(statement_type=StatementKind.CURSOR, **common)
        if first in {"COMMIT", "ROLLBACK", "START", "SAVEPOINT", "RELEASE"}:
            return Statement(statement_type=StatementKind.TRANSACTION, **common)
        if first == "NULL":
            return Statement(statement_type=StatementKind.OTHER, **common)

        assignment = re.match(r"(?is)^(?P<target>[\w.$\"]+)\s*(?P<op>:=|=)\s*(?P<value>.+)$", sql.rstrip(";"))
        if assignment:
            return Statement(
                statement_type=StatementKind.ASSIGNMENT,
                attributes={
                    "source_sql": sql,
                    "target": assignment.group("target"),
                    "operator": assignment.group("op"),
                    "expression": assignment.group("value").strip(),
                },
                location=location,
                original_sql=sql,
                metadata={"source_dialect": "postgres"},
            )

        return self._unsupported(
            start,
            self.tokens[self.index - 1].end,
            "PL/pgSQL statement is not mapped yet.",
            f"{first.lower()}_statement",
            source_sql=sql,
        )

    def _declaration(self, text: str, start_index: int):
        start = self.tokens[start_index].start
        location = self._body_location(start)
        cursor = re.match(
            r'(?is)^\s*(?P<name>(?:"(?:""|[^"])+"|[\w$]+))\s+(?:(?P<scroll>SCROLL|NO\s+SCROLL)\s+)?CURSOR\s+(?:WITH\s+HOLD\s+)?(?:FOR|IS)\s+(?P<query>.+?)\s*;?\s*$',
            text,
        )
        if cursor:
            declaration = CursorDeclaration(
                name=self._unquote_identifier(cursor.group("name")),
                query=cursor.group("query").strip(),
                options=[cursor.group("scroll")] if cursor.group("scroll") else [],
                location=location,
                original_sql=text,
                metadata={"source_dialect": "postgres"},
            )
            return declaration

        match = re.match(
            r'(?is)^\s*(?P<name>(?:"(?:""|[^"])+"|[\w$]+))\s+(?P<rest>.+?)\s*;?\s*$',
            text,
        )
        if not match:
            return VariableDeclaration(
                name=f"unsupported_declaration_{len(self.procedure.declarations) + 1}",
                data_type="unknown",
                location=location,
                original_sql=text,
                metadata={"source_dialect": "postgres", "unsupported": True},
            )

        name = self._unquote_identifier(match.group("name"))
        rest = match.group("rest").strip()
        constant = bool(re.match(r"(?is)^CONSTANT\b", rest))
        rest = re.sub(r"(?is)^CONSTANT\s+", "", rest)
        initializer = None
        split = self._find_initializer(rest)
        if split is not None:
            type_end, value_start, operator = split
            initializer = rest[value_start:].strip()
            rest = rest[:type_end].strip()
        rest = re.sub(r"(?is)\s+NOT\s+NULL\s*$", "", rest).strip()
        declaration = VariableDeclaration(
            name=name,
            data_type=rest or "unknown",
            initial_value=initializer,
            location=location,
            original_sql=text,
            metadata={
                "source_dialect": "postgres",
                "constant": constant,
                "not_null": bool(re.search(r"(?is)\bNOT\s+NULL\b", match.group("rest"))),
            },
        )
        return declaration

    def _read_statement_text(self) -> str:
        start_index = self.index
        depth = 0
        while self.index < len(self.tokens):
            token = self.tokens[self.index]
            if token.text == "(":
                depth += 1
            elif token.text == ")":
                depth = max(0, depth - 1)
            elif token.text == ";" and depth == 0:
                self.index += 1
                break
            self.index += 1
        return self._span(start_index, self.index).strip()

    def _read_until_word(self, targets: set[str]) -> str:
        start_index = self.index
        parens = 0
        case_depth = 0
        while self.index < len(self.tokens):
            token = self.tokens[self.index]
            word = token.upper
            if token.text == "(":
                parens += 1
            elif token.text == ")":
                parens = max(0, parens - 1)
            elif token.kind == "WORD":
                if word == "CASE":
                    case_depth += 1
                elif word == "END" and case_depth:
                    case_depth -= 1
                elif parens == 0 and case_depth == 0 and word in targets:
                    break
            self.index += 1
        return self._span(start_index, self.index).strip()

    def _is_stop(self, stop_words: set[str]) -> bool:
        return self._word() in stop_words

    def _word(self) -> str | None:
        if self.index >= len(self.tokens):
            return None
        token = self.tokens[self.index]
        return token.upper if token.kind == "WORD" else None

    def _consume(self, value: str) -> bool:
        if self.index < len(self.tokens) and self.tokens[self.index].upper == value:
            self.index += 1
            return True
        return False

    def _span(self, start_index: int, end_index: int) -> str:
        if start_index >= end_index or start_index >= len(self.tokens):
            return ""
        start = self.tokens[start_index].start
        end = self.tokens[min(end_index, len(self.tokens)) - 1].end
        return self.source[start:end]

    def _body_location(self, offset: int) -> SourceLocation:
        prefix = self.source[:offset]
        line_count = prefix.count("\n")
        if line_count:
            column = len(prefix.rsplit("\n", 1)[-1])
            line = (self.base_location.line or 1) + line_count
        else:
            column = (self.base_location.column or 0) + offset
            line = self.base_location.line or 1
        return SourceLocation(line=line, column=column)

    def _raw_expression(self, text: str, offset: int):
        from src.ir.expressions import RawExpression

        return RawExpression(
            source_text=text,
            location=self._body_location(offset),
            original_sql=text,
            metadata={"source_dialect": "postgres", "expression_unclassified": True},
        )

    def _unsupported(self, start, end, reason, parser_rule, source_sql=None):
        sql = source_sql if source_sql is not None else self.source[start:end]
        return UnsupportedStatement(
            parser_rule=parser_rule,
            attributes={"source_sql": sql, "unsupported_reason": reason},
            location=self._body_location(start),
            original_sql=sql,
            metadata={"source_dialect": "postgres", "unsupported": True},
        )

    @staticmethod
    def _dml_kind(sql: str):
        first = sql.lstrip().split(None, 1)[0].upper()
        if first == "WITH":
            try:
                import sqlglot
                from sqlglot import exp

                statement = sqlglot.parse_one(sql, read="postgres")
                if isinstance(statement, exp.Insert):
                    return StatementKind.INSERT
                if isinstance(statement, exp.Update):
                    return StatementKind.UPDATE
                if isinstance(statement, exp.Delete):
                    return StatementKind.DELETE
                if isinstance(statement, exp.Merge):
                    return StatementKind.MERGE
            except Exception:
                return None
            return StatementKind.SELECT
        return {
            "SELECT": StatementKind.SELECT,
            "INSERT": StatementKind.INSERT,
            "UPDATE": StatementKind.UPDATE,
            "DELETE": StatementKind.DELETE,
            "MERGE": StatementKind.MERGE,
        }.get(first)

    @staticmethod
    def _find_initializer(text: str):
        tokens = PostgreSQLIRVisitor._tokenize(text)
        for token in tokens:
            if token.text == ":=":
                return token.start, token.end, ":="
            if token.kind == "WORD" and token.upper == "DEFAULT":
                return token.start, token.end, "DEFAULT"
        return None

    @staticmethod
    def _unquote_identifier(value: str) -> str:
        if value.startswith('"') and value.endswith('"'):
            return value[1:-1].replace('""', '"')
        return value

    @classmethod
    def _tokenize(cls, source: str) -> list[_Token]:
        tokens = []
        index = 0
        size = len(source)
        while index < size:
            char = source[index]
            if char.isspace():
                index += 1
                continue
            if source.startswith("--", index):
                newline = source.find("\n", index + 2)
                index = size if newline < 0 else newline + 1
                continue
            if source.startswith("/*", index):
                index = cls._block_comment_end(source, index)
                continue
            if char in "'\"":
                end = cls._quoted_end(source, index, char)
                tokens.append(_Token(source[index:end], index, end, "STRING" if char == "'" else "IDENT"))
                index = end
                continue
            if char == "$":
                delimiter = re.match(r"\$[A-Za-z_][A-Za-z_0-9]*\$|\$\$", source[index:])
                if delimiter:
                    marker = delimiter.group(0)
                    close = source.find(marker, index + len(marker))
                    end = size if close < 0 else close + len(marker)
                    tokens.append(_Token(source[index:end], index, end, "STRING"))
                    index = end
                    continue
            if char.isalpha() or char == "_":
                end = index + 1
                while end < size and (source[end].isalnum() or source[end] in "_$"):
                    end += 1
                tokens.append(_Token(source[index:end], index, end, "WORD"))
                index = end
                continue
            operator = next(
                (item for item in cls._MULTI_OPERATORS if source.startswith(item, index)),
                None,
            )
            if operator:
                end = index + len(operator)
                tokens.append(_Token(operator, index, end, "SYMBOL"))
                index = end
                continue
            tokens.append(_Token(char, index, index + 1, "SYMBOL"))
            index += 1
        return tokens

    @staticmethod
    def _quoted_end(source: str, start: int, quote: str) -> int:
        index = start + 1
        while index < len(source):
            if source[index] == quote:
                if index + 1 < len(source) and source[index + 1] == quote:
                    index += 2
                    continue
                return index + 1
            if quote == "'" and source[index] == "\\":
                index += 2
            else:
                index += 1
        return len(source)

    @staticmethod
    def _block_comment_end(source: str, start: int) -> int:
        depth = 1
        index = start + 2
        while index < len(source) and depth:
            if source.startswith("/*", index):
                depth += 1
                index += 2
            elif source.startswith("*/", index):
                depth -= 1
                index += 2
            else:
                index += 1
        return index
