# Migration Engine Architecture

The engine follows this flow for each registered source-to-target pair:

`Source SQL -> Source Parser -> Source Visitor -> Common IR -> Pair Converter -> Target Generator -> Target Formatter -> Output`

- `grammar/`: editable ANTLR grammar sources.
- `generated/`: ANTLR Python modules and required runtime support classes; do not hand-edit generated parser modules.
- `parsers/`: dialect-specific adapters around generated parsers.
- `visitors/`: parse-tree and procedural-body traversal that creates common IR.
- `ir/`: database-neutral procedure, declaration, expression, and statement nodes.
- `converters/`: directional source-to-target transformations and mapping handlers.
- `generators/`: target-specific procedure SQL rendering.
- `formatters/`: target-specific output formatting.
- `core/`: source/target path selection, orchestration, and migration-history handling.

For each request, the pipeline builds a registry using the requested source
and target dialects. It selects the parser and visitor by source dialect, the
converter by source/target pair, and the generator by target dialect. This
lets multiple source dialects share a target generator.

The complete registered conversion path is currently MSSQL/T-SQL to
PostgreSQL. PostgreSQL grammar, parsing, and initial IR extraction are now
available for PostgreSQL procedures; the PL/pgSQL visitor recognizes common
blocks, declarations, conditions, loops, exceptions, and statements while
retaining unhandled syntax as unsupported IR. PostgreSQL-to-MSSQL conversion
is not complete until its pair converter, MSSQL generator, and formatter are
implemented and registered. MySQL parsing and conversion remain placeholders.
