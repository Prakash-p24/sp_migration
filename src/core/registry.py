"""Resolve migration components by source and target dialect."""

from dataclasses import dataclass
from typing import Any, Callable


ComponentFactory = Callable[[], Any]


def _dialect_name(value: str) -> str:
    normalized = value.strip().lower()
    if not normalized:
        raise ValueError("Dialect name cannot be empty.")
    return normalized


@dataclass(frozen=True)
class MigrationPath:
    """Resolved component factories for one source-to-target pair."""

    parser_factory: ComponentFactory
    visitor_factory: ComponentFactory
    converter_factory: ComponentFactory
    generator_factory: ComponentFactory


class ComponentRegistry:
    """Store reusable source, target, and pair-specific components."""

    def __init__(self):
        self._parsers: dict[str, ComponentFactory] = {}
        self._visitors: dict[str, ComponentFactory] = {}
        self._converters: dict[tuple[str, str], ComponentFactory] = {}
        self._generators: dict[str, ComponentFactory] = {}

    def register_parser(self, dialect: str, factory: ComponentFactory) -> None:
        self._parsers[_dialect_name(dialect)] = factory

    def register_visitor(self, dialect: str, factory: ComponentFactory) -> None:
        self._visitors[_dialect_name(dialect)] = factory

    def register_converter(
        self,
        source_dialect: str,
        target_dialect: str,
        factory: ComponentFactory,
    ) -> None:
        key = (_dialect_name(source_dialect), _dialect_name(target_dialect))
        self._converters[key] = factory

    def register_generator(self, dialect: str, factory: ComponentFactory) -> None:
        self._generators[_dialect_name(dialect)] = factory

    def get_path(self, source_dialect: str, target_dialect: str) -> MigrationPath | None:
        source = _dialect_name(source_dialect)
        target = _dialect_name(target_dialect)
        parser = self._parsers.get(source)
        visitor = self._visitors.get(source)
        converter = self._converters.get((source, target))
        generator = self._generators.get(target)
        if (
            parser is None
            or visitor is None
            or converter is None
            or generator is None
        ):
            return None
        return MigrationPath(
            parser_factory=parser,
            visitor_factory=visitor,
            converter_factory=converter,
            generator_factory=generator,
        )
