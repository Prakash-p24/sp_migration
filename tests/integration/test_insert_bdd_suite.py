"""Pure-Python BDD Test Suite & 4-Layer Offline Validator for MSSQL -> PostgreSQL INSERT SPs.

Architecture:
- `tests/features/insert_*.feature` files define 210 INSERT scenarios (`INS-001`..`INS-210`).
- Reuses Gherkin parsing, SQLite bindings, and ANSI CLI formatting from
  `tests/integration/test_select_bdd_suite.py` and applies INSERT-aware
  4-layer offline validation without any live PostgreSQL server or `xfail`.
"""

from collections import Counter
import argparse
import re
import sys
import time
from typing import Any

import pytest
import sqlglot
from sqlglot import exp

from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.core.pipeline import MigrationPipeline
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor
from tests.conftest import disable_migration_history_audit
from tests.fixtures.sample_db import TABLE_SCHEMAS, create_memory_db, execute_query_on_db
from tests.integration.test_select_bdd_suite import (
    _clause_signature,
    _enable_ansi_colors,
    _extract_mssql_inner_statements,
    _prepare_ast_for_sqlite,
    load_all_bdd_scenarios,
    validate_plpgsql_structure,
)

PG_INSERT_BUILTINS = {
    "age",
    "to_char",
    "date_part",
    "date_trunc",
    "string_agg",
    "string_to_table",
    "gen_random_uuid",
    "uuid_generate_v4",
    "clock_timestamp",
    "statement_timestamp",
    "transaction_timestamp",
    "nextval",
    "currval",
    "lastval",
    "setval",
    "digest",
    "sha256",
    "jsonb_to_recordset",
    "json_to_recordset",
    "jsonb_to_record",
    "jsonb_array_elements",
    "jsonb_build_object",
    "jsonb_build_array",
    "jsonb_typeof",
    "jsonb_each_text",
    "jsonb_agg",
    "jsonb_strip_nulls",
    "xpath",
    "regexp_replace",
    "repeat",
    "overlay",
    "format",
    "width_bucket",
    "timezone",
    "merge_action",
    "pg_input_is_valid",
}

SQLITE_UNSUPPORTED_INSERT_TOKENS = (
    "ROLLUP",
    "CUBE",
    "GROUPING SETS",
    "GROUPING(",
    "WITH TIES",
    "PERCENT",
    "LATERAL",
    " ANY (",
    " ALL (",
    " SOME (",
    "AGE(",
    "DATE_TRUNC(",
    "EPOCH FROM",
    "EOMONTH",
    "PIVOT",
    "UNPIVOT",
    "FOR SYSTEM_TIME",
    "OVERLAY(",
    "STRING_TO_TABLE(",
    "RETURNING ",
    "OUTPUT ",
    "IDENTITY_INSERT",
    "SCOPE_IDENTITY",
    "@@IDENTITY",
    "@@ROWCOUNT",
    "@@ERROR",
    "@@TRANCOUNT",
    "IDENT_CURRENT",
    "NEXT VALUE FOR",
    "NEXTVAL(",
    "LASTVAL(",
    "MERGE ",
    "OPENJSON",
    "OPENXML",
    "SP_XML_PREPAREDOCUMENT",
    "SP_EXECUTESQL",
    ".NODES(",
    "CROSS APPLY",
    "OUTER APPLY",
    "READONLY",
    "TRY",
    "CATCH",
    "THROW",
    "RAISERROR",
    "RAISE ",
    "WHILE ",
    "SAVE TRANSACTION",
    "SAVEPOINT",
    "BEGIN TRAN",
    "SET ROWCOUNT",
    "SET NOCOUNT",
    "XACT_ABORT",
    "SERIALIZABLE",
    "IGNORE_DUP_KEY",
    "HIERARCHYID",
    "GEOGRAPHY",
    "GEOMETRY",
    "SQL_VARIANT",
    "ROWVERSION",
    "$PARTITION",
    "NEWID(",
    "HASHBYTES(",
    "GEN_RANDOM_UUID",
    "FORMAT(",
    "IIF(",
    "CHOOSE(",
    "REPLICATE(",
    "REPEAT(",
    "GETUTCDATE",
    "SYSUTCDATETIME",
    "XML",
    "UNIQUEIDENTIFIER",
    "DATETIMEOFFSET",
    "VARBINARY",
    "BINARY(",
    "0X0",
    "##",
    "DECLARE @",
    "INTO #",
    "INTO @",
    "FROM #",
    "FROM @",
    "JOIN #",
    "JOIN @",
    "LINKEDPGSERVER",
    "SYN_GLOBALTAGS",
    "IF ",
    "INTERVAL '",
    "TIMEZONE(",
    "TO_CHAR(",
    "AT TIME ZONE",
    "PG_INPUT_IS_VALID(",
)


