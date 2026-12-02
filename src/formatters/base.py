"""Base types for target-dialect output formatters."""

from abc import ABC, abstractmethod


class OutputFormattingError(ValueError):
    """Raised when generated SQL cannot be formatted safely."""


class BaseOutputFormatter(ABC):
    @abstractmethod
    def format(self, generated_sql: str) -> str:
        """Format generated SQL for this formatter's target dialect."""
        raise NotImplementedError
