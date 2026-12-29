"""Lookup of output formatters by target SQL dialect."""

from src.formatters.base import BaseOutputFormatter, OutputFormattingError
from src.formatters.postgres import PostgreSQLFormatter
from src.formatters.mssql import MSSQLFormatter


class OutputFormatterRegistry:
    def __init__(self):
        self._formatters: dict[str, BaseOutputFormatter] = {}

    def register(self, target_dialect: str, formatter: BaseOutputFormatter) -> None:
        key = target_dialect.strip().lower()
        if not key:
            raise ValueError("Target dialect for an output formatter cannot be empty.")
        self._formatters[key] = formatter

    def get(self, target_dialect: str) -> BaseOutputFormatter:
        key = target_dialect.strip().lower()
        try:
            return self._formatters[key]
        except KeyError as exc:
            raise OutputFormattingError(
                f"No output formatter is registered for target dialect {target_dialect!r}."
            ) from exc


output_formatter_registry = OutputFormatterRegistry()
output_formatter_registry.register("postgres", PostgreSQLFormatter())
output_formatter_registry.register("mssql", MSSQLFormatter())