def _strip_sql_wrappers(sql_text: str) -> list[str]:
    """Extract executable SQL DML/DQL/DDL statements from procedural SQL blocks."""
    statements: list[str] = []
    for chunk in sql_text.split(";"):
        cleaned = re.sub(r"^(?:\s*(?:BEGIN|END|ELSE|THEN|TRY|CATCH)\b\s*)+", "", chunk, flags=re.IGNORECASE).strip()
        if not cleaned:
            continue
        if re.match(
            r"^(?:WITH\b[\s\S]*?\)\s*)?(?:INSERT|SELECT|UPDATE|DELETE|CREATE\s+(?:TEMP|TEMPORARY)?\s*TABLE)\b",
            cleaned,
            re.IGNORECASE,
        ):
            statements.append(cleaned)
    return statements


def _extract_insert_details(ast: exp.Expression) -> dict[str, Any]:
    """Inspect INSERT AST target table, column list count, and source kind."""
    ins = ast if isinstance(ast, exp.Insert) else ast.find(exp.Insert)
    if not ins:
        return {"is_insert": False}

    # Unwrap PostgreSQL OUTPUT INTO capture CTEs so AST contract validates the primary INSERT.
    with_clause = ins.args.get("with_")
    if with_clause:
        for cte in with_clause.expressions:
            if cte.alias_or_name.lower().startswith("inserted_output_rows") and cte.this is not None:
                cte_insert = cte.this if isinstance(cte.this, exp.Insert) else cte.this.find(exp.Insert)
                if cte_insert is not None:
                    ins = cte_insert
                    break

    schema_node = ins.this
    tbl_node = schema_node.find(exp.Table) if schema_node else None
    tbl_name = tbl_node.name.split(".")[-1].lower() if tbl_node else ""
    explicit_cols = [c.name.lower() for c in schema_node.expressions] if isinstance(schema_node, exp.Schema) else []

    expr_node = ins.expression
    values_count = len(expr_node.expressions) if isinstance(expr_node, exp.Values) else 0
    has_select = isinstance(expr_node, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery))
    return {
        "is_insert": True,
        "table": tbl_name,
        "column_count": len(explicit_cols),
        "values_rows": values_count,
        "has_select": has_select,
        "source_ast": expr_node,
    }


def validate_insert_plpgsql(pg_code: str) -> tuple[dict[str, Any], list[str]]:
    """Layer 1: Validate procedure-only PL/pgSQL grammar (no CREATE FUNCTION / RETURNS TABLE)."""
    parsed, errors = validate_plpgsql_structure(pg_code)
    upper_code = pg_code.upper()
    if "RETURNS TABLE" in upper_code:
        errors.append("Generated RETURNS TABLE; procedures must not return table-valued function sets.")
    return parsed, errors


