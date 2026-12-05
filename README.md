# Stored Procedure Migration

Stored Procedure Migration is a FastAPI service that converts SQL Server stored
procedures written in T-SQL to PostgreSQL procedure code. It parses the
submitted source, converts it through a dialect-neutral intermediate
representation, applies configured conversion rules, generates PostgreSQL
SQL, and returns the generated procedure with any formatting warnings.

The service converts SQL supplied in the request. It does not connect to a
source SQL Server, execute the generated procedure, or deploy it to an
application database. PostgreSQL is used by the service to store conversion
rules and migration history.

## Supported conversion path

The API currently supports **MSSQL to PostgreSQL**. MySQL is accepted as a
source value by the request schema, but end-to-end MySQL parsing and conversion
are not implemented; those requests return HTTP `501`.

SQL Server conversion uses the following stages:

1. Validate the requested dialects and record a pending migration-history row.
2. Parse T-SQL with the generated ANTLR parser.
3. Build an intermediate representation of the stored procedure.
4. Load applicable data-type, syntax, function, and operator rules from the
   service database, then convert the procedure.
5. Generate PostgreSQL procedure code and format embedded SQL where safe.
6. Save the generated result and formatting warnings to migration history,
   then return it.

The converter uses SQLGlot for embedded SQL translation and registered
handlers for constructs that need structural or semantic rewrites. Examples
include SQL Server `PIVOT` and `UNPIVOT`, which are lowered to PostgreSQL query
forms. Support depends on the specific construct and its shape. For example,
automatic `PIVOT`/`UNPIVOT` conversion requires static value lists and an
explicit derived-table projection; dynamic lists and `SELECT *` do not provide
enough information for a safe rewrite.

The response `issues` array can report formatting warnings. For example,
`OUTPUT_FORMATTING_SKIPPED` means the formatter retained the generated SQL
because its safety check could not confirm that formatting preserved the
statement. Review the generated procedure before applying it to a PostgreSQL
database; successful conversion does not prove behavioral equivalence.

## Requirements

- Python 3.12 or later
- Poetry
- PostgreSQL reachable by the service for conversion metadata and migration
  history
- Docker and Docker Compose for the containerized setup

`DATABASE_URL` points to the PostgreSQL database used for conversion rules and
migration history. The converter needs the submitted procedure text and seeded
rules; it does not require source schema access or execute SQL against the
target application database.

## Configure and run locally

Install dependencies and create a local environment file:

```powershell
poetry install
Copy-Item .env.example .env
```

Edit `.env` and set `DATABASE_URL` to a PostgreSQL database the application can
use. Do not commit credentials or the `.env` file. `LOG_LEVEL` is optional and
defaults to `INFO`.

Apply the database schema and seed the SQL Server-to-PostgreSQL conversion
rules:

```powershell
poetry run alembic upgrade head
poetry run python scripts/seed_mssql_postgres.py
```

Start the API:

```powershell
poetry run uvicorn src.main:app --host 0.0.0.0 --port 8000
```

The interactive API documentation is available at
`http://localhost:8000/docs`. The liveness endpoint is
`http://localhost:8000/health_check`; it reports that the process is running
and does not check database connectivity.

## Run with Docker Compose

Create and edit `.env` as described above. The Compose service starts the
application container and applies Alembic migrations on startup. It does not
start a PostgreSQL server, so `DATABASE_URL` must point to a separately
running database. From a container on Docker Desktop, use
`host.docker.internal` to reach PostgreSQL running on the host.

```powershell
Copy-Item .env.example .env
# Edit .env with the PostgreSQL connection details.
docker compose up --build -d
```

To seed conversion rules in the running container:

```powershell
docker exec -it sp-migration python scripts/seed_mssql_postgres.py
```

## API

Submit one stored procedure per request to `POST /api/v1/migrations`:

```json
{
  "source": "mssql",
  "target": "postgres",
  "source_code": "CREATE PROCEDURE dbo.usp_example AS BEGIN SELECT 1 AS value; END"
}
```

On success, the response includes the source and target dialects, generated
procedure code, and any formatting warnings:

```json
{
  "status_code": 200,
  "message": "Stored procedure converted successfully.",
  "data": {
    "source": "mssql",
    "target": "postgres",
    "converted_code": "...",
    "issues": []
  }
}
```

Common response statuses:

- `200` - conversion completed; inspect `data.issues` for warnings.
- `422` - invalid request, unsupported dialect value, invalid T-SQL, or input
  that does not contain exactly one stored procedure.
- `501` - the requested source conversion path is not implemented, including
  MySQL.
- `500` - an unexpected service or migration-history persistence error.

Submitted source SQL and conversion results are stored in the PostgreSQL
migration-history database. Protect and retain that database according to your
organization's data-handling policies.

## Project structure

```text
alembic/                 Database schema migrations
docs/                    Conversion rules, testing, and parser-generation notes
scripts/                 Database seeding and parser-generation scripts
src/
  api/                   FastAPI request, response, and route definitions
  converters/            MSSQL-to-PostgreSQL and MySQL converter modules
  core/                  Migration engine and end-to-end pipeline
  database/              Metadata, database access, and migration history
  formatters/            Output formatters by target dialect
  generated/             Generated ANTLR parser modules
  grammar/               ANTLR grammar source files
  generators/            PostgreSQL procedure generation
  ir/                    Intermediate representation types and nodes
  parsers/               Source SQL parser adapters
  visitors/              Parse-tree-to-IR visitors
tests/                   Unit, integration, and regression tests
```

## Tests and parser maintenance

Run the test suite with:

```powershell
poetry run pytest
```

The test suite covers parser behavior, conversion handlers, generation,
formatting, and pipeline behavior. See
[docs/testing_strategy.md](docs/testing_strategy.md) for the testing approach
and [docs/conversion_rules.md](docs/conversion_rules.md) for implementation
details and semantic caveats.

The generated MSSQL parser is derived from the grammar under
`src/grammar/mssql`. When intentionally changing the grammar, follow
[docs/grammar_generation.md](docs/grammar_generation.md); do not edit generated
parser files by hand.
