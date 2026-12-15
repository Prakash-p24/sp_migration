"""PostgreSQL-aware formatting for generated procedures and embedded SQL."""

import re

from src.converters.mssql_to_postgres.sqlglot_transpiler import (
    strip_tsql_national_string_prefixes,
)
from src.formatters.base import BaseOutputFormatter, OutputFormattingError


_DML_START = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_SCALAR_SUBQUERY_ASSIGNMENT_START = re.compile(
    r"(?is)[A-Za-z_][A-Za-z0-9_$]*\s*:=\s*\(\s*SELECT\b"
)
_VARIABLE_ASSIGNMENT_START = re.compile(
    r"(?is)(?P<indent>[ \t]*)(?P<target>[A-Za-z_][A-Za-z0-9_$]*)\s*:=\s*"
)
_OPEN_STATEMENT = re.compile(
    r"(?is)(?P<indent>[ \t]*)OPEN\s+"
    r"(?:[A-Za-z_][A-Za-z0-9_$]*|\"(?:\"\"|[^\"])+\")\s+FOR\b"
)
_INSERT_OVERRIDING = re.compile(
    r"(?i)\bOVERRIDING\s+(?P<mode>SYSTEM|USER)\s+VALUE\b"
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

        body = strip_tsql_national_string_prefixes(
            generated_sql[body_start:body_end_match.start()]
        )
        body = self._remove_escaped_sql_punctuation(body)
        formatted_body = self._format_body(body, sqlglot, exp, SqlglotError)
        formatted_sql = (
            generated_sql[:body_start]
            + formatted_body
            + generated_sql[body_end_match.start():]
        )
        return formatted_sql

    @staticmethod
    def _remove_escaped_sql_punctuation(sql: str) -> str:
        """Remove display-escape backslashes before SQL punctuation outside literals."""
        result = []
        index = 0
        while index < len(sql):
            if sql.startswith("--", index):
                end = sql.find("\n", index + 2)
                end = len(sql) if end < 0 else end
                result.append(sql[index:end])
                index = end
                continue
            if sql.startswith("/*", index):
                end = PostgreSQLFormatter._block_comment_end(sql, index)
                result.append(sql[index:end])
                index = end
                continue
            if sql[index] in "'\"":
                quote = sql[index]
                start = index
                escaped_string = (
                    quote == "'"
                    and start > 0
                    and sql[start - 1] in "eE"
                    and (start < 2 or not (sql[start - 2].isalnum() or sql[start - 2] in "_$"))
                )
                index += 1
                while index < len(sql):
                    if escaped_string and sql[index] == "\\":
                        index += 2
                        continue
                    if sql[index] == quote:
                        if index + 1 < len(sql) and sql[index + 1] == quote:
                            index += 2
                            continue
                        index += 1
                        break
                    index += 1
                result.append(sql[start:index])
                continue
            if sql.startswith("\\--", index):
                end = sql.find("\n", index + 3)
                end = len(sql) if end < 0 else end
                result.append("--" + sql[index + 3:end])
                index = end
                continue
            if sql.startswith("\\.", index):
                result.append(".")
                index += 2
                continue
            result.append(sql[index])
            index += 1
        return "".join(result)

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
        elif kind == "ASSIGNMENT":
            assignment_match = re.match(
                r"(?is)(?P<indent>[ \t]*)(?P<target>[A-Za-z_][A-Za-z0-9_$]*)"
                r"\s*:=\s*\(\s*(?P<query>SELECT\b[\s\S]*)\)\s*;?\s*$",
                source,
            )
            if assignment_match is None:
                return source.rstrip()
            indent = assignment_match.group("indent")
            target = assignment_match.group("target")
            query = assignment_match.group("query").strip()
            pretty_query = self._render_dml(query, sqlglot, exp)
            query_indent = indent + "    "
            formatted = (
                f"{indent}{target} := (\n"
                + query_indent
                + pretty_query.replace("\n", "\n" + query_indent)
                + f"\n{indent})"
            )
        elif kind == "DYNAMIC_ASSIGNMENT":
            formatted = self._format_dynamic_sql_assignment(
                statement, indent, sqlglot
            )
        else:
            with_statement_kind = (
                self._with_statement_kind(statement)
                if kind == "WITH"
                else None
            )
            pretty_statement = self._render_dml(
                statement,
                sqlglot,
                exp,
                # WITH is only a prefix. A WITH ... INSERT must not be
                # mistaken for PL/pgSQL SELECT ... INTO when its INSERT column
                # list and SELECT projections contain commas.
                allow_plpgsql_select_into=(
                    kind == "SELECT" or with_statement_kind == "SELECT"
                ),
                allow_plpgsql_returning_into=kind
                in {"INSERT", "UPDATE", "DELETE", "MERGE", "WITH"},
            )
            formatted = indent + pretty_statement.replace(
                "\n", "\n" + indent
            )
        return formatted + (";" if semicolon else "")

    def _format_dynamic_sql_assignment(self, source: str, indent: str, sqlglot) -> str:
        """Format SQL query text and concatenation inside a PL/pgSQL assignment."""
        match = _VARIABLE_ASSIGNMENT_START.match(source)
        if match is None:
            return source.rstrip()
        target = match.group("target")
        rhs = source[match.end():].strip().rstrip(";").strip()
        rhs = self._strip_outer_parentheses(rhs)
        parts = self._split_top_level_concat(rhs)
        formatted_parts = []
        found_sql_text = False
        for part in parts:
            stripped = part.strip()
            literal = self._decode_sql_literal(stripped)
            if literal is not None and re.match(
                r"(?is)^\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b", literal
            ):
                pretty_literal = self._pretty_dynamic_sql_literal(literal, sqlglot)
                if pretty_literal is not None:
                    formatted_parts.append("'" + pretty_literal.replace("'", "''") + "'")
                    found_sql_text = True
                    continue
            try:
                expression = sqlglot.parse_one(stripped, read="postgres")
                formatted_parts.append(
                    expression.sql(
                        dialect="postgres", pretty=True, indent=4, max_text_width=100
                    )
                )
            except Exception:
                formatted_parts.append(stripped)

        if not found_sql_text:
            return source.rstrip()
        continuation = indent + "    "
        if len(formatted_parts) == 1:
            return f"{indent}{target} := {formatted_parts[0]}"
        lines = [f"{indent}{target} := {formatted_parts[0]}"]
        for part in formatted_parts[1:]:
            aligned = part.replace("\n", "\n" + continuation)
            lines.append(continuation + "|| " + aligned)
        return "\n".join(lines)

    @staticmethod
    def _decode_sql_literal(value: str) -> str | None:
        match = re.fullmatch(r"'(?P<body>(?:''|[^'])*)'", value, re.DOTALL)
        return match.group("body").replace("''", "'") if match else None

    @staticmethod
    def _strip_outer_parentheses(value: str) -> str:
        value = value.strip()
        while value.startswith("(") and value.endswith(")"):
            depth = 0
            quote = False
            closes_at_end = True
            index = 0
            while index < len(value):
                char = value[index]
                if char == "'":
                    if quote and index + 1 < len(value) and value[index + 1] == "'":
                        index += 2
                        continue
                    quote = not quote
                elif not quote and char == "(":
                    depth += 1
                elif not quote and char == ")":
                    depth -= 1
                    if depth == 0 and index != len(value) - 1:
                        closes_at_end = False
                        break
                index += 1
            if not closes_at_end or depth != 0:
                break
            value = value[1:-1].strip()
        return value

    @staticmethod
    def _split_top_level_concat(value: str) -> list[str]:
        parts = []
        start = 0
        depth = 0
        quote = False
        index = 0
        while index < len(value):
            if value[index] == "'":
                if quote and index + 1 < len(value) and value[index + 1] == "'":
                    index += 2
                    continue
                quote = not quote
            elif not quote and value[index] == "(":
                depth += 1
            elif not quote and value[index] == ")":
                depth = max(0, depth - 1)
            elif not quote and depth == 0 and value.startswith("||", index):
                parts.append(value[start:index].strip())
                start = index + 2
                index += 2
                continue
            index += 1
        parts.append(value[start:].strip())
        return [part for part in parts if part]

    @staticmethod
    def _pretty_dynamic_sql_literal(value: str, sqlglot) -> str | None:
        query = value.strip()
        marker = "__sp_migration_order_expression__"
        partial_order = re.search(r"(?is)\bORDER\s+BY\s*$", query) is not None
        candidate = query + " " + marker if partial_order else query
        try:
            expression = sqlglot.parse_one(candidate, read="postgres")
        except Exception:
            return None
        pretty = expression.sql(
            dialect="postgres", pretty=True, indent=4, max_text_width=100
        )
        if partial_order:
            pretty = re.sub(
                rf"(?is)(ORDER\s+BY)\s+{re.escape(marker)}\s*$",
                r"\1 ",
                pretty,
            )
        return pretty

    @classmethod
    def _with_statement_kind(cls, statement: str) -> str | None:
        """Return the top-level DML keyword following a WITH clause."""
        for keyword, _, _ in cls._top_level_keyword_positions(statement):
            if keyword in {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE"}:
                return keyword
        return None

    def _render_dml(
        self,
        statement: str,
        sqlglot,
        exp,
        *,
        allow_plpgsql_select_into: bool = False,
        allow_plpgsql_returning_into: bool = False,
    ) -> str:
        overriding_clause = None
        if re.match(r"(?is)^\s*INSERT\b", statement):
            overriding_match = _INSERT_OVERRIDING.search(statement)
            if overriding_match:
                overriding_clause = overriding_match.group(0)
                statement = _INSERT_OVERRIDING.sub("", statement, count=1)
        parseable_statement, old_new_returning_restores = (
            self._protect_old_new_returning(statement)
        )
        into_restore = None
        returning_into_clause = None
        if allow_plpgsql_returning_into:
            parseable_statement, returning_into_clause = (
                self._strip_plpgsql_returning_into(parseable_statement)
            )
        if allow_plpgsql_select_into:
            parseable_statement, into_restore = self._replace_plpgsql_into_targets(
                parseable_statement
            )

        parseable_statement, function_restores = self._protect_function_names(
            parseable_statement
        )

        protected, replacements = self._protect_literals(parseable_statement)
        # SQLGlot models PostgreSQL CHAR(n) casts as character-set conversion
        # nodes. Those nodes require a charset destination and fail during SQL
        # generation, even though the CAST is valid PostgreSQL. Format the
        # equivalent VARCHAR(n) form, then restore the original type spelling.
        protected, char_casts = self._protect_fixed_char_casts(protected)
        original_expression = sqlglot.parse_one(protected, read="postgres")
        expression = sqlglot.parse_one(protected, read="postgres")
        if not isinstance(
            expression,
            (exp.Delete, exp.Insert, exp.Merge, exp.Select, exp.Update),
        ):
            raise OutputFormattingError(
                "Formatter encountered a statement that is not supported DML."
            )
        formatted = expression.sql(
            dialect="postgres",
            pretty=True,
            indent=2,
            max_text_width=120,
        )
        formatted = self._restore_fixed_char_casts(formatted, char_casts)
        formatted_for_comparison = formatted
        formatted_for_comparison, _ = self._protect_fixed_char_casts(
            formatted_for_comparison
        )
        formatted_expression = sqlglot.parse_one(
            formatted_for_comparison, read="postgres"
        )
        original_canonical = original_expression.sql(dialect="postgres")
        formatted_canonical = formatted_expression.sql(dialect="postgres")
        if original_canonical != formatted_canonical:
            raise OutputFormattingError(
                "Formatting changed the parsed PostgreSQL statement; "
                "the original statement must be retained."
            )
        for placeholder, original in replacements:
            formatted = re.sub(
                re.escape(placeholder),
                lambda _: original,
                formatted,
                flags=re.IGNORECASE,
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
        if returning_into_clause is not None:
            formatted = self._attach_plpgsql_returning_into(
                formatted, returning_into_clause
            )
        for marker, clause in old_new_returning_restores:
            marker_pattern = re.compile(
                rf"\bRETURNING\s+0\s+AS\s+\"?{re.escape(marker)}\"?\s*,",
                flags=re.IGNORECASE,
            )
            if len(marker_pattern.findall(formatted)) != 1:
                raise OutputFormattingError(
                    "Could not safely restore PostgreSQL OLD/NEW RETURNING aliases."
                )
            formatted = marker_pattern.sub(lambda _: clause, formatted)
        if overriding_clause is not None:
            formatted = self._restore_insert_overriding(
                formatted, overriding_clause
            )
        return formatted

    @classmethod
    def _restore_insert_overriding(cls, statement: str, clause: str) -> str:
        """Restore INSERT's OVERRIDING clause before its VALUES or query source."""
        keywords = cls._top_level_keyword_positions(statement)
        source = next(
            (
                (start, end)
                for word, start, end in keywords
                if word in {"VALUES", "SELECT", "DEFAULT"}
            ),
            None,
        )
        if source is None:
            raise OutputFormattingError(
                "Could not restore INSERT OVERRIDING before its source clause."
            )
        start, _ = source
        return (
            statement[:start].rstrip()
            + "\n"
            + clause
            + "\n"
            + statement[start:].lstrip()
        )

    @staticmethod
    def _protect_old_new_returning(
        statement: str,
    ) -> tuple[str, list[tuple[str, str]]]:
        """Hide PostgreSQL 18+ RETURNING aliases while SQLGlot formats a query."""
        pattern = re.compile(
            r"\bRETURNING\s+WITH\s*\(\s*OLD\s+AS\s+"
            r"(?P<old>\"(?:\"\"|[^\"])+\"|[A-Za-z_][A-Za-z0-9_$]*)\s*,\s*"
            r"NEW\s+AS\s+"
            r"(?P<new>\"(?:\"\"|[^\"])+\"|[A-Za-z_][A-Za-z0-9_$]*)\s*\)",
            flags=re.IGNORECASE,
        )
        restores: list[tuple[str, str]] = []

        def replace(match: re.Match[str]) -> str:
            marker = f"__spmig_old_new_returning_{len(restores)}"
            while marker.casefold() in statement.casefold():
                marker = "_" + marker
            restores.append((
                marker,
                f"RETURNING WITH (OLD AS {match.group('old')}, "
                f"NEW AS {match.group('new')})",
            ))
            return f"RETURNING 0 AS {marker},"

        return pattern.sub(replace, statement), restores

    @staticmethod
    def _protect_fixed_char_casts(statement: str) -> tuple[str, list[str]]:
        """Use VARCHAR(n) while formatting PostgreSQL CAST(... AS CHAR(n))."""
        casts = []

        def replace(match):
            casts.append(match.group("length"))
            return f"{match.group('as')}VARCHAR{match.group('length')}"

        protected = re.sub(
            r"(?i)(?P<as>\bAS\s+)CHAR(?P<length>\s*\(\s*\d+\s*\))",
            replace,
            statement,
        )
        return protected, casts

    @staticmethod
    def _restore_fixed_char_casts(statement: str, casts: list[str]) -> str:
        for length in casts:
            statement, count = re.subn(
                rf"(?i)(\bAS\s+)VARCHAR\s*\(\s*{re.escape(length.strip(' ()'))}\s*\)",
                lambda match: f"{match.group(1)}CHAR{length}",
                statement,
                count=1,
            )
            if count != 1:
                raise OutputFormattingError(
                    "Could not safely restore a fixed-length CHAR cast after formatting."
                )
        return statement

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
    def _strip_plpgsql_returning_into(
        cls, statement: str
    ) -> tuple[str, str | None]:
        """Strip trailing PL/pgSQL RETURNING ... INTO [STRICT] targets before SQLGlot."""
        keywords = cls._top_level_keyword_positions(statement)
        returning = next(
            (
                (start, end)
                for word, start, end in reversed(keywords)
                if word == "RETURNING"
            ),
            None,
        )
        if returning is None:
            return statement, None
        _, returning_end = returning
        into = next(
            (
                (start, end)
                for word, start, end in keywords
                if start > returning_end and word == "INTO"
            ),
            None,
        )
        if into is None:
            return statement, None
        into_start, into_end = into
        if not statement[into_end:].strip():
            return statement, None
        return statement[:into_start].rstrip(), statement[into_start:].strip()

    @classmethod
    def _attach_plpgsql_returning_into(
        cls, formatted: str, returning_into_clause: str
    ) -> str:
        keywords = cls._top_level_keyword_positions(formatted)
        returning = next(
            (
                (start, end)
                for word, start, end in reversed(keywords)
                if word == "RETURNING"
            ),
            None,
        )
        if returning is None:
            raise OutputFormattingError(
                "Could not safely restore PL/pgSQL RETURNING INTO targets."
            )
        _, returning_end = returning
        separator = "\n" if "\n" in formatted[returning_end:] else " "
        return formatted.rstrip() + separator + returning_into_clause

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
                        open_match = _OPEN_STATEMENT.match(body, token_start)
                        if open_match and not re.match(
                            r"(?is)\s+EXECUTE\b", body[open_match.end():]
                        ):
                            end = self._statement_end(body, token_start)
                            return line_start, end, "OPEN"
                    elif _SCALAR_SUBQUERY_ASSIGNMENT_START.match(
                        body[token_start:]
                    ):
                        end = self._statement_end(body, token_start)
                        return line_start, end, "ASSIGNMENT"
                    elif _VARIABLE_ASSIGNMENT_START.match(body[token_start:]):
                        end = self._statement_end(body, token_start)
                        return line_start, end, "DYNAMIC_ASSIGNMENT"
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
