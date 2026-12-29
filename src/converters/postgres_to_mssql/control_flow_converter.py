"""Convert PL/pgSQL control flow (IF, CASE, LOOP, FOR, EXCEPTION) to MSSQL T-SQL IR."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Callable

import sqlglot
from sqlglot import exp

from src.converters.postgres_to_mssql.dynamic_sql import split_sql_commas
from src.ir.enums import StatementKind
from src.ir.expressions import RawExpression
from src.ir.procedure import CursorDeclaration, VariableDeclaration
from src.ir.statements import Statement, UnsupportedStatement


class PostgreSQLControlFlowConverter:
    """Translate PL/pgSQL control-flow and exception-handling IR into T-SQL IR."""

    def __init__(
        self,
        *,
        variable_names: dict[str, str],
        variable_types: dict[str, str],
        generated_declarations: list,
        translate_expression: Callable[[str], str],
        translate_sql: Callable[[str, str], str | None],
        convert_statement_fn: Callable[[Statement, bool, str], Statement],
        mapping_rules: dict[str, dict[str, dict]] | None = None,
        integer_data_type: str | None = None,
    ):
        self.variable_names = variable_names
        self.variable_types = variable_types
        self.generated_declarations = generated_declarations
        self.translate_expression = translate_expression
        self.translate_sql = translate_sql
        self.convert_statement_fn = convert_statement_fn
        self.mapping_rules = mapping_rules or {}
        self.integer_data_type = integer_data_type
        self._cursor_counter = 0

    @staticmethod
    def mapping_lookup_keys(statements: list[Statement]) -> set[str]:
        """Return database mapping keys required by control-flow nodes."""
        keys: set[str] = {
            "FOUND_AFTER_DML",
            "NOT_FOUND_AFTER_DML",
            "FOUND_AFTER_CURSOR",
            "NOT_FOUND_AFTER_CURSOR",
            "FETCH_STATUS_SUCCESS",
        }
        pending = list(statements)
        while pending:
            statement = pending.pop()
            if statement.statement_type == StatementKind.EXCEPTION:
                condition = str(statement.attributes.get("condition") or "")
                for part in re.split(r"(?i)\bOR\b", condition):
                    part = part.strip()
                    sqlstate = re.fullmatch(r"(?is)SQLSTATE\s+'([^']+)'", part)
                    if sqlstate:
                        keys.add(sqlstate.group(1).strip().upper())
                    elif part:
                        keys.add(part.upper())
            handlers = statement.attributes.get("exception_handlers", [])
            if isinstance(handlers, list):
                pending.extend(item for item in handlers if isinstance(item, Statement))
            catch_body = statement.attributes.get("catch_body", [])
            if isinstance(catch_body, list):
                pending.extend(item for item in catch_body if isinstance(item, Statement))
            pending.extend(statement.body)
            pending.extend(statement.else_body)
        return keys

    @staticmethod
    def contains_numeric_for(statements: list[Statement]) -> bool:
        pending = list(statements)
        while pending:
            statement = pending.pop()
            if (
                statement.statement_type == StatementKind.LOOP
                and str(statement.attributes.get("loop_type", "")).upper() == "FOR"
                and re.search(
                    r"\.\.",
                    str(statement.attributes.get("header") or statement.attributes.get("iterator") or ""),
                )
            ):
                return True
            pending.extend(statement.body)
            pending.extend(statement.else_body)
            for attr_name in ("exception_handlers", "catch_body"):
                nested = statement.attributes.get(attr_name, [])
                if isinstance(nested, list):
                    pending.extend(item for item in nested if isinstance(item, Statement))
        return False

    def convert_condition_with_found(
        self,
        condition: str,
        last_found_source: str,
        warnings: list[dict[str, str]],
        location,
    ) -> str:
        """Replace PL/pgSQL `FOUND` / `NOT FOUND` references and translate expression to T-SQL."""
        source = "CURSOR" if last_found_source == "CURSOR" else "DML"
        found_expr = self._control_expression(f"FOUND_AFTER_{source}")
        not_found_expr = self._control_expression(f"NOT_FOUND_AFTER_{source}")
        if found_expr is None or not_found_expr is None:
            warnings.append({
                "code": "POSTGRES_FOUND_MAPPING_REQUIRES_REVIEW",
                "message": "Database mappings for PL/pgSQL FOUND/NOT FOUND are missing.",
                "location": f"{location.line}:{location.column}" if location else "unknown",
            })
            return self.translate_expression(condition)
        # Replace NOT FOUND first, then bare FOUND outside string literals.
        rewritten = self._replace_found_keywords(condition, found_expr, not_found_expr)
        return self.translate_expression(rewritten)

    def _control_expression(self, mapping_key: str) -> str | None:
        mapping = self.mapping_rules.get("CONTROL_FLOW", {}).get(mapping_key, {})
        metadata = mapping.get("metadata", {}) if isinstance(mapping, dict) else {}
        expression = metadata.get("tsql_expression") if isinstance(metadata, dict) else None
        return str(expression).strip() if expression else None

    @staticmethod
    def _replace_found_keywords(sql: str, found_expr: str, not_found_expr: str) -> str:
        result: list[str] = []
        index = 0
        size = len(sql)
        while index < size:
            if sql[index] in {"'", '"'}:
                quote = sql[index]
                start = index
                index += 1
                while index < size:
                    if sql[index] == quote:
                        if index + 1 < size and sql[index + 1] == quote:
                            index += 2
                            continue
                        index += 1
                        break
                    index += 1
                result.append(sql[start:index])
                continue
            nf_match = re.match(r"\bNOT\s+FOUND\b", sql[index:], re.IGNORECASE)
            if nf_match and (index == 0 or not (sql[index - 1].isalnum() or sql[index - 1] == "_")):
                result.append(not_found_expr)
                index += nf_match.end()
                continue
            f_match = re.match(r"\bFOUND\b", sql[index:], re.IGNORECASE)
            if f_match and (index == 0 or not (sql[index - 1].isalnum() or sql[index - 1] == "_")):
                result.append(found_expr)
                index += f_match.end()
                continue
            result.append(sql[index])
            index += 1
        return "".join(result)

    def convert_case_statement(
        self,
        statement: UnsupportedStatement,
        inside_exception_handler: bool,
        last_found_source: str,
        warnings: list[dict[str, str]],
    ) -> Statement | None:
        """Convert PL/pgSQL procedural `CASE ... WHEN ... THEN ... END CASE;` into `IF/ELSE IF/ELSE`."""
        source_sql = str(
            statement.original_sql or statement.attributes.get("source_sql") or ""
        ).strip()
        if not re.match(r"(?is)^CASE\b", source_sql):
            return None

        parsed = self._parse_procedural_case(source_sql)
        if parsed is None:
            return None

        selector, branches, else_sql_statements = parsed
        if not branches:
            return None

        # Build nested IF/ELSE IF/ELSE chain from bottom up.
        else_body: list[Statement] = [
            self.convert_statement_fn(stmt, inside_exception_handler, last_found_source)
            for stmt in self._parse_substatements(else_sql_statements, statement.location)
        ]

        current_if: Statement | None = None
        for index in range(len(branches) - 1, -1, -1):
            when_expr, body_sql = branches[index]
            if selector is not None:
                values = split_sql_commas(when_expr)
                if len(values) == 1:
                    raw_cond = f"({selector}) = ({values[0]})"
                else:
                    raw_cond = f"({selector}) IN ({', '.join(values)})"
            else:
                raw_cond = when_expr
            tsql_cond = self.convert_condition_with_found(
                raw_cond, last_found_source, warnings, statement.location
            )
            branch_body = [
                self.convert_statement_fn(stmt, inside_exception_handler, last_found_source)
                for stmt in self._parse_substatements(body_sql, statement.location)
            ]
            current_if = Statement(
                statement_type=StatementKind.IF,
                attributes={
                    "condition": tsql_cond,
                    "branch_type": "IF" if index == 0 else "ELSIF",
                },
                body=branch_body,
                else_body=[current_if] if current_if is not None else else_body,
                location=statement.location,
                original_sql=statement.original_sql,
                metadata={"source_dialect": "postgres", "converted_from": "CASE"},
            )
            else_body = []
        return current_if

    @staticmethod
    def _parse_substatements(sql_text: str, location) -> list[Statement]:
        if not sql_text or not sql_text.strip():
            return []
        from src.visitors.postgres_ir_visitor import PostgreSQLIRVisitor

        visitor = PostgreSQLIRVisitor()
        visitor.source = sql_text
        visitor.base_location = location
        visitor.tokens = visitor._tokenize(sql_text)
        visitor.index = 0
        from src.ir.procedure import Procedure
        visitor.procedure = Procedure()
        return visitor._parse_sequence(set())

    @staticmethod
    def _parse_procedural_case(
        source_sql: str,
    ) -> tuple[str | None, list[tuple[str, str]], str] | None:
        text = source_sql.strip().rstrip(";").strip()
        text = re.sub(r"(?is)^CASE\b", "", text, count=1).strip()
        text = re.sub(r"(?is)\bEND\s+CASE\s*$", "", text).strip()

        from src.visitors.postgres_ir_visitor import PostgreSQLIRVisitor

        tokens = PostgreSQLIRVisitor._tokenize(text)
        if not tokens:
            return None

        # Find top-level WHEN / THEN / ELSE positions (respecting nested CASE/IF/LOOP/parens).
        idx = 0
        depth = 0
        nesting = 0
        when_positions: list[int] = []
        else_pos: int | None = None
        while idx < len(tokens):
            tok = tokens[idx]
            if tok.text == "(":
                depth += 1
            elif tok.text == ")":
                depth = max(0, depth - 1)
            elif tok.kind == "WORD" and depth == 0:
                word = tok.upper
                if word in {"CASE", "IF", "LOOP"}:
                    nesting += 1
                elif word == "END":
                    nesting = max(0, nesting - 1)
                    if idx + 1 < len(tokens) and tokens[idx + 1].upper in {"CASE", "IF", "LOOP"}:
                        idx += 1
                elif nesting == 0:
                    if word == "WHEN":
                        when_positions.append(idx)
                    elif word == "ELSE" and else_pos is None:
                        else_pos = idx
            idx += 1

        if not when_positions:
            return None

        selector = None
        if when_positions[0] > 0:
            selector = text[tokens[0].start:tokens[when_positions[0] - 1].end].strip() or None

        branches: list[tuple[str, str]] = []
        for i, w_idx in enumerate(when_positions):
            # Find matching THEN at nesting == 0 and depth == 0.
            t_idx = w_idx + 1
            d = 0
            n = 0
            then_idx = None
            limit_idx = when_positions[i + 1] if i + 1 < len(when_positions) else (else_pos if else_pos is not None else len(tokens))
            while t_idx < limit_idx:
                tok = tokens[t_idx]
                if tok.text == "(":
                    d += 1
                elif tok.text == ")":
                    d = max(0, d - 1)
                elif tok.kind == "WORD" and d == 0:
                    if tok.upper in {"CASE", "IF", "LOOP"}:
                        n += 1
                    elif tok.upper == "END":
                        n = max(0, n - 1)
                    elif n == 0 and tok.upper == "THEN":
                        then_idx = t_idx
                        break
                t_idx += 1
            if then_idx is None:
                return None
            when_expr = text[tokens[w_idx + 1].start:tokens[then_idx - 1].end].strip()
            body_start = tokens[then_idx + 1].start if then_idx + 1 < limit_idx else len(text)
            body_end = tokens[limit_idx - 1].end if limit_idx > then_idx + 1 else body_start
            branches.append((when_expr, text[body_start:body_end].strip()))

        else_sql = ""
        if else_pos is not None and else_pos + 1 < len(tokens):
            else_sql = text[tokens[else_pos + 1].start:].strip()
        return selector, branches, else_sql

    def convert_for_loop(
        self,
        statement: Statement,
        inside_exception_handler: bool,
        last_found_source: str,
        warnings: list[dict[str, str]],
    ) -> list[Statement] | None:
        """Convert PL/pgSQL `FOR` loops (numeric range or query/cursor) into T-SQL `WHILE` loops."""
        header = str(statement.attributes.get("header") or statement.attributes.get("iterator") or "").strip()
        if not header:
            return None

        # 1. Numeric range FOR loop: `var IN [REVERSE] lower..upper [BY step]`
        numeric_match = re.fullmatch(
            r'(?is)(?P<var>(?:"(?:""|[^"])+"|[\w$]+))\s+IN\s+'
            r'(?P<reverse>REVERSE\s+)?'
            r'(?P<lower>.+?)\.\.(?P<upper>.+?)'
            r'(?:\s+BY\s+(?P<step>.+))?',
            header,
        )
        if numeric_match:
            if not self.integer_data_type:
                warnings.append({
                    "code": "POSTGRES_LOOP_REQUIRES_REVIEW",
                    "message": "No database mapping is available for the implicit INTEGER loop variable.",
                    "location": f"{statement.location.line}:{statement.location.column}" if statement.location else "unknown",
                })
                return None
            return self._convert_numeric_for_loop(
                statement,
                var_raw=numeric_match.group("var"),
                reverse=bool(numeric_match.group("reverse")),
                lower_raw=numeric_match.group("lower").strip(),
                upper_raw=numeric_match.group("upper").strip(),
                step_raw=numeric_match.group("step").strip() if numeric_match.group("step") else "1",
                inside_exception_handler=inside_exception_handler,
                last_found_source=last_found_source,
            )

        # 2. Query FOR loop: `rec IN [EXECUTE ...] SELECT ...` or `rec IN (SELECT ...)`
        query_match = re.fullmatch(
            r'(?is)(?P<var>(?:"(?:""|[^"])+"|[\w$]+))\s+IN\s+\(?\s*(?P<query>(?:SELECT|WITH)\b[\s\S]+?)\s*\)?',
            header,
        )
        if query_match:
            return self._convert_query_for_loop(
                statement,
                var_raw=query_match.group("var"),
                query_sql=query_match.group("query").strip(),
                inside_exception_handler=inside_exception_handler,
                last_found_source=last_found_source,
                warnings=warnings,
            )

        return None

    def _ensure_loop_variable(self, name: str, data_type: str) -> str:
        clean = name.strip().strip('"')
        key = clean.casefold()
        if key in self.variable_names:
            return self.variable_names[key]
        target_name = re.sub(r"(?i)^p_", "", clean, count=1)
        tsql_var = "@" + re.sub(r"[^A-Za-z0-9_$]", "_", target_name)
        self.variable_names[key] = tsql_var
        self.variable_types[key] = data_type
        self.generated_declarations.append(
            VariableDeclaration(
                name=target_name,
                data_type=data_type,
                metadata={"generated_by": "postgres_to_mssql_converter"},
            )
        )
        return tsql_var

    def _convert_numeric_for_loop(
        self,
        statement: Statement,
        *,
        var_raw: str,
        reverse: bool,
        lower_raw: str,
        upper_raw: str,
        step_raw: str,
        inside_exception_handler: bool,
        last_found_source: str,
    ) -> list[Statement]:
        loop_var = self._ensure_loop_variable(var_raw, self.integer_data_type)
        lower_tsql = self.translate_expression(lower_raw)
        upper_tsql = self.translate_expression(upper_raw)
        step_tsql = self.translate_expression(step_raw)

        init_val = upper_tsql if reverse else lower_tsql
        bound_val = lower_tsql if reverse else upper_tsql
        cmp_op = ">=" if reverse else "<="
        step_op = "-" if reverse else "+"

        init_stmt = Statement(
            statement_type=StatementKind.ASSIGNMENT,
            metadata={"mssql_sql": f"SET {loop_var} = {init_val}"},
            location=statement.location,
        )
        step_stmt = Statement(
            statement_type=StatementKind.ASSIGNMENT,
            metadata={"mssql_sql": f"SET {loop_var} = {loop_var} {step_op} ({step_tsql})"},
            location=statement.location,
        )

        body = [
            self.convert_statement_fn(child, inside_exception_handler, last_found_source)
            for child in statement.body
        ]
        body = self._inject_step_before_continue(body, step_stmt)
        body.append(deepcopy(step_stmt))

        while_stmt = Statement(
            statement_type=StatementKind.LOOP,
            attributes={
                "loop_type": "WHILE",
                "condition": f"{loop_var} {cmp_op} {bound_val}",
                "mssql_condition": f"{loop_var} {cmp_op} {bound_val}",
            },
            body=body,
            location=statement.location,
            original_sql=statement.original_sql,
            metadata={"source_dialect": "postgres", "converted_from": "FOR_NUMERIC"},
        )
        return [init_stmt, while_stmt]

    @classmethod
    def _inject_step_before_continue(
        cls, statements: list[Statement], step_stmt: Statement
    ) -> list[Statement]:
        """Ensure T-SQL CONTINUE inside a converted FOR loop still advances the loop counter."""
        updated: list[Statement] = []
        for stmt in statements:
            if stmt.statement_type == StatementKind.CONTINUE:
                cond = str(stmt.attributes.get("mssql_condition") or "").strip()
                if cond:
                    updated.append(
                        Statement(
                            statement_type=StatementKind.IF,
                            attributes={"condition": cond},
                            body=[deepcopy(step_stmt), Statement(statement_type=StatementKind.CONTINUE)],
                            location=stmt.location,
                        )
                    )
                    continue
                updated.append(deepcopy(step_stmt))
                updated.append(stmt)
                continue
            if stmt.statement_type in {StatementKind.IF, StatementKind.BLOCK}:
                stmt.body = cls._inject_step_before_continue(stmt.body, step_stmt)
                stmt.else_body = cls._inject_step_before_continue(stmt.else_body, step_stmt)
            updated.append(stmt)
        return updated

    def _convert_query_for_loop(
        self,
        statement: Statement,
        *,
        var_raw: str,
        query_sql: str,
        inside_exception_handler: bool,
        last_found_source: str,
        warnings: list[dict[str, str]],
    ) -> list[Statement] | None:
        tsql_query = self.translate_sql(query_sql, "select")
        if tsql_query is None:
            return None
        try:
            ast = sqlglot.parse_one(tsql_query, read="tsql")
        except Exception:
            return None
        if not isinstance(ast, exp.Select):
            return None

        projections = ast.expressions
        if not projections or any(isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star)) for p in projections):
            warnings.append({
                "code": "POSTGRES_LOOP_REQUIRES_REVIEW",
                "message": "PostgreSQL FOR record IN SELECT * loop requires explicit column names to declare T-SQL FETCH variables.",
                "location": f"{statement.location.line}:{statement.location.column}" if statement.location else "unknown",
            })
            return None

        record_name = var_raw.strip().strip('"')
        fetch_condition = self._control_expression("FETCH_STATUS_SUCCESS")
        if fetch_condition is None:
            warnings.append({
                "code": "POSTGRES_FOUND_MAPPING_REQUIRES_REVIEW",
                "message": "Database mapping for successful T-SQL cursor fetch status is missing.",
                "location": f"{statement.location.line}:{statement.location.column}" if statement.location else "unknown",
            })
            return None
        self._cursor_counter += 1
        cursor_name = f"__for_cur_{record_name}_{self._cursor_counter}"
        self.generated_declarations.append(
            CursorDeclaration(
                name=cursor_name,
                query=tsql_query,
                options=[],
                location=statement.location,
                metadata={"generated_by": "postgres_to_mssql_converter"},
            )
        )

        # Create scalar variable per projected column and map `rec.col` -> `@__rec_col`.
        fetch_vars: list[str] = []
        field_var_map: dict[str, str] = {}
        for idx, proj in enumerate(projections, start=1):
            col_name = proj.alias_or_name or f"col_{idx}"
            local_var_name = f"{record_name}_{col_name}"
            projected_type = self._projection_data_type(proj)
            if projected_type is None:
                warnings.append({
                    "code": "POSTGRES_LOOP_REQUIRES_REVIEW",
                    "message": (
                        f"PostgreSQL FOR query projection {col_name!r} has no target type metadata; "
                        "add an explicit cast or a schema-aware type mapping."
                    ),
                    "location": f"{statement.location.line}:{statement.location.column}" if statement.location else "unknown",
                })
                return None
            tsql_var = self._ensure_loop_variable(local_var_name, projected_type)
            fetch_vars.append(tsql_var)
            field_var_map[col_name.casefold()] = tsql_var

        # Rewrite `rec.col` in loop body statements before converting them.
        rewritten_body_source = [
            self._rewrite_record_fields_in_statement(child, record_name, field_var_map)
            for child in statement.body
        ]
        converted_body = [
            self.convert_statement_fn(child, inside_exception_handler, "CURSOR")
            for child in rewritten_body_source
        ]

        fetch_stmt = Statement(
            statement_type=StatementKind.CURSOR,
            metadata={"mssql_sql": f"FETCH NEXT FROM [{cursor_name}] INTO {', '.join(fetch_vars)}"},
            location=statement.location,
        )
        converted_body.append(deepcopy(fetch_stmt))

        return [
            Statement(
                statement_type=StatementKind.CURSOR,
                metadata={"mssql_sql": f"OPEN [{cursor_name}]"},
                location=statement.location,
            ),
            fetch_stmt,
            Statement(
                statement_type=StatementKind.LOOP,
                attributes={
                    "loop_type": "WHILE",
                    "condition": fetch_condition,
                    "mssql_condition": fetch_condition,
                },
                body=converted_body,
                location=statement.location,
            ),
            Statement(
                statement_type=StatementKind.CURSOR,
                metadata={"mssql_sql": f"CLOSE [{cursor_name}]"},
                location=statement.location,
            ),
            Statement(
                statement_type=StatementKind.CURSOR,
                metadata={"mssql_sql": f"DEALLOCATE [{cursor_name}]"},
                location=statement.location,
            ),
        ]

    @classmethod
    def _rewrite_record_fields_in_statement(
        cls,
        statement: Statement,
        record_name: str,
        field_var_map: dict[str, str],
    ) -> Statement:
        copied = deepcopy(statement)
        pattern = re.compile(
            rf"(?<![\w$@]){re.escape(record_name)}\s*\.\s*([A-Za-z_][\w$]*)",
            re.IGNORECASE,
        )

        def sub_text(text: str) -> str:
            def repl(match: re.Match[str]) -> str:
                field_key = match.group(1).casefold()
                return field_var_map.get(field_key, match.group(0))

            return pattern.sub(repl, text)

        for key in ("source_sql", "condition", "expression", "value", "message"):
            val = copied.attributes.get(key)
            if isinstance(val, str):
                copied.attributes[key] = sub_text(val)
        if copied.original_sql:
            copied.original_sql = sub_text(copied.original_sql)
        cond_expr = copied.attributes.get("condition_expression")
        if isinstance(cond_expr, RawExpression):
            cond_expr.source_text = sub_text(cond_expr.source_text)
        copied.body = [
            cls._rewrite_record_fields_in_statement(c, record_name, field_var_map)
            for c in copied.body
        ]
        copied.else_body = [
            cls._rewrite_record_fields_in_statement(c, record_name, field_var_map)
            for c in copied.else_body
        ]
        return copied

    @staticmethod
    def _projection_data_type(projection) -> str | None:
        if isinstance(projection, exp.Alias):
            projection = projection.this
        if isinstance(projection, exp.Cast):
            target = projection.args.get("to")
            if isinstance(target, exp.DataType):
                return target.sql(dialect="tsql")
        return None

    def convert_exception_block(
        self,
        block_statement: Statement,
        last_found_source: str,
        warnings: list[dict[str, str]],
    ) -> Statement | None:
        """Convert a PL/pgSQL `BEGIN ... EXCEPTION WHEN ... END;` block into T-SQL `TRY ... CATCH`."""
        handlers = block_statement.attributes.get("exception_handlers") or []
        if not handlers:
            return None

        try_body = [
            self.convert_statement_fn(child, False, last_found_source)
            for child in block_statement.body
        ]

        # Build CATCH body from WHEN handlers.
        catch_statements: list[Statement] = []
        has_others = False
        conditional_branches: list[tuple[str, list[Statement]]] = []
        others_body: list[Statement] = []

        for handler in handlers:
            if not isinstance(handler, Statement) or isinstance(handler, UnsupportedStatement):
                return None
            raw_cond = str(handler.attributes.get("condition") or "").strip()
            converted_handler_body = [
                self.convert_statement_fn(child, True, last_found_source)
                for child in handler.body
            ]
            if not raw_cond or raw_cond.upper() == "OTHERS":
                has_others = True
                others_body.extend(converted_handler_body)
                continue

            tsql_predicate = self._map_exception_conditions(raw_cond, warnings, handler.location)
            if tsql_predicate is None:
                return None
            conditional_branches.append((tsql_predicate, converted_handler_body))

        if conditional_branches:
            tail_else = others_body if has_others else [
                Statement(
                    statement_type=StatementKind.EXCEPTION,
                    metadata={"mssql_sql": "THROW"},
                    location=block_statement.location,
                )
            ]
            current_if: Statement | None = None
            for idx in range(len(conditional_branches) - 1, -1, -1):
                pred, branch_body = conditional_branches[idx]
                current_if = Statement(
                    statement_type=StatementKind.IF,
                    attributes={
                        "condition": pred,
                        "branch_type": "IF" if idx == 0 else "ELSIF",
                    },
                    body=branch_body,
                    else_body=[current_if] if current_if is not None else tail_else,
                    location=block_statement.location,
                )
            if current_if is not None:
                catch_statements.append(current_if)
        else:
            catch_statements.extend(others_body)

        return Statement(
            statement_type=StatementKind.EXCEPTION,
            attributes={
                "handler_type": "TSQL_TRY_CATCH",
                "catch_body": catch_statements,
            },
            body=try_body,
            location=block_statement.location,
            original_sql=block_statement.original_sql,
            metadata={"source_dialect": "postgres", "converted_from": "EXCEPTION_BLOCK"},
        )

    def _map_exception_conditions(
        self,
        raw_condition: str,
        warnings: list[dict[str, str]],
        location,
    ) -> str | None:
        parts = [p.strip() for p in re.split(r"(?i)\bOR\b", raw_condition) if p.strip()]
        predicates: list[str] = []
        for part in parts:
            sqlstate_match = re.fullmatch(r"(?is)SQLSTATE\s+'([^']+)'", part)
            if sqlstate_match:
                code = sqlstate_match.group(1).strip().upper()
                pred = self._exception_predicate(code)
                if pred is not None:
                    predicates.append(pred)
                else:
                    warnings.append({
                        "code": "POSTGRES_EXCEPTION_REQUIRES_REVIEW",
                        "message": f"PostgreSQL SQLSTATE {code!r} has no database-driven MSSQL error mapping.",
                        "location": f"{location.line}:{location.column}" if location else "unknown",
                    })
                    return None
                continue
            cond_key = part.strip().upper()
            if cond_key == "OTHERS":
                pred = self._exception_predicate(cond_key)
            else:
                pred = self._exception_predicate(cond_key)
            if pred is None:
                warnings.append({
                    "code": "POSTGRES_EXCEPTION_REQUIRES_REVIEW",
                    "message": f"PostgreSQL exception condition {part!r} has no direct T-SQL ERROR_NUMBER() mapping.",
                    "location": f"{location.line}:{location.column}" if location else "unknown",
                })
                return None
            predicates.append(pred)
        if not predicates:
            return None
        return " OR ".join(f"({p})" for p in predicates) if len(predicates) > 1 else predicates[0]

    def _exception_predicate(self, mapping_key: str) -> str | None:
        mapping = self.mapping_rules.get("ERROR_HANDLING", {}).get(mapping_key, {})
        metadata = mapping.get("metadata", {}) if isinstance(mapping, dict) else {}
        predicate = metadata.get("tsql_predicate") if isinstance(metadata, dict) else None
        return str(predicate).strip() if predicate else None
