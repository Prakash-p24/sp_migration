"""PostgreSQL-aware formatting for generated procedures and embedded SQL."""

import re

from src.formatters.base import BaseOutputFormatter, OutputFormattingError


_DML_START = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_OPEN_STATEMENT = re.compile(
    r"(?is)(?P<indent>[ \t]*)OPEN\s+"
    r"(?:[A-Za-z_][A-Za-z0-9_$]*|\"(?:\"\"|[^\"])+\")\s+FOR\b"
)
_DML_KEYWORDS = {"DELETE", "INSERT", "MERGE", "SELECT", "UPDATE", "WITH"}
_DOLLAR_QUOTE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|)\$")
_BODY_START = "AS $sp_migration$\n"
_BODY_END = re.compile(r"(?m)^\$sp_migration\$;?[ \t]*$")


class PostgreSQLFormatter(BaseOutputFormatter):
    """Pretty-print generated SQL without rewriting PL/pgSQL control flow."""

    def format(self, generated_sql: str) -> str:
        try:
            import sqlglot
            from sqlglot import exp
            from sqlglot.errors import SqlglotError
        except ImportError as exc:  # pragma: no cover - dependency/configuration failure
            raise OutputFormattingError(
                "SQLGlot is required to format generated PostgreSQL SQL."
            ) from exc

        body_start = generated_sql.find(_BODY_START)
        if body_start < 0:
            raise OutputFormattingError(
                "Generated PostgreSQL procedure is missing its PL/pgSQL body delimiter."
            )
        body_start += len(_BODY_START)
        body_end_match = next(
            (
                match
                for match in reversed(list(_BODY_END.finditer(generated_sql, body_start)))
            ),
            None,
        )
        if body_end_match is None:
            raise OutputFormattingError(
                "Generated PostgreSQL procedure is missing its closing body delimiter."
            )

        body = generated_sql[body_start:body_end_match.start()]
        formatted_body = self._format_body(body, sqlglot, exp, SqlglotError)
        formatted_sql = (
            generated_sql[:body_start]
            + formatted_body
            + generated_sql[body_end_match.start():]
        )
        if self._procedure_token_signature(generated_sql) != (
            self._procedure_token_signature(formatted_sql)
        ):
            return generated_sql
        return formatted_sql

    def _format_body(self, body: str, sqlglot, exp, sqlglot_error) -> str:
        replacements = []
        cursor = 0
        while True:
            statement = self._next_dml_statement(body, cursor)
            if statement is None:
                break
            start, end, kind = statement
            source = body[start:end]
            try:
                formatted = self._format_statement(source, kind, sqlglot, exp)
            except sqlglot_error as exc:
                raise OutputFormattingError(
                    f"Could not format generated PostgreSQL {kind} statement: {exc}"
                ) from exc
            replacements.append((start, end, formatted))
            cursor = end

        if not replacements:
            return body

        pieces = []
        cursor = 0
        for start, end, formatted in replacements:
            pieces.extend((body[cursor:start], formatted))
            cursor = end
        pieces.append(body[cursor:])
        return "".join(pieces)

    def _format_statement(self, source: str, kind: str, sqlglot, exp) -> str:
        semicolon = source.endswith(";")
        statement = source[:-1].rstrip() if semicolon else source.strip()
        indent_match = re.match(r"[ \t]*", statement)
        indent = indent_match.group(0) if indent_match else ""
        statement = statement[len(indent):]

        open_match = _OPEN_STATEMENT.match(source)
        if kind == "OPEN":
            if open_match is None:
                raise OutputFormattingError(
                    "Could not identify the query attached to an OPEN cursor statement."
                )
            indent = open_match.group("indent")
            query = source[open_match.end():].strip().rstrip(";")
            pretty_query = self._render_dml(query, sqlglot, exp)
            query_indent = indent + "    "
            formatted = (
                source[:open_match.end()].rstrip()
                + "\n"
                + query_indent
                + pretty_query.replace("\n", "\n" + query_indent)
            )
        else:
            pretty_statement = self._render_dml(
                statement,
                sqlglot,
                exp,
                allow_plpgsql_select_into=kind in {"SELECT", "WITH"},
            )
            formatted = indent + pretty_statement.replace(
                "\n", "\n" + indent
            )
        return formatted + (";" if semicolon else "")

    def _render_dml(
        self,
        statement: str,
        sqlglot,
        exp,
        *,
        allow_plpgsql_select_into: bool = False,
    ) -> str:
        parseable_statement = statement
        into_restore = None
        if allow_plpgsql_select_into:
            parseable_statement, into_restore = self._replace_plpgsql_into_targets(
                statement
            )

        parseable_statement, function_restores = self._protect_function_names(
            parseable_statement
        )

        original_expression = sqlglot.parse_one(parseable_statement, read="postgres")
        protected, replacements = self._protect_literals(parseable_statement)
        expression = sqlglot.parse_one(protected, read="postgres")
        if not isinstance(
            expression,
            (exp.Delete, exp.Insert, exp.Merge, exp.Select, exp.Update),
        ):
            raise OutputFormattingError(
                "Formatter encountered a statement that is not supported DML."
            )
        formatted = expression.sql(dialect="postgres", pretty=True, indent=4)
        for placeholder, original in replacements:
            formatted = formatted.replace(placeholder, original)
        formatted_expression = sqlglot.parse_one(formatted, read="postgres")
        original_canonical = original_expression.sql(dialect="postgres")
        formatted_canonical = formatted_expression.sql(dialect="postgres")
        if original_canonical != formatted_canonical:
            raise OutputFormattingError(
                "Formatting changed the parsed PostgreSQL statement; "
                "the original statement must be retained."
            )
        if into_restore is not None:
            marker, original_clause = into_restore
            marker_pattern = re.compile(
                rf"\bINTO\s+{re.escape(marker)}\b",
                flags=re.IGNORECASE,
            )
            if len(marker_pattern.findall(formatted)) != 1:
                raise OutputFormattingError(
                    "Could not safely restore PL/pgSQL SELECT INTO targets."
                )
            formatted = marker_pattern.sub(
                lambda _: original_clause,
                formatted,
            )
        for marker, original_name in function_restores:
            formatted = re.sub(
                re.escape(marker),
                lambda _: original_name,
                formatted,
                flags=re.IGNORECASE,
            )
        if self._token_signature(statement) != self._token_signature(formatted):
            # Formatting may normalize equivalent PostgreSQL syntax (for
            # example, STRPOS(...) to POSITION(...)). Keep the generated SQL
            # intact whenever SQLGlot changes anything besides whitespace.
            return statement
        return formatted

    @classmethod
    def _token_signature(cls, sql: str) -> tuple[str, ...]:
        """Return SQL tokens without whitespace for formatter safety checks."""
        tokens = []
        index = 0
        while index < len(sql):
            if sql[index].isspace():
                index += 1
                continue
            if sql.startswith("--", index):
                end = sql.find("\n", index + 2)
                end = len(sql) if end < 0 else end
                tokens.append(sql[index:end])
                index = end
                continue
            if sql.startswith("/*", index):
                end = cls._block_comment_end(sql, index)
                tokens.append(sql[index:end])
                index = end
                continue
            if sql[index] in {"'", '"'}:
                end = cls._quoted_end(sql, index, sql[index])
                tokens.append(sql[index:end])
                index = end
                continue
            if sql[index] == "$":
                end = cls._dollar_quoted_end(sql, index)
                if end > index + 1:
                    tokens.append(sql[index:end])
                    index = end
                    continue

            if sql[index].isalpha() or sql[index] in "_@$#":
                end = index + 1
                while end < len(sql) and (
                    sql[end].isalnum() or sql[end] in "_$#"
                ):
                    end += 1
                tokens.append(sql[index:end])
                index = end
                continue

            if sql[index].isdigit():
                number = re.match(
                    r"\d+(?:\.\d*)?(?:[eE][+-]?\d+)?",
                    sql[index:],
                )
                if number:
                    tokens.append(number.group(0))
                    index += number.end()
                    continue

            if sql[index] in "~!@#%^&|`+-*/<>=:":
                end = index + 1
                while end < len(sql) and sql[end] in "~!@#%^&|`+-*/<>=:":
                    end += 1
                tokens.append(sql[index:end])
                index = end
                continue

            tokens.append(sql[index])
            index += 1

        return tuple(tokens)

    @classmethod
    def _procedure_token_signature(cls, sql: str) -> tuple[str, ...]:
        """Compare a procedure's tokens while treating its body as SQL code."""
        body_start = sql.find(_BODY_START)
        if body_start < 0:
            return cls._token_signature(sql)
        body_start += len(_BODY_START)
        body_end_match = next(
            (
                match
                for match in reversed(list(_BODY_END.finditer(sql, body_start)))
            ),
            None,
        )
        if body_end_match is None:
            return cls._token_signature(sql)

        return (
            cls._token_signature(sql[:body_start])
            + cls._token_signature(sql[body_start:body_end_match.start()])
            + cls._token_signature(sql[body_end_match.start():])
        )

    @classmethod
    def _protect_function_names(
        cls, statement: str
    ) -> tuple[str, list[tuple[str, str]]]:
        """Keep STRPOS calls as function calls while SQLGlot formats a query.

        SQLGlot parses PostgreSQL STRPOS as its generic string-position
        expression and renders that expression using POSITION syntax. The
        translator may intentionally choose the STRPOS function name, so hide
        that name during formatting and restore it afterward.
        """
        marker_prefix = "__sp_migration_format_strpos_"
        while marker_prefix.casefold() in statement.casefold():
            marker_prefix = "_" + marker_prefix

        pieces = []
        replacements: list[tuple[str, str]] = []
        index = 0
        while index < len(statement):
            if statement.startswith("--", index):
                end = statement.find("\n", index + 2)
                end = len(statement) if end < 0 else end
                pieces.append(statement[index:end])
                index = end
                continue
            if statement.startswith("/*", index):
                end = cls._block_comment_end(statement, index)
                pieces.append(statement[index:end])
                index = end
                continue
            if statement[index] in {"'", '"'}:
                end = cls._quoted_end(statement, index, statement[index])
                pieces.append(statement[index:end])
                index = end
                continue
            if statement[index] == "$":
                end = cls._dollar_quoted_end(statement, index)
                if end > index + 1:
                    pieces.append(statement[index:end])
                    index = end
                    continue

            match = re.match(r"(?i)STRPOS(?=\s*\()", statement[index:])
            if match and (
                index == 0
                or not (statement[index - 1].isalnum() or statement[index - 1] in "_$")
            ):
                original_name = match.group(0)
                marker = f"{marker_prefix}{len(replacements)}"
                replacements.append((marker, original_name))
                pieces.append(marker)
                index += match.end()
                continue

            pieces.append(statement[index])
            index += 1

        return "".join(pieces), replacements

    @classmethod
    def _replace_plpgsql_into_targets(
        cls, statement: str
    ) -> tuple[str, tuple[str, str] | None]:
        keywords = cls._top_level_keyword_positions(statement)
        into = next(
            ((start, end) for word, start, end in keywords if word == "INTO"),
            None,
        )
        if into is None:
            return statement, None

        into_start, into_end = into
        clause_end = next(
            (
                start
                for word, start, _ in keywords
                if start > into_end
                and word in {
                    "FROM",
                    "WHERE",
                    "GROUP",
                    "HAVING",
                    "WINDOW",
                    "ORDER",
                    "LIMIT",
                    "OFFSET",
                    "FETCH",
                    "FOR",
                }
            ),
            len(statement),
        )
        clause = statement[into_start:clause_end].rstrip()
        target_text = statement[into_end:clause_end]
        strict_match = re.match(r"\s*STRICT\b", target_text, flags=re.IGNORECASE)
        if strict_match:
            target_text = target_text[strict_match.end():]
        if not cls._has_top_level_comma(target_text):
            return statement, None

        marker = "__spmig_plpgsql_into_targets"
        while marker.casefold() in statement.casefold():
            marker = "_" + marker
        rewritten = (
            statement[:into_start]
            + f"INTO {marker} "
            + statement[clause_end:]
        )
        return rewritten, (marker, clause)

    @classmethod
    def _top_level_keyword_positions(
        cls, statement: str
    ) -> list[tuple[str, int, int]]:
        positions = []
        index = 0
        depth = 0
        while index < len(statement):
            if statement.startswith("--", index):
                newline = statement.find("\n", index + 2)
                index = len(statement) if newline < 0 else newline + 1
                continue
            if statement.startswith("/*", index):
                index = cls._block_comment_end(statement, index)
                continue
            if statement[index] in {"'", '"'}:
                index = cls._quoted_end(statement, index, statement[index])
                continue
            if statement[index] == "$":
                index = cls._dollar_quoted_end(statement, index)
                continue
            if statement[index] in "([":
                depth += 1
                index += 1
                continue
            if statement[index] in ")]":
                depth = max(0, depth - 1)
                index += 1
                continue
            if statement[index].isalpha() or statement[index] == "_":
                start = index
                index += 1
                while index < len(statement) and (
                    statement[index].isalnum() or statement[index] in "_$"
                ):
                    index += 1
                if depth == 0:
                    positions.append((statement[start:index].upper(), start, index))
                continue
            index += 1
        return positions

    @classmethod
    def _has_top_level_comma(cls, statement: str) -> bool:
        index = 0
        depth = 0
        while index < len(statement):
            if statement.startswith("--", index):
                newline = statement.find("\n", index + 2)
                index = len(statement) if newline < 0 else newline + 1
                continue
            if statement.startswith("/*", index):
                index = cls._block_comment_end(statement, index)
                continue
            if statement[index] in {"'", '"'}:
                index = cls._quoted_end(statement, index, statement[index])
                continue
            if statement[index] == "$":
                index = cls._dollar_quoted_end(statement, index)
                continue
            if statement[index] in "([":
                depth += 1
            elif statement[index] in ")]":
                depth = max(0, depth - 1)
            elif statement[index] == "," and depth == 0:
                return True
            index += 1
        return False

    @classmethod
    def _protect_literals(cls, statement: str) -> tuple[str, list[tuple[str, str]]]:
        marker_prefix = "__sp_migration_format_literal_"
        while marker_prefix.casefold() in statement.casefold():
            marker_prefix = "_" + marker_prefix

        pieces = []
        replacements = []
        index = 0
        while index < len(statement):
            if statement.startswith("--", index):
                end = statement.find("\n", index + 2)
                end = len(statement) if end < 0 else end
                pieces.append(statement[index:end])
                index = end
                continue
            if statement.startswith("/*", index):
                end = cls._block_comment_end(statement, index)
                pieces.append(statement[index:end])
                index = end
                continue
            if statement[index] == '"':
                end = cls._quoted_end(statement, index, '"')
                pieces.append(statement[index:end])
                index = end
                continue

            literal_start, quote_start = cls._literal_start(statement, index)
            if quote_start is not None:
                end = cls._quoted_end(statement, quote_start, statement[quote_start])
                original = statement[literal_start:end]
                placeholder = f"'{marker_prefix}{len(replacements)}__'"
                replacements.append((placeholder, original))
                pieces.append(placeholder)
                index = end
                continue

            if statement[index] == "$":
                match = _DOLLAR_QUOTE.match(statement, index)
                if match:
                    delimiter = match.group(0)
                    close = statement.find(delimiter, match.end())
                    if close >= 0:
                        end = close + len(delimiter)
                        original = statement[index:end]
                        placeholder = f"'{marker_prefix}{len(replacements)}__'"
                        replacements.append((placeholder, original))
                        pieces.append(placeholder)
                        index = end
                        continue
            pieces.append(statement[index])
            index += 1
        return "".join(pieces), replacements

    @staticmethod
    def _literal_start(statement: str, index: int) -> tuple[int, int | None]:
        if statement[index] == "'":
            return index, index
        if index + 1 < len(statement) and statement[index] in "eEnNbBxX":
            previous_is_identifier = (
                index > 0
                and (statement[index - 1].isalnum() or statement[index - 1] in "_$")
            )
            if not previous_is_identifier and statement[index + 1] == "'":
                return index, index + 1
        if (
            index + 2 < len(statement)
            and statement[index] in "uU"
            and statement[index + 1] == "&"
            and statement[index + 2] == "'"
        ):
            previous_is_identifier = (
                index > 0
                and (statement[index - 1].isalnum() or statement[index - 1] in "_$")
            )
            if not previous_is_identifier:
                return index, index + 2
        return index, None

    def _next_dml_statement(self, body: str, offset: int):
        index = offset
        line_start = body.rfind("\n", 0, offset) + 1
        while index < len(body):
            if index == line_start:
                token_start = index
                while token_start < len(body) and body[token_start] in " \t":
                    token_start += 1
                keyword_match = _DML_START.match(body, token_start)
                if keyword_match:
                    keyword = keyword_match.group(0).upper()
                    if keyword == "OPEN":
                        if _OPEN_STATEMENT.match(body, token_start):
                            end = self._statement_end(body, token_start)
                            return line_start, end, "OPEN"
                    elif keyword in _DML_KEYWORDS:
                        end = self._statement_end(body, token_start)
                        return line_start, end, keyword

            if body.startswith("--", index):
                newline = body.find("\n", index + 2)
                if newline < 0:
                    return None
                index = newline + 1
                line_start = index
                continue
            if body.startswith("/*", index):
                index = self._block_comment_end(body, index)
                if index >= len(body):
                    return None
                continue
            if body[index] in {"'", '"'}:
                index = self._quoted_end(body, index, body[index])
                continue
            if body[index] == "$":
                index = self._dollar_quoted_end(body, index)
                continue
            if body[index] == "\n":
                index += 1
                line_start = index
                continue
            index += 1
        return None

    def _statement_end(self, body: str, start: int) -> int:
        index = start
        while index < len(body):
            if body.startswith("--", index):
                newline = body.find("\n", index + 2)
                if newline < 0:
                    return len(body)
                index = newline + 1
                continue
            if body.startswith("/*", index):
                index = self._block_comment_end(body, index)
                continue
            if body[index] in {"'", '"'}:
                index = self._quoted_end(body, index, body[index])
                continue
            if body[index] == "$":
                index = self._dollar_quoted_end(body, index)
                continue
            if body[index] == ";":
                return index + 1
            index += 1
        return len(body)

    @staticmethod
    def _quoted_end(sql: str, start: int, quote: str) -> int:
        index = start + 1
        escaped_string = (
            quote == "'"
            and start > 0
            and sql[start - 1] in "eE"
            and (
                start < 2
                or not (sql[start - 2].isalnum() or sql[start - 2] in "_$")
            )
        )
        while index < len(sql):
            if escaped_string and sql[index] == "\\":
                index += 2
                continue
            if sql[index] == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 2
                    continue
                return index + 1
            index += 1
        return len(sql)

    @staticmethod
    def _dollar_quoted_end(sql: str, start: int) -> int:
        match = _DOLLAR_QUOTE.match(sql, start)
        if not match:
            return start + 1
        delimiter = match.group(0)
        end = sql.find(delimiter, match.end())
        return len(sql) if end < 0 else end + len(delimiter)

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
