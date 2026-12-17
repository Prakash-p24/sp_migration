"""Format generated T-SQL statements while preserving procedure structure."""

import re

from src.formatters.base import BaseOutputFormatter, OutputFormattingError


_DML_KEYWORDS = {"DELETE", "INSERT", "MERGE", "SELECT", "UPDATE", "WITH"}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_FUNCTION_SYNTAX = {
    "CAST", "CONVERT", "TRY_CAST", "TRY_CONVERT", "VALUES", "IN", "EXISTS",
    "OVER", "CONTAINS", "FREETEXT",
}
_TYPE_NAMES = {
    "BIGINT", "BINARY", "BIT", "CHAR", "DATE", "DATETIME", "DATETIME2",
    "DATETIMEOFFSET", "DECIMAL", "FLOAT", "IMAGE", "INT", "MONEY",
    "NCHAR", "NTEXT", "NUMERIC", "NVARCHAR", "REAL", "SMALLDATETIME",
    "SMALLINT", "SMALLMONEY", "SQL_VARIANT", "TEXT", "TIME", "TIMESTAMP",
    "TINYINT", "UNIQUEIDENTIFIER", "VARBINARY", "VARCHAR", "XML",
    "GEOGRAPHY", "GEOMETRY", "VECTOR", "JSON", "CURSOR", "TABLE",
    "ROWVERSION", "HIERARCHYID",
}
_CURSOR_DECLARATION = re.compile(
    r"(?is)^\s*DECLARE\s+(?:\[(?:[^\]]|\]\])+\]|[A-Za-z_][\w$]*)"
    r"\s+CURSOR\b[\s\S]*?\bFOR\s+(?P<query>(?:SELECT|WITH)\b)"
)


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
            statement = self._next_dml_statement(generated_sql, cursor)
            if statement is None:
                break
            start, end, kind = statement
            source = generated_sql[start:end]
            try:
                if kind == "CURSOR":
                    match = _CURSOR_DECLARATION.search(source)
                    if match is None:
                        raise OutputFormattingError(
                            "Could not identify the query in a T-SQL cursor declaration."
                        )
                    formatted = self._format_cursor_declaration(
                        source, match, sqlglot, exp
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
        protected, restores = self._protect_function_names(statement)

        original = sqlglot.parse_one(protected, read="tsql")
        if not isinstance(
            original,
            (
                exp.Delete,
                exp.Insert,
                exp.Merge,
                exp.Select,
                exp.Update,
                exp.Union,
                exp.Intersect,
                exp.Except,
            ),
        ):
            raise OutputFormattingError(
                "Formatter encountered a statement that is not supported DML."
            )
        formatted = original.sql(
            dialect="tsql", pretty=True, indent=4, max_text_width=120
        )
        reparsed = sqlglot.parse_one(formatted, read="tsql")
        if original.sql(dialect="tsql") != reparsed.sql(dialect="tsql"):
            raise OutputFormattingError(
                "Formatting changed the parsed T-SQL statement; "
                "the original statement must be retained."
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

        formatted = formatted.replace("\n", "\n" + indent)
        return indent + formatted + (";" if semicolon else "")

    def _format_cursor_declaration(self, source: str, match, sqlglot, exp) -> str:
        indent_match = re.match(r"[ \t]*", source)
        indent = indent_match.group(0) if indent_match else ""
        query_start = match.start("query")
        prefix = source[:query_start].rstrip()
        query = source[query_start:].strip()
        formatted_query = self._format_statement(query, sqlglot, exp)
        continuation = indent + "    "
        return prefix + "\n" + continuation + formatted_query.replace(
            "\n", "\n" + continuation
        )

    @classmethod
    def _protect_function_names(cls, statement: str) -> tuple[str, list[tuple[str, str]]]:
        """Mask function names while SQLGlot formats so it cannot rename them."""
        marker_prefix = "__sp_migration_mssql_format_function_"
        while marker_prefix.casefold() in statement.casefold():
            marker_prefix = "_" + marker_prefix

        pieces = []
        restores: list[tuple[str, str]] = []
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

            char = statement[index]
            if char == "'":
                end = cls._quoted_end(statement, index, "'")
                pieces.append(statement[index:end])
                index = end
                continue
            if char == "[":
                end = cls._bracket_identifier_end(statement, index)
                original = statement[index:end]
                lookahead = end
                while lookahead < len(statement) and statement[lookahead].isspace():
                    lookahead += 1
                name = original[1:-1].replace("]]", "]")
                if lookahead < len(statement) and statement[lookahead] == "(":
                    if cls._looks_like_type(statement, index, name):
                        pieces.append(original)
                        index = end
                        continue
                    replacement, restore = cls._function_marker(
                        name, original, marker_prefix, restores
                    )
                    pieces.append(replacement)
                    index = end
                    continue
                pieces.append(original)
                index = end
                continue
            if char == '"':
                end = cls._quoted_end(statement, index, '"')
                original = statement[index:end]
                lookahead = end
                while lookahead < len(statement) and statement[lookahead].isspace():
                    lookahead += 1
                name = original[1:-1].replace('""', '"')
                if lookahead < len(statement) and statement[lookahead] == "(":
                    if cls._looks_like_type(statement, index, name):
                        pieces.append(original)
                        index = end
                        continue
                    replacement, restore = cls._function_marker(
                        name, original, marker_prefix, restores
                    )
                    pieces.append(replacement)
                    index = end
                    continue
                pieces.append(original)
                index = end
                continue

            match = _IDENTIFIER.match(statement, index)
            if match:
                original = match.group(0)
                lookahead = match.end()
                while lookahead < len(statement) and statement[lookahead].isspace():
                    lookahead += 1
                if lookahead < len(statement) and statement[lookahead] == "(":
                    if cls._looks_like_type(statement, index, original):
                        pieces.append(original)
                        index = match.end()
                        continue
                    replacement, restore = cls._function_marker(
                        original, original, marker_prefix, restores
                    )
                    pieces.append(replacement)
                else:
                    pieces.append(original)
                index = match.end()
                continue

            pieces.append(char)
            index += 1

        return "".join(pieces), restores

    @staticmethod
    def _looks_like_type(statement: str, start: int, name: str) -> bool:
        if name.strip('[]"').upper() in _TYPE_NAMES:
            return True
        prefix = statement[:start].rstrip()
        return bool(
            re.search(r"(?is)\bAS\s*$", prefix)
            or re.search(r"(?is)\b(?:CONVERT|TRY_CONVERT)\s*\(\s*$", prefix)
        )

    @staticmethod
    def _function_marker(
        name: str,
        original: str,
        marker_prefix: str,
        restores: list[tuple[str, str]],
    ) -> tuple[str, str | None]:
        if name.strip('[]"').upper() in _FUNCTION_SYNTAX | _TYPE_NAMES:
            return original, None
        marker = f"{marker_prefix}{len(restores)}"
        restores.append((marker, original))
        return marker, original

    def _next_dml_statement(self, sql: str, offset: int):
        index = offset
        line_start = sql.rfind("\n", 0, offset) + 1
        while index < len(sql):
            if index == line_start:
                token_start = index
                while token_start < len(sql) and sql[token_start] in " \t":
                    token_start += 1
                match = _IDENTIFIER.match(sql, token_start)
                if match and match.group(0).upper() in _DML_KEYWORDS:
                    end = self._statement_end(sql, token_start)
                    return line_start, end, "DML"
                if match and match.group(0).upper() == "DECLARE":
                    end = self._statement_end(sql, token_start)
                    candidate = sql[line_start:end]
                    if _CURSOR_DECLARATION.search(candidate):
                        return line_start, end, "CURSOR"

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
