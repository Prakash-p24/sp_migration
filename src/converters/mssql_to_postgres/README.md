# Microsoft SQL Server to PostgreSQL converter

This module maps a SQL Server procedure IR into PostgreSQL-target IR. In everyday terms, it reads the procedure's parameters, variables, and statements; applies database conversion rules; rewrites SQL Server-specific constructs where supported; and records warnings for cases that need review. A separate generator renders the result as PostgreSQL SQL.

## How conversion works

```mermaid
flowchart TD
    A[SQL Server procedure IR] --> B[MSSQLProcedureConverter]
    B --> C[Load type, function, syntax, and construct rules]
    C --> D[Map parameter and variable types/defaults]
    D --> E[MSSQLStatementConverter walks statements]
    E --> F[SQLGlot plus query, function, JSON, and dynamic SQL handlers]
    F --> G[Apply configured statement actions and collect warnings]
    G --> H[PostgreSQL-target IR]
    H --> I[PostgreSQL generator outside this module]
```

### Example

Input procedure fragment:

```sql
CREATE PROCEDURE dbo.ReadClock AS
BEGIN
    SELECT GETDATE() AS created_at;
END;
```

The parser and visitor first create procedure IR. `MSSQLProcedureConverter` loads the `GETDATE()` database rule, then the statement and expression translation path rewrites the call to PostgreSQL's current-time expression. The converter returns target IR; the generator later renders that IR as PostgreSQL SQL.

## Files and responsibilities

| File | Purpose and operations handled | Simple example |
| --- | --- | --- |
| `__init__.py` | Marks the directory as a Python package; it does not currently define public exports. | No SQL rewrite; Python can locate `src.converters.mssql_to_postgres`. |
| `procedure_converter.py` | Loads database rules, maps procedure parameters/declarations/statements, applies configured actions, and records warnings. | Procedure IR containing `GETDATE()` → target IR containing its mapped PostgreSQL expression. |
| `datatype_converter.py` | Applies loaded SQL Server-to-PostgreSQL type mappings and preserves type arguments. | `INT` → `INTEGER` (when that database mapping is loaded). |
| `expression_converter.py` | Converts expression IR, variable references, operators, defaults, and nested SQL fragments. | `@total + 1` → `total + 1` (using the procedure's variable-name mapping). |
| `statement_converter.py` | Converts assignments, queries, DML, declarations, and other common statement IR; delegates special cases. | `SET @count = 1` → PostgreSQL assignment `count := 1`. |
| `statement_handlers.py` | Applies database-configured mapping actions, identity/sequence behavior, guards, and injected declarations. | A configured row-count action for `@@ROWCOUNT` → PostgreSQL row-count diagnostic logic. |
| `sqlglot_transpiler.py` | Translates embedded T-SQL statements/expressions and applies type, function, operator, query rewrites, and safety checks. | `SELECT TOP (1) id FROM items` → `SELECT id FROM items LIMIT 1`. |
| `query_handlers.py` | Rewrites joined DML, updatable CTEs, `PIVOT`/`UNPIVOT`, and sampling constructs. | `DELETE t FROM t JOIN s ON ...` → PostgreSQL `DELETE FROM t USING s WHERE ...`. |
| `function_handlers.py` | Implements SQL Server built-in function rewrites selected and configured by database metadata. | `GETDATE()` → `CURRENT_TIMESTAMP` (according to the loaded mapping). |
| `json_handler.py` | Renders structured `OPENJSON` sources into PostgreSQL JSONB-oriented query expressions using configured rules. | `OPENJSON(json) WITH (name NVARCHAR(50))` → a configured PostgreSQL JSONB record source. |
| `dynamic_sql.py` | Parses `sp_executesql`, parameter definitions, SQL literals, temporary-table references, and sequence expressions. | `@id` inside a dynamic SQL string → `$1` with its value passed through `USING`. |

## Important notes

- Mapping rules come from the database. A missing or ambiguous rule can result in a warning or an unsupported construct rather than a safe conversion.
- The returned value is target IR, not final PostgreSQL SQL text.
