# SQL converters

This folder contains the code that changes a procedure represented in the project's shared intermediate form (IR) into a target-database IR. The parsers and visitors create the input IR; the generators later turn the converted IR into SQL text.

## Conversion modules

| Module | Direction | Status |
| --- | --- | --- |
| [`mssql_to_postgres`](mssql_to_postgres/README.md) | Microsoft SQL Server to PostgreSQL | Implemented conversion path with database mappings and specialized rewrites. |
| [`postgres_to_mssql`](postgres_to_mssql/README.md) | PostgreSQL to Microsoft SQL Server | Implemented conversion path with reverse database mappings and specialized rewrites. |
| [`mysql_to_postgres`](mysql_to_postgres/README.md) | MySQL to PostgreSQL | Converter classes are placeholders; their `convert` methods currently raise `NotImplementedError`. |

## Shared files

- `base_converter.py` defines the abstract `BaseConverter.convert(node)` interface. Example: a subclass implements `convert(procedure_ir)` and returns target IR.
- `__init__.py` marks this directory as the `src.converters` Python package. Example: it allows Python imports under `src.converters.*`.

## Overall flow

```mermaid
flowchart LR
    A[Source SQL] --> B[Source parser]
    B --> C[Source visitor builds shared IR]
    C --> D[Direction-specific converter]
    D --> E[Target IR]
    E --> F[Target SQL generator]
```

The direction-specific READMEs describe what happens inside each converter and show an example flow.
