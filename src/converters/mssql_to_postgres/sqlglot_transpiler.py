"""Translate individual embedded T-SQL DML statements with SQLGlot."""

from __future__ import annotations


class SQLFragmentTranslationError(ValueError):
    """Raised when SQLGlot cannot safely translate a SQL fragment."""


def transpile_tsql_statement_to_postgres(
    sql: str,
    statement_kind: str,
    variable_names: dict[str, str] | None = None,
) -> str:
    """Parse one supported T-SQL DML statement and render PostgreSQL syntax.

    Stored procedure structure is intentionally handled by our IR/generator;
    SQLGlot is only used for SELECT/INSERT/UPDATE/DELETE statement fragments.
    """
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate T-SQL query fragments. Install project dependencies."
        ) from exc

    try:
        parsed = sqlglot.parse_one(sql, read="tsql")
    except Exception as exc:
        raise SQLFragmentTranslationError(f"SQLGlot could not parse the T-SQL statement: {exc}") from exc

    expected_types = {
        "select": exp.Query,
        "insert": exp.Insert,
        "update": exp.Update,
        "delete": exp.Delete,
    }
    expected_type = expected_types.get(statement_kind.lower())
    if expected_type is None:
        raise SQLFragmentTranslationError(
            f"SQLGlot translation is not enabled for {statement_kind!r} statements."
        )
    if not isinstance(parsed, expected_type):
        raise SQLFragmentTranslationError(
            f"Expected a {statement_kind.upper()} statement, but SQLGlot parsed "
            f"{type(parsed).__name__}."
        )

    variable_names = {
        (name[1:] if name.startswith("@") else name).casefold(): target
        for name, target in (variable_names or {}).items()
    }

    def map_variables(expression):
        if isinstance(expression, exp.SessionParameter):
            raise SQLFragmentTranslationError(
                f"SQL Server system variable {expression.sql(dialect='tsql')} "
                "has no PostgreSQL procedure-variable mapping."
            )
        if not isinstance(expression, exp.Parameter):
            return expression

        source_name = expression.this.name
        source_name = source_name.removeprefix("@")
        target_name = variable_names.get(source_name.casefold())
        if target_name is None:
            raise SQLFragmentTranslationError(
                f"SQL Server variable @{source_name} is not declared "
                "as a procedure parameter or local variable in the IR."
            )
        return exp.column(target_name)

    try:
        parsed = parsed.transform(map_variables)
    except SQLFragmentTranslationError:
        raise
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not map procedure variables: {exc}"
        ) from exc

    try:
        return parsed.sql(
            dialect="postgres",
            unsupported_level=ErrorLevel.RAISE,
        ).rstrip().rstrip(";")
    except Exception as exc:
        raise SQLFragmentTranslationError(
            f"SQLGlot could not generate PostgreSQL for the statement: {exc}"
        ) from exc
