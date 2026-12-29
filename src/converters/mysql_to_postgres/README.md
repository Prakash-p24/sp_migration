# MySQL to PostgreSQL converter

This directory is the planned home for MySQL-to-PostgreSQL IR conversion. The current files define converter class names and intended responsibilities, but their `convert` methods raise `NotImplementedError`. This direction is therefore a scaffold, not a working migration path yet.

## Intended flow

```mermaid
flowchart TD
    A[MySQL procedure IR] --> B[MySQLProcedureConverter]
    B --> C[Map data types]
    B --> D[Map expressions]
    B --> E[Convert statements]
    C --> F[PostgreSQL-target procedure IR]
    D --> F
    E --> F
    F --> G[PostgreSQL generator]
```

### Example of the intended process

For a MySQL procedure containing an `INT` parameter and a `SELECT`, the future converter would ask `MySQLDataTypeConverter` to map the parameter type, `MySQLStatementConverter` to convert the query statement, and `MySQLExpressionConverter` to convert expressions inside it. The resulting PostgreSQL-target IR would then be passed to the PostgreSQL generator. At present, those conversion steps are not implemented, so this is an intended flow rather than a working example.

## Files and responsibilities

| File | Intended purpose | Current status and simple example |
| --- | --- | --- |
| `__init__.py` | Marks the directory as a Python package. | Package marker only; importing the package does not convert SQL. |
| `procedure_converter.py` | Coordinate conversion of a MySQL procedure IR. | Not implemented. Intended: a MySQL procedure IR → PostgreSQL procedure IR. |
| `datatype_converter.py` | Map MySQL data types to PostgreSQL data types. | Not implemented. Intended: `INT` → `INTEGER`. |
| `expression_converter.py` | Map MySQL expressions to PostgreSQL expressions. | Not implemented. Intended: MySQL `IFNULL(a, b)` → PostgreSQL `COALESCE(a, b)`. |
| `statement_converter.py` | Map MySQL statements to PostgreSQL statements. | Not implemented. Intended: convert a MySQL `SET` or `SELECT` statement to PostgreSQL statement IR. |

## Important note

The diagram describes the planned responsibilities only. Do not use this module for actual MySQL-to-PostgreSQL conversion until its methods are implemented.
