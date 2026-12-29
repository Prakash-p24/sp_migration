# PostgreSQL to Microsoft SQL Server converter

This module maps PostgreSQL procedure IR into SQL Server-target IR. It uses reverse database mappings for types, functions, and control-flow/error constructs. Specialized code handles SQL structures that need more than a name substitution. A separate MSSQL generator renders the resulting IR as T-SQL.

## How conversion works

```mermaid
flowchart TD
    A[PostgreSQL procedure IR] --> B[PostgreSQLProcedureConverter]
    B --> C[Load reverse database rules]
    C --> D[Map parameter, variable, and default types]
    D --> E[PostgreSQLStatementConverter walks statements]
    E --> F[Control-flow, function, JSON, dynamic SQL, and query rewrites]
    F --> G[Collect warnings and mapping details]
    G --> H[MSSQL-target IR]
    H --> I[MSSQL generator outside this module]
```

### Example

Input fragment:

```sql
CREATE PROCEDURE public.ReadClock()
LANGUAGE plpgsql
AS $$
BEGIN
    SELECT NOW() AS created_at;
END;
$$;
```

The parser and visitor create procedure IR. `PostgreSQLProcedureConverter` asks the mapping loader for the reverse rule for `NOW()`. The function handler selected by that rule rewrites it to SQL Server's `GETDATE()` expression. The converter returns MSSQL-target IR for the generator.

## Files and responsibilities

| File | Purpose and operations handled | Simple example |
| --- | --- | --- |
| `__init__.py` | Exposes the main procedure, statement, expression, data type, and control-flow converter classes. | `from src.converters.postgres_to_mssql import PostgreSQLProcedureConverter`. |
| `procedure_converter.py` | Loads reverse mappings, maps parameters/declarations/body, and records ambiguity or unsupported-function warnings. | Procedure IR with `INTEGER` parameter → target IR with the seeded SQL Server type. |
| `datatype_converter.py` | Normalizes PostgreSQL type spelling and applies database reverse mappings or explicit overrides. | `INTEGER` → `INT` when the reverse mapping is available. |
| `expression_converter.py` | Converts expression IR, variables, operators, typed defaults, and embedded SQL expressions. | `p_count + 1` → `@p_count + 1`. |
| `statement_converter.py` | Converts common statements and dispatches control-flow/specialized handlers and configured SQL mappings. | PL/pgSQL assignment `v_count := 1` → T-SQL `SET @v_count = 1`. |
| `control_flow_converter.py` | Converts `IF`, `CASE`, loops, `FOUND`, and exception blocks to T-SQL control flow such as `TRY/CATCH`. | `EXCEPTION WHEN unique_violation` → a `CATCH` branch checking the mapped SQL Server error number. |
| `statement_handlers.py` | Handles `RAISE`, `GET DIAGNOSTICS`, `SELECT INTO`, `RETURNING INTO`, and temporary-table/DDL cases. | `RAISE NOTICE 'Done'` → a T-SQL `PRINT` message. |
| `sqlglot_transpiler.py` | Translates PostgreSQL SQL/expressions to T-SQL and coordinates configured function, query, JSON, and operator rewrites. | `SELECT id FROM items LIMIT 5` → `SELECT TOP (5) id FROM items`. |
| `query_handlers.py` | Rewrites `ILIKE`, regex, `LATERAL`, `USING`, null order, joined DML, `ON CONFLICT`, `RETURNING`, and temp tables. | `email ILIKE pattern` → a case-insensitive T-SQL comparison expression. |
| `function_handlers.py` | Implements rewrites for configured PostgreSQL date, string, JSON, sequence, and session functions. | `DATE_PART('year', created_at)` → `DATEPART(YEAR, created_at)` using seeded options. |
| `json_handler.py` | Rewrites PostgreSQL JSON/JSONB operators and table functions to SQL Server JSON functions and `OPENJSON`. | `doc->>'name'` → `JSON_VALUE(doc, '$.name')`. |
| `dynamic_sql.py` | Parses `EXECUTE ... USING`/`INTO`, binds parameters, and builds `sp_executesql` output. | `EXECUTE query USING p_id` → dynamic SQL with `@p1` declared and bound to `p_id`. |

## Important notes

- Function dispatch and type choices depend on the seeded database mappings. The seed script must have been run for those rules to be available.
- Specialized handlers still contain the algorithms that build target SQL; database options configure supported lookups and choices.
- The converter returns target IR. SQL text generation happens afterward.