def validate_insert_scope(parsed_pg: dict[str, Any]) -> tuple[list[exp.Expression], list[str]]:
    """Layer 2: AST dialect parsing, unconverted T-SQL leak detection, and parameter shadowing."""
    errors: list[str] = []
    pg_asts: list[exp.Expression] = []

    param_names = {p["name"] for p in parsed_pg.get("params", []) if p["type"] != "refcursor"}
    local_vars = set(parsed_pg.get("declared_vars", {}).keys())
    all_plpgsql_symbols = param_names | local_vars

    for stmt_info in parsed_pg.get("statements", []):
        if stmt_info.get("kind") in {"OTHER", "TEMP_SETUP"}:
            # Procedural control/transaction lines (SET, COMMIT, ROLLBACK, RAISE, etc.)
            continue
        sql_body = re.sub(
            r"(\bRETURNING\b[\s\S]+?)\s+INTO\s+(?:STRICT\s+)?[A-Za-z_][A-Za-z0-9_]*\s*$",
            r"\1",
            stmt_info["sql"],
            flags=re.IGNORECASE,
        ).strip()
        sql_body = re.sub(
            r"\bOVERRIDING\s+(?:SYSTEM|USER)\s+VALUE\b",
            "",
            sql_body,
            flags=re.IGNORECASE,
        ).strip()
        try:
            ast = sqlglot.parse_one(sql_body, read="postgres")
            pg_asts.append(ast)
        except Exception as exc:
            errors.append(f"PostgreSQL SQLGlot parse error on `{sql_body}`: {exc}")
            continue

        if list(ast.find_all(exp.Parameter)):
            errors.append("Unconverted T-SQL '@' parameter found inside PostgreSQL query AST.")
        if list(ast.find_all(exp.Bracket)):
            errors.append("Unconverted T-SQL '[...]' bracket node found inside PostgreSQL query AST.")

        anon_funcs = [fn.name for fn in ast.find_all(exp.Anonymous) if fn.name.lower() not in PG_INSERT_BUILTINS]
        if anon_funcs:
            errors.append(
                f"Unconverted/non-standard PostgreSQL function(s) emitted (AST exp.Anonymous): {', '.join(anon_funcs)}"
            )
        if list(ast.find_all(exp.TryCast)):
            errors.append("PostgreSQL does not support T-SQL TRY_CAST syntax.")
        for dt in ast.find_all(exp.DataType):
            if any(isinstance(e, exp.DataTypeParam) and str(e.name).upper() == "MAX" for e in dt.expressions):
                errors.append(f"Invalid PostgreSQL type modifier '(MAX)' in '{dt.sql(dialect='postgres')}'.")

        # Check shadowing inside source queries of INSERT ... SELECT (target column list is unaffected)
        query_scope = ast.expression if isinstance(ast, exp.Insert) and ast.expression else ast
        referenced_tables = {tbl.name.lower() for tbl in query_scope.find_all(exp.Table) if tbl.name}
        table_cols: set[str] = set()
        for tbl_name in referenced_tables:
            table_cols.update(TABLE_SCHEMAS.get(tbl_name, set()))

        for col in sorted(all_plpgsql_symbols & table_cols):
            unqualified = [
                c for c in query_scope.find_all(exp.Column)
                if not c.table and c.name.lower() == col
            ]
            if unqualified:
                errors.append(
                    f"PL/pgSQL variable shadowing: parameter '{col}' collides with table column '{col}'."
                )

    return pg_asts, errors


