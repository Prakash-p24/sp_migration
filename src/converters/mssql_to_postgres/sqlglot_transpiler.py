"""Translate one embedded T-SQL statement to PostgreSQL with SQLGlot."""

from __future__ import annotations

import re


class SQLFragmentTranslationError(ValueError):
    """Raised when SQLGlot cannot safely translate a SQL fragment."""


_VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def transpile_tsql_statement_to_postgres(
    sql: str,
    statement_kind: str | None = None,
    variable_names: dict[str, str] | None = None,
) -> str:
    """Transpile a complete embedded statement, never a procedure body.

    ``statement_kind`` is omitted only for an IR node ANTLR could not classify.
    Such nodes retain the prior guard that only SQLGlot DDL/DML expressions are
    emitted as statements.
    """
    try:
        import sqlglot
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate T-SQL query fragments. Install project dependencies."
        ) from exc

    if statement_kind is None:
        _ensure_generic_statement_is_dml(sql)

    sql_with_variables = _map_declared_variables(sql, variable_names or {})
    try:
        statements = sqlglot.transpile(
            sql_with_variables,
            read="tsql",
            write="postgres",
            unsupported_level=ErrorLevel.RAISE,
        )
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not translate the T-SQL statement: {exc}"
        ) from exc

    if len(statements) != 1 or not statements[0].strip():
        raise SQLFragmentTranslationError(
            "Expected exactly one embedded SQL statement."
        )
    postgres_sql = statements[0].strip().rstrip(";").rstrip()
    if statement_kind and statement_kind.lower() in {"insert", "update", "delete", "merge"}:
        _ensure_no_unhandled_returning(postgres_sql)
    return postgres_sql


def _ensure_generic_statement_is_dml(sql: str) -> None:
    """Keep unmapped IR nodes from emitting SQLGlot's pass-through commands."""
    try:
        import sqlglot
        from sqlglot import exp

        expressions = [item for item in sqlglot.parse(sql, read="tsql") if item is not None]
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not parse the T-SQL statement: {exc}"
        ) from exc

    if len(expressions) != 1 or not isinstance(expressions[0], (exp.DDL, exp.DML)):
        raise SQLFragmentTranslationError(
            "SQLGlot did not identify this as a translatable DDL or DML statement."
        )
    if expressions[0].args.get("returning"):
        raise SQLFragmentTranslationError(
            "A statement with RETURNING needs explicit procedure-level handling."
        )


def _ensure_no_unhandled_returning(postgres_sql: str) -> None:
    """PL/pgSQL needs an INTO target for DML that returns rows."""
    try:
        import sqlglot

        expression = sqlglot.parse_one(postgres_sql, read="postgres")
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not check the translated DML statement: {exc}"
        ) from exc
    if expression and expression.args.get("returning"):
        raise SQLFragmentTranslationError(
            "A statement with RETURNING needs explicit procedure-level handling."
        )


def _map_declared_variables(sql: str, variable_names: dict[str, str]) -> str:
    """Replace only declared T-SQL variables, leaving strings/comments intact."""
    names = {
        (source[1:] if source.startswith("@") else source).casefold(): target
        for source, target in variable_names.items()
    }
    result: list[str] = []
    index = 0
    while index < len(sql):
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            end = len(sql) if end < 0 else end
            result.append(sql[index:end])
            index = end
            continue

        if sql.startswith("/*", index):
            end = _block_comment_end(sql, index)
            result.append(sql[index:end])
            index = end
            continue

        char = sql[index]
        if char in "'\"[":
            end = _quoted_end(sql, index, "]" if char == "[" else char)
            result.append(sql[index:end])
            index = end
            continue

        if sql.startswith("@@", index):
            raise SQLFragmentTranslationError(
                "SQL Server system variables need explicit PostgreSQL handling."
            )

        if char == "@":
            match = _VARIABLE_NAME.match(sql, index + 1)
            if match:
                source_name = match.group(0)
                target_name = names.get(source_name.casefold())
                if target_name is None:
                    raise SQLFragmentTranslationError(
                        f"SQL Server variable @{source_name} is not declared "
                        "as a procedure parameter or local variable in the IR."
                    )
                result.append(target_name)
                index = match.end()
                continue

        result.append(char)
        index += 1

    return "".join(result)


def _quoted_end(sql: str, start: int, closing: str) -> int:
    """Return the position after a quoted string or identifier."""
    index = start + 1
    while index < len(sql):
        if sql[index] == closing:
            if index + 1 < len(sql) and sql[index + 1] == closing:
                index += 2
                continue
            return index + 1
        index += 1
    return len(sql)


def _block_comment_end(sql: str, start: int) -> int:
    """Consume a possibly nested T-SQL block comment."""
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
