"""ANTLR parser adapter for PostgreSQL SQL and routine definitions."""

from antlr4 import CommonTokenStream, InputStream
from antlr4.error.ErrorListener import ErrorListener

from src.generated.postgres.PostgreSQLLexer import PostgreSQLLexer
from src.generated.postgres.PostgreSQLParser import PostgreSQLParser as PostgreSQLGrammarParser
from src.parsers.base_parser import BaseParser


class PostgreSQLParseError(ValueError):
    """Raised when PostgreSQL input has lexer or parser errors."""


class _CollectingErrorListener(ErrorListener):
    def __init__(self, phase: str):
        self.phase = phase
        self.errors: list[dict[str, int | str]] = []

    def syntaxError(self, recognizer, offendingSymbol, line, column, msg, e):
        self.errors.append({
            "phase": self.phase,
            "line": line,
            "column": column,
            "message": msg,
        })


class PostgreSQLParser(BaseParser):
    """Adapter around the generated PostgreSQL lexer and parser."""

    def parse(self, sql: str):
        if not sql or not sql.strip():
            raise ValueError("SQL input must not be empty.")

        lexer_errors = _CollectingErrorListener("lexer")
        lexer = PostgreSQLLexer(InputStream(sql))
        lexer.removeErrorListeners()
        lexer.addErrorListener(lexer_errors)

        tokens = CommonTokenStream(lexer)
        parser_errors = _CollectingErrorListener("parser")
        parser = PostgreSQLGrammarParser(tokens)
        parser.removeErrorListeners()
        parser.addErrorListener(parser_errors)
        tree = parser.root()

        errors = [*lexer_errors.errors, *parser_errors.errors]
        if errors:
            raise PostgreSQLParseError(f"PostgreSQL parsing failed: {errors}")
        return tree

    def get_procedure_names(self, tree) -> list[str]:
        """Return procedure names found in a successfully parsed script."""
        from src.generated.postgres.PostgreSQLParser import PostgreSQLParser as Grammar

        names = []
        for context in self._walk(tree):
            if isinstance(context, Grammar.CreatefunctionstmtContext) and context.PROCEDURE():
                names.append(context.func_name().getText())
        return names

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
