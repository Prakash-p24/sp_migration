"""Translate individual embedded T-SQL statements with SQLGlot."""

from __future__ import annotations


class SQLFragmentTranslationError(ValueError):
    """Raised when SQLGlot cannot safely translate a SQL fragment."""


def transpile_tsql_statement_to_postgres(
    sql: str,
    statement_kind: str | None = None,
    variable_names: dict[str, str] | None = None,
    statement_intent: str | None = None,
) -> str:
    """Parse one T-SQL statement and render PostgreSQL syntax.

    Stored procedure structure is intentionally handled by our IR/generator;
    SQLGlot is only used for embedded DML statement fragments.
    """
    try:
        import sqlglot
        from sqlglot import exp
        from sqlglot.errors import ErrorLevel
    except ImportError as exc:  # pragma: no cover - dependency/configuration failure
        raise SQLFragmentTranslationError(
            "SQLGlot is required to translate T-SQL query fragments. Install project dependencies."
        ) from exc

    # Parse a list so a fragment containing multiple statements is never
    # silently truncated to its first statement.
    try:
        parsed_statements = [item for item in sqlglot.parse(sql, read="tsql") if item is not None]
    except Exception as exc:
        raise SQLFragmentTranslationError(f"SQLGlot could not parse the T-SQL statement: {exc}") from exc
    if len(parsed_statements) != 1:
        raise SQLFragmentTranslationError("Expected exactly one embedded SQL statement.")
    parsed = parsed_statements[0]

    expected_types = {
        "select": exp.Query,
        "insert": exp.Insert,
        "update": exp.Update,
        "delete": exp.Delete,
        "merge": exp.Merge,
    }
    expected_type = expected_types.get(statement_kind.lower()) if statement_kind else None
    if statement_kind and expected_type is None:
        raise SQLFragmentTranslationError(
            f"SQLGlot translation is not enabled for {statement_kind!r} statements."
        )
    if expected_type is not None and not isinstance(parsed, expected_type):
        raise SQLFragmentTranslationError(
            f"Expected a {statement_kind.upper()} statement, but SQLGlot parsed "
            f"{type(parsed).__name__}."
        )

    # A general SQL clause can be handed to this path only when it is a single
    # statement that does not return rows. SELECT and DML RETURNING need
    # procedure-level handling (cursor/INTO), so never emit them as bare SQL.
    if statement_kind is None and not isinstance(parsed, (exp.DDL, exp.DML)):
        raise SQLFragmentTranslationError(
            "SQLGlot did not identify this as a translatable DDL or DML statement."
        )
    if parsed.args.get("returning"):
        raise SQLFragmentTranslationError(
            "A statement with RETURNING needs explicit procedure-level handling."
        )

    if (
        statement_kind is not None
        and statement_kind.lower() == "select"
        and statement_intent == "INTO_TABLE"
        and not (isinstance(parsed, exp.Select) and parsed.args.get("into"))
    ):
        raise SQLFragmentTranslationError(
            "SQLGlot did not preserve the SELECT INTO table target."
        )
    if (
        statement_kind is not None
        and statement_kind.lower() == "select"
        and statement_intent == "INTO_TABLE"
    ):
        into = parsed.args["into"]
        target_table = into.find(exp.Table)
        if target_table and target_table.name.startswith("#"):
            target_table.set("this", exp.to_identifier(target_table.name[1:]))
            into.set("temporary", True)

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
