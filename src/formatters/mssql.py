"""Format generated T-SQL statements while preserving procedure structure."""

import re

from src.converters.postgres_to_mssql.query_handlers import simplify_tsql_redundant_casts
from src.formatters.base import BaseOutputFormatter, OutputFormattingError


class MSSQLFormatter(BaseOutputFormatter):
    """Pretty-print DML without changing T-SQL procedure or batch syntax."""

    def format(self, generated_sql: str) -> str:
        try:
            import sqlglot
            from sqlglot import exp
            from sqlglot.errors import SqlglotError
        except ImportError as exc:  # pragma: no cover - dependency/configuration failure
            raise OutputFormattingError(
                "SQLGlot is required to format generated MSSQL SQL."
            ) from exc

        if not isinstance(generated_sql, str) or not generated_sql.strip():
            raise OutputFormattingError("Generated MSSQL SQL is empty.")
        if not re.search(
            r"(?im)^\s*CREATE\s+(?:OR\s+ALTER\s+)?(?:PROC|PROCEDURE)\b",
            generated_sql,
        ):
            raise OutputFormattingError(
                "Generated MSSQL SQL is missing its procedure declaration."
            )
        if not re.search(r"(?is)\bAS\s+BEGIN\b", generated_sql):
            raise OutputFormattingError(
                "Generated MSSQL procedure is missing its AS BEGIN body."
            )

        replacements = []
        cursor = 0
        while True:
            statement = self._next_dml_statement(generated_sql, cursor, sqlglot)
            if statement is None:
                break
            start, end, kind = statement
            source = generated_sql[start:end]
            try:
                if kind == "CURSOR":
                    query_start = self._cursor_query_start(source)
                    if query_start is None:
                        raise OutputFormattingError(
                            "Could not identify the query in a T-SQL cursor declaration."
                        )
                    formatted = self._format_cursor_declaration(
                        source, query_start, sqlglot, exp
                    )
                else:
                    formatted = self._format_statement(source, sqlglot, exp)
            except OutputFormattingError:
                raise
            except SqlglotError as exc:
                raise OutputFormattingError(
                    f"Could not format generated T-SQL statement: {exc}"
                ) from exc
            except Exception as exc:
                raise OutputFormattingError(
                    f"Could not safely format generated T-SQL statement: {exc}"
                ) from exc
            replacements.append((start, end, formatted))
            cursor = end

        if not replacements:
            return generated_sql.strip()

        pieces = []
        cursor = 0
        for start, end, formatted in replacements:
            pieces.extend((generated_sql[cursor:start], formatted))
            cursor = end
        pieces.append(generated_sql[cursor:])
        return "".join(pieces).strip()

    def _format_statement(self, source: str, sqlglot, exp) -> str:
        semicolon = source.rstrip().endswith(";")
        statement = source.rstrip()
        if semicolon:
            statement = statement[:-1].rstrip()
        indent_match = re.match(r"[ \t]*", source)
        indent = indent_match.group(0) if indent_match else ""
        statement = statement[len(indent):]
        protected, restores = self._protect_function_names(statement, sqlglot)
        protected, keyword_restores = self._protect_time_expressions(protected)
        restores.extend(keyword_restores)

        original = sqlglot.parse_one(protected, read="tsql")
        if not self._is_supported_statement(original, exp):
            raise OutputFormattingError(
                "Formatter encountered a statement that is not supported DML."
            )
        self._normalize_is_not_null(original, exp)
        formatted = original.sql(
            dialect="tsql", pretty=True, indent=4, max_text_width=120
        )
        reparsed = sqlglot.parse_one(formatted, read="tsql")
        self._normalize_is_not_null(reparsed, exp)
        if original.sql(dialect="tsql") != reparsed.sql(dialect="tsql"):
            raise OutputFormattingError(
                "Formatting changed the parsed T-SQL statement; "
                "the original statement must be retained."
            )
        formatted = self._remove_redundant_cte_column_aliases(
            formatted, sqlglot, exp
        )

        for marker, original_name in restores:
            formatted, count = re.subn(
                rf"(?<![A-Za-z0-9_$]){re.escape(marker)}(?![A-Za-z0-9_$])",
                lambda _: original_name,
                formatted,
                flags=re.IGNORECASE,
            )
            if count != 1:
                raise OutputFormattingError(
                    "Could not restore a function name after formatting T-SQL."
                )

        if isinstance(original, exp.Update):
            formatted = self._format_update_assignments(formatted)
        formatted = self._format_case_expressions(formatted)

        # SQLGlot can add redundant DATETIME2 casts while formatting DATEDIFF.
        formatted = simplify_tsql_redundant_casts(formatted)

        formatted = formatted.replace("\n", "\n" + indent)
        return indent + formatted + (";" if semicolon else "")

    @staticmethod
    def _format_update_assignments(statement: str) -> str:
        """Put UPDATE SET assignments on separate lines without splitting nested expressions."""
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(statement)
        update_index = next(
            (i for i, token in enumerate(tokens) if token.token_type == TokenType.UPDATE),
            None,
        )
        if update_index is None:
            return statement
        set_index = next(
            (
                i
                for i in range(update_index + 1, len(tokens))
                if tokens[i].token_type == TokenType.SET
            ),
            None,
        )
        if set_index is None:
            return statement

        set_token = tokens[set_index]
        set_end = set_token.end + 1
        depth = 0
        separators = []
        clause_end = len(statement)
        clause_starts = {"WHERE", "FROM", "OUTPUT", "OPTION", "ORDER_BY"}
        for token in tokens[set_index + 1:]:
            if depth == 0 and token.token_type.name in clause_starts:
                clause_end = token.start
                break
            if token.token_type == TokenType.L_PAREN:
                depth += 1
            elif token.token_type == TokenType.R_PAREN:
                depth = max(0, depth - 1)
            elif depth == 0 and token.token_type == TokenType.COMMA:
                separators.append(token.start)

        assignments_text = statement[set_end:clause_end].strip()
        if not assignments_text:
            return statement
        boundaries = [set_end, *[position + 1 for position in separators], clause_end]
        assignments = [
            statement[start:end].strip().rstrip(",").strip()
            for start, end in zip(boundaries, boundaries[1:])
        ]
        assignments = [assignment for assignment in assignments if assignment]
        if not assignments:
            return statement

        prefix = statement[:set_token.start].rstrip()
        suffix = statement[clause_end:].lstrip()
        result = prefix + "\nSET\n    " + ",\n    ".join(assignments)
        if suffix:
            result += "\n" + suffix
        return result

    @staticmethod
    def _format_case_expressions(statement: str) -> str:
        """Place CASE branches on separate lines while preserving expression text."""
        from sqlglot.dialects import Dialect

        tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(statement)
        stack: list[tuple[int, str]] = []
        insertions: list[tuple[int, str]] = []
        for token in tokens:
            kind = token.token_type.name
            if kind == "CASE":
                line_start = statement.rfind("\n", 0, token.start) + 1
                prefix = statement[line_start:token.start]
                base_indent = re.match(r"[ \t]*", prefix).group(0)
                stack.append((token.start, base_indent))
            elif kind in {"WHEN", "ELSE", "END"} and stack:
                _, base_indent = stack[-1]
                indent = base_indent if kind == "END" else base_indent + "    "
                insertions.append((token.start, "\n" + indent))
                if kind == "END":
                    stack.pop()

        for position, text in reversed(insertions):
            line_start = statement.rfind("\n", 0, position) + 1
            if statement[line_start:position].strip():
                statement = statement[:position].rstrip() + text + statement[position:]
            else:
                statement = statement[:line_start] + text[1:] + statement[position:]
        return statement

    @staticmethod
    def _protect_time_expressions(statement: str) -> tuple[str, list[tuple[str, str]]]:
        """Keep SQLGlot from changing SQL Server's current-time expressions."""
        marker_prefix = "__sp_migration_mssql_time_expression_"
        while marker_prefix.casefold() in statement.casefold():
            marker_prefix = "_" + marker_prefix
        restores: list[tuple[str, str]] = []

        def replace(_match: re.Match[str]) -> str:
            marker = f"{marker_prefix}{len(restores)}"
            restores.append((marker, "CURRENT_TIMESTAMP"))
            return marker

        return re.sub(
            r"\bCURRENT_TIMESTAMP\b|\bSYSDATETIME\s*\(\s*\)",
            replace,
            statement,
            flags=re.IGNORECASE,
        ), restores

    def _format_cursor_declaration(self, source: str, query_start: int, sqlglot, exp) -> str:
        indent_match = re.match(r"[ \t]*", source)
        indent = indent_match.group(0) if indent_match else ""
        prefix = source[:query_start].rstrip()
        query = source[query_start:].strip()
        formatted_query = self._format_statement(query, sqlglot, exp)
        continuation = indent + "    "
        return prefix + "\n" + continuation + formatted_query.replace(
            "\n", "\n" + continuation
        )

    @staticmethod
    def _cursor_query_start(source: str) -> int | None:
        """Locate the SELECT/WITH after the cursor's FOR token using T-SQL lexing."""
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(source)
        cursor_index = next(
            (index for index, token in enumerate(tokens)
             if token.text.upper() == "CURSOR"),
            None,
        )
        if cursor_index is None:
            return None
        for_token = next(
            (token for token in tokens[cursor_index + 1:]
             if token.token_type == TokenType.FOR),
            None,
        )
        if for_token is None:
            return None
        query_token = next(
            (token for token in tokens
             if token.start > for_token.end
             and token.token_type in {TokenType.SELECT, TokenType.WITH}),
            None,
        )
        return query_token.start if query_token is not None else None

    @staticmethod
    def _is_supported_statement(expression, exp) -> bool:
        """Recognize query and DML roots through SQLGlot's AST base classes."""
        return isinstance(expression, (exp.Query, exp.DML))

    @staticmethod
    def _normalize_is_not_null(expression, exp):
        """Represent SQLGlot's NOT (value IS NULL) form as explicit IS NOT NULL."""
        def rewrite(node):
            if (
                isinstance(node, exp.Not)
                and isinstance(node.this, exp.Is)
                and isinstance(node.this.expression, exp.Null)
                and not node.this.args.get("negate")
            ):
                return exp.Is(
                    this=node.this.this.copy(),
                    expression=exp.Null(),
                    negate=True,
                )
            return node

        expression.transform(rewrite, copy=False)
        return expression

    @staticmethod
    def _remove_redundant_cte_column_aliases(source: str, sqlglot, exp) -> str:
        """Remove only same-name column aliases SQLGlot adds inside CTEs."""
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        try:
            tree = sqlglot.parse_one(source, read="tsql")
        except Exception:
            return source

        tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(source)
        token_indexes = {token.start: index for index, token in enumerate(tokens)}
        spans = []
        for cte in tree.find_all(exp.CTE):
            query = cte.this
            if not isinstance(query, exp.Query):
                continue
            for select in query.find_all(exp.Select):
                for projection in select.expressions:
                    if not (
                        isinstance(projection, exp.Alias)
                        and isinstance(projection.this, exp.Column)
                        and projection.alias == projection.this.name
                    ):
                        continue
                    alias_identifier = projection.args.get("alias")
                    alias_start = getattr(alias_identifier, "meta", {}).get("start")
                    alias_index = token_indexes.get(alias_start)
                    if alias_index is None or alias_index == 0:
                        continue
                    alias_token = tokens[alias_index]
                    as_token = tokens[alias_index - 1]
                    if as_token.token_type != TokenType.ALIAS:
                        continue
                    start = as_token.start
                    while start > 0 and source[start - 1].isspace():
                        start -= 1
                    spans.append((start, alias_token.end + 1))

        for start, end in sorted(set(spans), reverse=True):
            source = source[:start] + source[end:]
        return source

    @classmethod
    def _protect_function_names(
        cls, statement: str, sqlglot
    ) -> tuple[str, list[tuple[str, str]]]:
        """Mask function names while SQLGlot formats so it cannot rename them."""
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        marker_prefix = "__sp_migration_mssql_format_function_"
        while marker_prefix.casefold() in statement.casefold():
            marker_prefix = "_" + marker_prefix
        tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(statement)
        identifier_types = {TokenType.VAR, TokenType.IDENTIFIER}
        replacements: list[tuple[int, int, str, str]] = []
        restores: list[tuple[str, str]] = []
        parser = Dialect.get_or_raise("tsql").parser_class
        builtin_functions = {name.upper() for name in parser.FUNCTIONS}
        for index, token in enumerate(tokens):
            if token.token_type not in identifier_types or index + 1 >= len(tokens):
                continue
            if tokens[index + 1].token_type != TokenType.L_PAREN:
                continue
            # SQLGlot already knows how to parse its registered built-in
            # functions and SQL syntax. Only shield calls it would treat as
            # generic functions, such as user-defined routine names.
            # EOMONTH is also shielded because SQLGlot's T-SQL round-trip can
            # add a DATE cast to its argument even when the converter removed it.
            if (
                token.text.upper() in builtin_functions
                and token.text.upper() not in {"SYSDATETIME", "DATENAME", "EOMONTH"}
            ):
                continue
            # A qualified function's final identifier is still a callable name.
            if index and tokens[index - 1].token_type == TokenType.PARAMETER:
                continue
            if cls._looks_like_type(statement, token.start, token.text):
                continue
            start, end = token.start, token.end + 1
            original = statement[start:end]
            marker = f"{marker_prefix}{len(restores)}"
            restores.append((marker, original))
            replacements.append((start, end, marker, original))

        pieces = []
        cursor = 0
        for start, end, marker, _ in replacements:
            pieces.extend((statement[cursor:start], marker))
            cursor = end
        pieces.append(statement[cursor:])
        return "".join(pieces), restores

    @staticmethod
    def _looks_like_type(statement: str, start: int, name: str) -> bool:
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        name_tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(name)
        if name_tokens and name_tokens[0].token_type not in {
            TokenType.VAR,
            TokenType.IDENTIFIER,
        }:
            return True
        prefix = statement[:start].rstrip()
        prefix_tokens = Dialect.get_or_raise("tsql").tokenizer().tokenize(prefix)
        return bool(prefix_tokens and prefix_tokens[-1].token_type == TokenType.ALIAS)

    def _next_dml_statement(self, sql: str, offset: int, sqlglot):
        from sqlglot.dialects import Dialect
        from sqlglot.tokens import TokenType

        tokenizer = Dialect.get_or_raise("tsql").tokenizer()
        index = offset
        line_start = sql.rfind("\n", 0, offset) + 1
        while index < len(sql):
            if index == line_start:
                token_start = index
                while token_start < len(sql) and sql[token_start] in " \t":
                    token_start += 1
                tokens = tokenizer.tokenize(sql[token_start:])
                first_token = tokens[0] if tokens else None
                if first_token and first_token.token_type == TokenType.DECLARE:
                    end = self._statement_end(sql, token_start)
                    candidate = sql[token_start:end]
                    if self._cursor_query_start(candidate) is not None:
                        return line_start, end, "CURSOR"
                if first_token:
                    end = self._statement_end(sql, token_start)
                    candidate = sql[token_start:end].strip().rstrip(";").strip()
                    try:
                        parsed = sqlglot.parse_one(candidate, read="tsql")
                    except Exception:
                        parsed = None
                    if self._is_supported_statement(parsed, sqlglot.exp):
                        return line_start, end, "DML"

            if sql.startswith("--", index):
                newline = sql.find("\n", index + 2)
                if newline < 0:
                    return None
                index = newline + 1
                line_start = index
                continue
            if sql.startswith("/*", index):
                index = self._block_comment_end(sql, index)
                if index >= len(sql):
                    return None
                line_start = sql.rfind("\n", 0, index) + 1
                continue
            if sql[index] in "'\"":
                index = self._quoted_end(sql, index, sql[index])
                line_start = sql.rfind("\n", 0, index) + 1
                continue
            if sql[index] == "[":
                index = self._bracket_identifier_end(sql, index)
                line_start = sql.rfind("\n", 0, index) + 1
                continue
            if sql[index] == "\n":
                index += 1
                line_start = index
                continue
            index += 1
        return None

    def _statement_end(self, sql: str, start: int) -> int:
        index = start
        while index < len(sql):
            if sql.startswith("--", index):
                newline = sql.find("\n", index + 2)
                if newline < 0:
                    return len(sql)
                index = newline + 1
                continue
            if sql.startswith("/*", index):
                index = self._block_comment_end(sql, index)
                continue
            if sql[index] in "'\"":
                index = self._quoted_end(sql, index, sql[index])
                continue
            if sql[index] == "[":
                index = self._bracket_identifier_end(sql, index)
                continue
            if sql[index] == ";":
                return index + 1
            index += 1
        return len(sql)

    @staticmethod
    def _quoted_end(sql: str, start: int, quote: str) -> int:
        index = start + 1
        while index < len(sql):
            if sql[index] == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 2
                    continue
                return index + 1
            index += 1
        return len(sql)

    @staticmethod
    def _bracket_identifier_end(sql: str, start: int) -> int:
        index = start + 1
        while index < len(sql):
            if sql[index] == "]":
                if index + 1 < len(sql) and sql[index + 1] == "]":
                    index += 2
                    continue
                return index + 1
            index += 1
        return len(sql)

    @staticmethod
    def _block_comment_end(sql: str, start: int) -> int:
        depth = 1
        index = start + 2
        while index < len(sql) and depth:
            if sql.startswith("/*", index):
                depth += 1
                index += 2
            elif sql.startswith("*/", index):
                depth -= 1
                index += 2
            else:
                index += 1
        return index