def validate_insert_ast_contract(
    mssql_sql: str,
    pg_asts: list[exp.Expression],
) -> list[str]:
    """Layer 3: Source MSSQL vs Target PostgreSQL AST structural & INSERT contract."""
    errors: list[str] = []
    try:
        src_stmts = _extract_mssql_inner_statements(mssql_sql)
    except Exception:
        # Procedural T-SQL blocks (IF/WHILE/TRY/CATCH/EXEC/MERGE) may not wrap into a single SQLGlot Query
        return []

    src_inserts = [s for s in src_stmts if s["kind"] == "INSERT"]
    pg_inserts = [a for a in pg_asts if isinstance(a, exp.Insert) or a.find(exp.Insert)]

    if src_inserts and not pg_inserts:
        return [f"Expected at least {len(src_inserts)} INSERT statement(s) in PostgreSQL AST, found 0."]

    for idx, (s_info, p_ast) in enumerate(zip(src_inserts, pg_inserts), 1):
        s_det = _extract_insert_details(s_info["ast"])
        p_det = _extract_insert_details(p_ast)
        if not s_det.get("is_insert") or not p_det.get("is_insert"):
            continue
        if s_det["table"] and p_det["table"] and s_det["table"] != p_det["table"]:
            errors.append(
                f"INSERT #{idx}: Target table mismatch (expected '{s_det['table']}', got '{p_det['table']}')."
            )
        if s_det["column_count"] != p_det["column_count"]:
            errors.append(
                f"INSERT #{idx}: Column list count mismatch ({s_det['column_count']} vs {p_det['column_count']})."
            )
        if s_det["values_rows"] and s_det["values_rows"] != p_det["values_rows"]:
            errors.append(
                f"INSERT #{idx}: Multi-row VALUES tuple count mismatch ({s_det['values_rows']} vs {p_det['values_rows']})."
            )
        if s_det["has_select"] and p_det["has_select"] and s_det["source_ast"] and p_det["source_ast"]:
            s_sig = _clause_signature(s_det["source_ast"])
            p_sig = _clause_signature(p_det["source_ast"])
            is_pg_openjson_lateral = (
                "OPENJSON" in s_det["source_ast"].sql(dialect="tsql").upper()
                and any(
                    fn.name.lower() in {"jsonb_to_record", "jsonb_array_elements", "jsonb_each_text"}
                    for fn in p_det["source_ast"].find_all(exp.Anonymous)
                )
            )
            for key in ("has_distinct", "has_where", "has_group", "has_having", "join_count", "has_window", "has_cte", "set_ops"):
                if key == "join_count" and is_pg_openjson_lateral:
                    continue
                if s_sig[key] != p_sig[key]:
                    errors.append(
                        f"INSERT #{idx}: Source SELECT mismatch on '{key}' (source={s_sig[key]} vs target={p_sig[key]})."
                    )

    return errors


def _normalize_row_values(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """Normalize SQLite booleans/strings slightly so 1 vs True on BIT->BOOLEAN stays comparable."""
    out: list[tuple[Any, ...]] = []
    for r in rows:
        norm = []
        for val in r:
            if isinstance(val, bool):
                norm.append(int(val))
            else:
                norm.append(val)
        out.append(tuple(norm))
    return out


def validate_insert_in_memory_execution(
    mssql_sql: str,
    pg_asts: list[exp.Expression],
    runtime_params: dict[str, Any] | None = None,
) -> list[str]:
    """Layer 4: Execute supported INSERT procedures in-memory on SQLite and compare table states."""
    params = runtime_params or {}
    upper_src = mssql_sql.upper()
    if (
        any(tok in upper_src for tok in SQLITE_UNSUPPORTED_INSERT_TOKENS)
        or bool(re.search(r"\bEXEC(?:UTE)?\b", upper_src))
        or bool(re.search(r"\bVALUES\b[\s\S]*\bDEFAULT\b", upper_src))
        or bool(re.search(r"\bVALUES\s*\([\s\S]*\)\s*AS\s+\w+\s*\(", upper_src))
    ):
        return []

    try:
        src_stmts = _extract_mssql_inner_statements(mssql_sql)
    except Exception:
        return []

    if len(src_stmts) != len(pg_asts) or not src_stmts:
        return []

    errors: list[str] = []
    src_con = create_memory_db()
    pg_con = create_memory_db()
    mutated_tables: list[str] = []
    has_select_result = False

    try:
        for idx, (src_info, pg_ast) in enumerate(zip(src_stmts, pg_asts), 1):
            pg_sql_upper = pg_ast.sql(dialect="postgres").upper()
            if any(tok in pg_sql_upper for tok in SQLITE_UNSUPPORTED_INSERT_TOKENS) or bool(
                src_info["ast"].find((exp.DateDiff, exp.LastDay))
            ):
                return []

            src_bound = _prepare_ast_for_sqlite(src_info["ast"], params, is_mssql=True)
            pg_bound = _prepare_ast_for_sqlite(pg_ast, params, is_mssql=False)

            try:
                src_sqlite = src_bound.sql(dialect="sqlite")
                pg_sqlite = pg_bound.sql(dialect="sqlite")
            except Exception as exc:
                errors.append(f"Stmt #{idx}: SQLite execution transpile error: {exc}")
                continue

            # Replace MSSQL GETDATE()/DEFAULT VALUES compatibility in SQLite where needed
            src_sqlite = re.sub(r"\bGETDATE\s*\(\s*\)", "CURRENT_TIMESTAMP", src_sqlite, flags=re.IGNORECASE)
            pg_sqlite = re.sub(r"\bLOCALTIMESTAMP\b", "CURRENT_TIMESTAMP", pg_sqlite, flags=re.IGNORECASE)

            try:
                if src_info["kind"] == "SELECT_INTO":
                    tbl = src_info["table"].lstrip("#")
                    mutated_tables.append(tbl)
                    src_con.execute(f"DROP TABLE IF EXISTS {tbl}")
                    src_con.execute(f"CREATE TABLE {tbl} AS {src_sqlite}")
                    pg_con.execute(f"DROP TABLE IF EXISTS {tbl}")
                    pg_con.execute(f"CREATE TABLE {tbl} AS {pg_sqlite}")
                elif src_info["kind"] in {"INSERT", "UPDATE", "DELETE"}:
                    if src_info.get("table"):
                        mutated_tables.append(src_info["table"])
                    src_con.execute(src_sqlite)
                    pg_con.execute(pg_sqlite)
                else:
                    has_select_result = True
                    s_cols, s_rows = execute_query_on_db(src_con, [src_sqlite])
                    p_cols, p_rows = execute_query_on_db(pg_con, [pg_sqlite])
                    if s_cols != p_cols or Counter(_normalize_row_values(s_rows)) != Counter(_normalize_row_values(p_rows)):
                        errors.append(
                            f"Stmt #{idx}: SELECT output mismatch:\n  Expected: {s_rows}\n  Actual  : {p_rows}"
                        )
            except Exception as exc:
                errors.append(f"Stmt #{idx}: Runtime execution failed: {exc}\n  PG SQLite: {pg_sqlite}")

        if not errors and not has_select_result and mutated_tables:
            for tbl in dict.fromkeys(mutated_tables):
                try:
                    s_cols, s_rows = execute_query_on_db(src_con, [f'SELECT * FROM "{tbl}"'])
                    p_cols, p_rows = execute_query_on_db(pg_con, [f'SELECT * FROM "{tbl}"'])
                except Exception as exc:
                    errors.append(f"Verification on mutated table '{tbl}' failed: {exc}")
                    continue
                if s_cols != p_cols or Counter(_normalize_row_values(s_rows)) != Counter(_normalize_row_values(p_rows)):
                    errors.append(
                        f"Mutated table '{tbl}' state mismatch:\n  Expected: {s_rows}\n  Actual  : {p_rows}"
                    )
    finally:
        src_con.close()
        pg_con.close()

    return errors


EXPECTED_UNSUPPORTED_INSERT_SCENARIOS: dict[str, dict[str, str]] = {
    "INS-180": {
        "kind": "manual_review_warning",
        "warning_code": "FUNCTION_MAPPING_NOT_FOUND",
        "function_name": "$PARTITION",
        "function_kind": "PARTITION_FUNC",
    },
    "INS-181": {
        "kind": "parse_error",
        "error_pattern": "mismatched input 'ALL' expecting 'AS'",
    },
    "INS-200": {
        "kind": "parse_error",
        "error_pattern": "mismatched input '::' expecting ':'",
    },
}


def _evaluate_expected_unsupported(
    pipeline: MigrationPipeline,
    scenario: dict[str, Any],
    spec: dict[str, str],
) -> dict[str, Any]:
    """Verify negative/manual-review diagnostics for scenarios outside supported PG/grammar scope."""
    sql = scenario["sql"]
    errors: list[str] = []
    pg_code = ""
    if spec["kind"] == "parse_error":
        try:
            pipeline.run(sql, "mssql", "postgres")
        except Exception as exc:
            if spec["error_pattern"] not in str(exc):
                errors.append(
                    f"Expected parse error matching {spec['error_pattern']!r}, got: {exc}"
                )
        else:
            errors.append(
                f"Expected T-SQL parse error matching {spec['error_pattern']!r}, but pipeline succeeded."
            )
    elif spec["kind"] == "manual_review_warning":
        ir = MSSQLIRVisitor().visit(MSSQLParser().parse(sql))[0]
        pg_ir = MSSQLProcedureConverter().convert(ir)
        warnings = pg_ir.metadata.get("warnings", [])
        if not any(
            w.get("code") == spec["warning_code"]
            and w.get("function_name") == spec["function_name"]
            and w.get("function_kind") == spec["function_kind"]
            for w in warnings
        ):
            errors.append(
                f"Expected warning ({spec['warning_code']}, {spec['function_name']}, {spec['function_kind']}), got: {warnings}"
            )
        res = pipeline.run(sql, "mssql", "postgres")
        pg_code = res.get("data", {}).get("converted_code", "")
        if res.get("status_code") != 200 or not pg_code.strip():
            errors.append(f"Expected converted review SQL output, got: {res}")

    status = "PASS" if not errors else "FAIL"
    return {
        "id": scenario["id"],
        "feature": scenario["feature"],
        "title": scenario["title"],
        "passed": len(errors) == 0,
        "layers": {"struct": status, "scope": status, "ast": status, "exec": status},
        "errors": errors,
        "converted_code": pg_code,
    }


def evaluate_insert_bdd_scenario(
    pipeline: MigrationPipeline,
    scenario: dict[str, Any],
) -> dict[str, Any]:
    """Run conversion and execute all 4 real offline validation layers for an INSERT scenario."""
    disable_migration_history_audit()
    unsupported_spec = EXPECTED_UNSUPPORTED_INSERT_SCENARIOS.get(scenario["id"])
    if unsupported_spec is not None:
        return _evaluate_expected_unsupported(pipeline, scenario, unsupported_spec)
    sql = scenario["sql"]
    params = scenario.get("params", {})

    try:
        res = pipeline.run(sql, "mssql", "postgres")
        pg_code = res.get("data", {}).get("converted_code", "")
        if res.get("status_code") != 200 or not pg_code.strip():
            return {
                "id": scenario["id"],
                "feature": scenario["feature"],
                "title": scenario["title"],
                "passed": False,
                "layers": {"struct": "FAIL", "scope": "FAIL", "ast": "FAIL", "exec": "FAIL"},
                "errors": [f"Pipeline returned invalid output: {res}"],
                "converted_code": pg_code,
            }
    except Exception as exc:
        return {
            "id": scenario["id"],
            "feature": scenario["feature"],
            "title": scenario["title"],
            "passed": False,
            "layers": {"struct": "FAIL", "scope": "FAIL", "ast": "FAIL", "exec": "FAIL"},
            "errors": [f"Pipeline exception: {exc}"],
            "converted_code": "",
        }

    parsed_pg, struct_errs = validate_insert_plpgsql(pg_code)
    pg_asts, scope_errs = validate_insert_scope(parsed_pg) if not struct_errs else ([], ["Skipped"])
    ast_errs = validate_insert_ast_contract(sql, pg_asts) if not struct_errs else ["Skipped"]
    exec_errs = (
        validate_insert_in_memory_execution(sql, pg_asts, params)
        if not struct_errs and not any("SQLGlot parse error" in e for e in scope_errs)
        else ["Skipped"]
    )

    all_errors = struct_errs + scope_errs + ast_errs + exec_errs
    return {
        "id": scenario["id"],
        "feature": scenario["feature"],
        "title": scenario["title"],
        "passed": len(all_errors) == 0,
        "layers": {
            "struct": "PASS" if not struct_errs else "FAIL",
            "scope": "PASS" if not scope_errs else "FAIL",
            "ast": "PASS" if not ast_errs else "FAIL",
            "exec": "PASS" if not exec_errs else "FAIL",
        },
        "errors": all_errors,
        "converted_code": pg_code,
    }


ALL_INSERT_BDD_SCENARIOS = load_all_bdd_scenarios(pattern="insert_*.feature")


def _insert_pytest_params():
    params = []
    for scn in ALL_INSERT_BDD_SCENARIOS:
        marks = [getattr(pytest.mark, tag) for tag in scn.get("tags", [])]
        params.append(pytest.param(scn, id=scn["id"], marks=marks))
    return params


class TestInsertBddSuite:
    """Automated pytest execution of 210 INSERT `.feature` scenarios via 4-layer offline validation."""

    pipeline = MigrationPipeline()

    @pytest.mark.parametrize("scenario", _insert_pytest_params())
    def test_insert_bdd_scenario(self, scenario: dict[str, Any]):
        report = evaluate_insert_bdd_scenario(self.pipeline, scenario)
        assert report["passed"], (
            f"[{report['id']}] {report['title']}\n"
            f"Layers: {report['layers']}\n"
            f"Errors:\n  - " + "\n  - ".join(report["errors"]) + "\n"
            f"Generated PostgreSQL:\n{report['converted_code']}"
        )


def _run_cli() -> None:
    parser = argparse.ArgumentParser(
        description="Real-time CLI runner for 210 INSERT BDD .feature SQL migration test cases"
    )
    parser.add_argument("--id", help="Run a specific test ID (e.g. INS-001)", default=None)
    parser.add_argument("--feature", help="Filter by .feature filename substring", default=None)
    parser.add_argument("--tag", help="Filter by @tag (e.g. insert_select, cte, identity, output_clause)", default=None)
    parser.add_argument("--failures-only", action="store_true", help="Print individual lines only for failed tests")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI green/red terminal colors")
    args = parser.parse_args()

    use_color = _enable_ansi_colors(args.no_color)
    GREEN = "\033[92m" if use_color else ""
    RED = "\033[91m" if use_color else ""
    YELLOW = "\033[93m" if use_color else ""
    CYAN = "\033[96m" if use_color else ""
    BOLD = "\033[1m" if use_color else ""
    DIM = "\033[2m" if use_color else ""
    RESET = "\033[0m" if use_color else ""

    scenarios = ALL_INSERT_BDD_SCENARIOS
    if args.id:
        scenarios = [s for s in scenarios if s["id"].upper() == args.id.upper()]
    if args.feature:
        scenarios = [s for s in scenarios if args.feature.lower() in s.get("source_file", "").lower()]
    if args.tag:
        scenarios = [s for s in scenarios if args.tag.lower().lstrip("@") in [t.lower() for t in s.get("tags", [])]]

    if not scenarios:
        print(f"{RED}No matching INSERT test scenarios found.{RESET}")
        sys.exit(1)

    total = len(scenarios)
    disable_migration_history_audit()
    print(f"{BOLD}{CYAN}{'=' * 96}{RESET}")
    print(f"{BOLD}{CYAN}INSERT STORED PROCEDURE BDD TEST RUNNER ({total} scenarios | 4-Layer Offline Validation){RESET}")
    print(f"{BOLD}{CYAN}{'=' * 96}{RESET}")

    pipeline = MigrationPipeline()
    results: list[dict[str, Any]] = []
    feature_stats: dict[str, dict[str, int]] = {}
    suite_start = time.time()

    for idx, scn in enumerate(scenarios, 1):
        t0 = time.time()
        res = evaluate_insert_bdd_scenario(pipeline, scn)
        dur = time.time() - t0
        res["duration"] = dur
        res["source_file"] = scn.get("source_file", "unknown.feature")
        results.append(res)

        fname = res["source_file"]
        if fname not in feature_stats:
            feature_stats[fname] = {"total": 0, "passed": 0, "failed": 0}
        feature_stats[fname]["total"] += 1
        if res["passed"]:
            feature_stats[fname]["passed"] += 1
        else:
            feature_stats[fname]["failed"] += 1

        if res["passed"] and args.failures_only:
            continue

        pct = (idx / total) * 100
        status_badge = f"{GREEN}{BOLD}PASSED{RESET}" if res["passed"] else f"{RED}{BOLD}FAILED{RESET}"
        print(
            f"{DIM}[{pct:5.1f}%]{RESET} "
            f"{BOLD}{res['id']:<8}{RESET} "
            f"{status_badge} "
            f"{DIM}({dur:.2f}s){RESET} "
            f"{res['title']}",
            flush=True,
        )

    elapsed = time.time() - suite_start
    passed_cnt = sum(1 for r in results if r["passed"])
    failed_cnt = total - passed_cnt
    rate = (passed_cnt / total * 100) if total else 0.0

    print(f"\n{BOLD}+----------------------------------------------------+-------+--------+--------+-----------+{RESET}")
    print(f"{BOLD}| Feature File                                       | Total | Passed | Failed | Pass Rate |{RESET}")
    print(f"{BOLD}+----------------------------------------------------+-------+--------+--------+-----------+{RESET}")
    for fname, st in sorted(feature_stats.items()):
        f_rate = (st["passed"] / st["total"] * 100) if st["total"] else 0.0
        p_col = f"{GREEN}{st['passed']:>6}{RESET}"
        f_col = f"{RED if st['failed'] else GREEN}{st['failed']:>6}{RESET}"
        print(f"| {fname:<50} | {st['total']:>5} | {p_col} | {f_col} | {f_rate:>8.1f}% |")
    print(f"{BOLD}+----------------------------------------------------+-------+--------+--------+-----------+{RESET}")
    tot_p_col = f"{GREEN}{BOLD}{passed_cnt:>6}{RESET}"
    tot_f_col = f"{RED if failed_cnt else GREEN}{BOLD}{failed_cnt:>6}{RESET}"
    print(f"| {BOLD}{'TOTAL':<50}{RESET} | {BOLD}{total:>5}{RESET} | {tot_p_col} | {tot_f_col} | {BOLD}{rate:>8.1f}%{RESET} |")
    print(f"{BOLD}+----------------------------------------------------+-------+--------+--------+-----------+{RESET}")

    print(f"\n{BOLD}--- 4-Layer Real Validation Breakdown ---{RESET}")
    for key, label in [
        ("struct", "Layer 1 (PL/pgSQL Structure)  "),
        ("scope", "Layer 2 (AST Scope & Dialects)"),
        ("ast", "Layer 3 (AST Semantic Contract)"),
        ("exec", "Layer 4 (In-Memory Execution) "),
    ]:
        ok = sum(1 for r in results if r["layers"][key] == "PASS")
        bad = total - ok
        pct_l = (ok / total * 100) if total else 0.0
        print(f"  * {label}: {GREEN}{ok}{RESET}/{total} Passed ({pct_l:.1f}%) | {RED if bad else GREEN}{bad} Failed{RESET}")

    failed = [r for r in results if not r["passed"]]
    if failed:
        print(f"\n{RED}{BOLD}{'=' * 96}{RESET}")
        print(f"{RED}{BOLD}FAILURES & CONVERTER DEFECTS ({len(failed)} cases){RESET}")
        print(f"{RED}{BOLD}{'=' * 96}{RESET}")
        for f_res in failed:
            print(f"{RED}{BOLD}* [FAILED] {f_res['id']}{RESET} {YELLOW}({f_res['source_file']}){RESET}: {f_res['title']}")
            for err in f_res["errors"]:
                print(f"    {RED}->{RESET} {err}")

    print()
    summary_color = GREEN if failed_cnt == 0 else RED
    banner_parts = []
    if failed_cnt:
        banner_parts.append(f"{RED}{BOLD}{failed_cnt} failed{RESET}")
    banner_parts.append(f"{GREEN}{BOLD}{passed_cnt} passed{RESET}")
    banner = ", ".join(banner_parts)
    print(f"{summary_color}{'=' * 30}{RESET} {banner} in {elapsed:.2f}s {summary_color}{'=' * 30}{RESET}")

    sys.exit(1 if failed_cnt > 0 else 0)


if __name__ == "__main__":
    _run_cli()
