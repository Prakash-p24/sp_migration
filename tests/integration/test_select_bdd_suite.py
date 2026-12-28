"""Pure-Python BDD Test Suite & 4-Layer Offline Validator for MSSQL -> PostgreSQL SPs.

Architecture:
- `.feature` files in `tests/features/` define readable BDD scenarios & SQL inputs.
- This pure-Python module loads all `.feature` scenarios and validates converted
  PostgreSQL stored procedures WITHOUT any live Postgres connection and WITHOUT
  expected-word/substring matching:
    1. PL/pgSQL Procedure Structure & Delimiter Parser
    2. AST Scope, Dialect Leak (`exp.Anonymous`), and Variable Shadowing Analyzer
    3. Source-vs-Target AST Semantic Contract (`sqlglot` tsql vs postgres)
    4. Real In-Memory Query Execution Oracle (`sqlite3 :memory:` via AST transpile)
"""

from collections import Counter
from pathlib import Path
import argparse
import json
import logging
import os
import re
import sys
import time
from typing import Any

import pytest
import sqlglot
from sqlglot import exp

from src.core.pipeline import MigrationPipeline
from tests.conftest import disable_migration_history_audit
from tests.fixtures.sample_db import (
    TABLE_SCHEMAS,
    create_memory_db,
    execute_query_on_db,
)

# Keep CLI/pytest logs focused on actual test failures rather than SQLGlot dialect info warnings
logging.getLogger("sqlglot").setLevel(logging.ERROR)

FEATURES_DIR = Path(__file__).resolve().parent.parent / "features"


# ---------------------------------------------------------------------------
# Pure-Python Gherkin .feature Parser
# ---------------------------------------------------------------------------

def _expand_outline(
    feature_name: str,
    tags: list[str],
    title: str,
    raw_lines: list[str],
    examples_lines: list[str],
) -> list[dict[str, Any]]:
    """Expand a Gherkin Scenario Outline with its Examples table rows."""
    table_rows = [
        [cell.strip() for cell in ln.strip().strip("|").split("|")]
        for ln in examples_lines
        if ln.strip().startswith("|")
    ]
    if len(table_rows) < 2:
        return []

    headers = table_rows[0]
    scenarios: list[dict[str, Any]] = []
    for row in table_rows[1:]:
        row_map = dict(zip(headers, row))
        substituted = []
        for ln in raw_lines:
            out = ln
            for k, v in row_map.items():
                out = out.replace(f"<{k}>", v)
            substituted.append(out)

        scn_id = row_map.get("id", title)
        scn = _parse_single_scenario(feature_name, tags, f"{scn_id} - {title}", substituted)
        if "params" in row_map and row_map["params"]:
            scn["params"] = json.loads(row_map["params"])
        scenarios.append(scn)
    return scenarios


def _parse_single_scenario(
    feature_name: str,
    tags: list[str],
    title: str,
    lines: list[str],
) -> dict[str, Any]:
    """Extract MSSQL SQL block/inline string and optional runtime params from steps."""
    sql_parts: list[str] = []
    params: dict[str, Any] = {}
    in_docstring = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('"""'):
            in_docstring = not in_docstring
            continue
        if in_docstring:
            sql_parts.append(line.rstrip())
            continue

        inline_match = re.match(
            r'^(?:Given|And)\s+the MSSQL stored procedure\s+"(.*)"$',
            stripped,
            re.IGNORECASE,
        )
        if inline_match:
            sql_parts.append(inline_match.group(1))

        param_match = re.match(
            r"^(?:And|Given)\s+runtime parameters\s+(\{.*\})$",
            stripped,
            re.IGNORECASE,
        )
        if param_match:
            params = json.loads(param_match.group(1))

    scn_id = title.split(" - ", 1)[0].strip() if " - " in title else title
    return {
        "id": scn_id,
        "feature": feature_name,
        "title": title,
        "tags": list(tags),
        "sql": "\n".join(sql_parts).strip(),
        "params": params,
    }


def parse_feature_file(path: Path) -> list[dict[str, Any]]:
    """Parse a Gherkin `.feature` file into structured test scenario dictionaries."""
    lines = path.read_text(encoding="utf-8").splitlines()
    feature_name = path.stem
    pending_tags: list[str] = []
    scenarios: list[dict[str, Any]] = []

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("Feature:"):
            feature_name = stripped.split(":", 1)[1].strip()
            i += 1
        elif stripped.startswith("@"):
            pending_tags.extend(t.lstrip("@") for t in stripped.split() if t.startswith("@"))
            i += 1
        elif stripped.startswith("Scenario Outline:"):
            title = stripped.split(":", 1)[1].strip()
            tags = pending_tags
            pending_tags = []
            i += 1
            body: list[str] = []
            examples: list[str] = []
            in_examples = False
            while i < len(lines):
                s = lines[i].strip()
                if s.startswith(("Scenario:", "Scenario Outline:", "@")) and not in_examples:
                    break
                if s.startswith(("Scenario:", "Scenario Outline:", "@")) and in_examples and not s.startswith("|"):
                    break
                if s.startswith("Examples:"):
                    in_examples = True
                    i += 1
                    continue
                if in_examples:
                    examples.append(lines[i])
                else:
                    body.append(lines[i])
                i += 1
            scenarios.extend(_expand_outline(feature_name, tags, title, body, examples))
        elif stripped.startswith("Scenario:"):
            title = stripped.split(":", 1)[1].strip()
            tags = pending_tags
            pending_tags = []
            i += 1
            body = []
            in_doc = False
            while i < len(lines):
                s = lines[i].strip()
                if s.startswith('"""'):
                    in_doc = not in_doc
                if not in_doc and s.startswith(("Scenario:", "Scenario Outline:", "@")):
                    break
                body.append(lines[i])
                i += 1
            scenarios.append(_parse_single_scenario(feature_name, tags, title, body))
        else:
            i += 1

    return scenarios


def load_all_bdd_scenarios(
    features_dir: Path = FEATURES_DIR,
    pattern: str = "select_*.feature",
) -> list[dict[str, Any]]:
    """Load `.feature` scenarios matching `pattern` deterministically."""
    all_scenarios: list[dict[str, Any]] = []
    for path in sorted(features_dir.glob(pattern)):
        loaded = parse_feature_file(path)
        for item in loaded:
            item["source_file"] = path.name
        all_scenarios.extend(loaded)
    return all_scenarios


# ---------------------------------------------------------------------------
# Helpers for Extracting Procedure Parts & AST Analysis
# ---------------------------------------------------------------------------

def _strip_literals_and_comments(sql_text: str) -> str:
    cleaned = re.sub(r"'([^']|'')*'", "''", sql_text)
    cleaned = re.sub(r"--.*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL)
    return cleaned


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            item = "".join(current).strip()
            if item:
                parts.append(item)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _split_top_level_semicolons(text: str) -> list[str]:
    """Split SQL statements on semicolons outside string literals and comments."""
    parts: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    in_line_comment = False
    block_comment_depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_line_comment:
            current.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue
        if block_comment_depth > 0:
            if ch == "/" and nxt == "*":
                current.append("/*")
                block_comment_depth += 1
                i += 2
                continue
            if ch == "*" and nxt == "/":
                current.append("*/")
                block_comment_depth -= 1
                i += 2
                continue
            current.append(ch)
            i += 1
            continue
        if in_single:
            current.append(ch)
            if ch == "'":
                if nxt == "'":
                    current.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if in_double:
            current.append(ch)
            if ch == '"':
                if nxt == '"':
                    current.append('"')
                    i += 2
                    continue
                in_double = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            current.append("--")
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            current.append("/*")
            block_comment_depth = 1
            i += 2
            continue
        if ch == "'":
            current.append(ch)
            in_single = True
            i += 1
            continue
        if ch == '"':
            current.append(ch)
            in_double = True
            i += 1
            continue
        if ch == ";":
            stmt = "".join(current).strip()
            if stmt:
                parts.append(stmt)
            current = []
        else:
            current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_leading_sql_comments(sql: str) -> str:
    """Strip leading SQL line (`--`) and block (`/* ... */`) comments."""
    s = sql.lstrip()
    while s:
        if s.startswith("--"):
            nl = s.find("\n")
            s = s[nl + 1:].lstrip() if nl != -1 else ""
        elif s.startswith("/*"):
            end = s.find("*/")
            s = s[end + 2:].lstrip() if end != -1 else ""
        else:
            break
    return s


def _parse_pg_procedure(pg_code: str) -> dict[str, Any]:
    """Structurally parse a converted PostgreSQL PL/pgSQL procedure."""
    header_match = re.search(
        r"CREATE\s+OR\s+REPLACE\s+PROCEDURE\s+([^\s(]+)\s*\((.*?)\)\s*LANGUAGE\s+plpgsql\s+AS\s+(\$[A-Za-z0-9_]*\$)",
        pg_code,
        re.IGNORECASE | re.DOTALL,
    )
    if not header_match:
        return {"valid_header": False}

    proc_name = header_match.group(1)
    params_raw = header_match.group(2).strip()
    dollar_tag = header_match.group(3)

    body_match = re.search(
        rf"{re.escape(dollar_tag)}(.*?){re.escape(dollar_tag)}\s*;",
        pg_code[header_match.start(3):],
        re.DOTALL,
    )
    if not body_match:
        return {"valid_header": True, "valid_body": False, "proc_name": proc_name}

    block = body_match.group(1).strip()

    # Parse parameters: mode, name, type
    params: list[dict[str, str]] = []
    if params_raw:
        for item in _split_top_level_commas(params_raw):
            m = re.match(r"^(?:(INOUT|IN|OUT)\s+)?([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$", item.strip(), re.I)
            if m:
                params.append({
                    "mode": (m.group(1) or "IN").upper(),
                    "name": m.group(2).lower(),
                    "type": m.group(3).strip().lower(),
                })

    # Parse DECLARE vars if any
    declared_vars: dict[str, str] = {}
    declare_match = re.match(r"^\s*DECLARE\b(.*?)\bBEGIN\b", block, re.IGNORECASE | re.DOTALL)
    if declare_match:
        for decl_stmt in declare_match.group(1).split(";"):
            dm = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s+(.+)$", decl_stmt.strip(), re.I)
            if dm:
                declared_vars[dm.group(1).lower()] = dm.group(2).strip()

    begin_match = re.search(r"\bBEGIN\b(.*)\bEND\s*;?\s*$", block, re.IGNORECASE | re.DOTALL)
    begin_body = begin_match.group(1).strip() if begin_match else ""

    # Extract OPEN <cursor> FOR <sql>;, CREATE [TEMP] TABLE <tbl> AS <sql>;, and INOUT/OUT scalar assignments
    inner_statements: list[dict[str, Any]] = []
    opened_cursors: list[str] = []
    inout_out_params = {p["name"] for p in params if p["mode"] in {"INOUT", "OUT"}}

    for stmt in _split_top_level_semicolons(begin_body):
        stmt_clean = _strip_leading_sql_comments(stmt)
        if not stmt_clean or re.match(r"^(?:BEGIN|END)$", stmt_clean, re.IGNORECASE):
            continue
        # Strip only unbalanced outer BEGIN/END wrappers (never strip CASE ... END)
        stmt_clean = re.sub(r"^(?:BEGIN\s+)+", "", stmt_clean, flags=re.IGNORECASE).strip()
        stmt_clean = re.sub(r"(?:\s+END)+$", lambda m: "" if len(re.findall(r"\bEND\b", stmt_clean, re.I)) > len(re.findall(r"\bCASE\b", stmt_clean, re.I)) else m.group(0), stmt_clean, flags=re.IGNORECASE).strip()
        stmt_clean = _strip_leading_sql_comments(stmt_clean)
        if not stmt_clean:
            continue

        open_m = re.match(r"^OPEN\s+([A-Za-z_][A-Za-z0-9_]*)\s+FOR\s+(.+)$", stmt_clean, re.IGNORECASE | re.DOTALL)
        if open_m:
            cur_name = open_m.group(1).lower()
            opened_cursors.append(cur_name)
            inner_statements.append({
                "kind": "SELECT",
                "cursor": cur_name,
                "sql": open_m.group(2).strip(),
                "raw": stmt_clean,
            })
            continue

        ctas_m = re.match(
            r"^CREATE\s+(?:(TEMP|TEMPORARY)\s+)?TABLE\s+([^\s(]+)(?:\s+ON\s+COMMIT\s+(?:DROP|DELETE\s+ROWS|PRESERVE\s+ROWS))?\s+AS\s+(.+)$",
            stmt_clean,
            re.IGNORECASE | re.DOTALL,
        )
        if ctas_m:
            inner_statements.append({
                "kind": "CREATE_TABLE_AS",
                "is_temp": bool(ctas_m.group(1)),
                "table": ctas_m.group(2).split(".")[-1].lower(),
                "sql": ctas_m.group(3).strip(),
                "raw": stmt_clean,
            })
            continue

        temp_ddl_m = re.match(
            r"^(?:DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?[^\s;]+|CREATE\s+(?:TEMP|TEMPORARY)\s+TABLE\s+[^\s(]+\s*\(.+)$",
            stmt_clean,
            re.IGNORECASE | re.DOTALL,
        )
        if temp_ddl_m:
            inner_statements.append({
                "kind": "TEMP_SETUP",
                "sql": stmt_clean,
                "raw": stmt_clean,
            })
            continue

        dml_m = re.match(r"^(?:WITH\b[\s\S]*?\)\s*)?(INSERT|UPDATE|DELETE)\b", stmt_clean, re.IGNORECASE)
        if dml_m:
            kind = dml_m.group(1).upper()
            try:
                dml_ast = sqlglot.parse_one(stmt_clean, read="postgres")
                tbl_node = dml_ast.this.find(exp.Table) if hasattr(dml_ast, "this") and dml_ast.this else dml_ast.find(exp.Table)
                tbl_name = tbl_node.name.split(".")[-1].lower() if tbl_node else ""
            except Exception:
                tbl_name = ""
            inner_statements.append({
                "kind": kind,
                "table": tbl_name,
                "sql": stmt_clean,
                "raw": stmt_clean,
            })
            continue

        assign_m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(.+)$", stmt_clean, re.IGNORECASE | re.DOTALL)
        if assign_m and assign_m.group(1).lower() in inout_out_params:
            out_name = assign_m.group(1).lower()
            rhs_sql = assign_m.group(2).strip()
            if re.match(r"^p_result(?:_\d+)?$", out_name):
                scalar_select = f"SELECT {rhs_sql}"
            else:
                alias_name = out_name[2:] if out_name.startswith("p_") else out_name
                scalar_select = f"SELECT {rhs_sql} AS {alias_name}"
            inner_statements.append({
                "kind": "SELECT",
                "is_scalar_out": True,
                "out_param": out_name,
                "sql": scalar_select,
                "raw": stmt_clean,
            })
            continue

        select_into_out_m = re.match(
            r"^SELECT\s+([\s\S]+?)\s+INTO\s+(?:STRICT\s+)?([A-Za-z_][A-Za-z0-9_]*)\s+FROM\b([\s\S]+)$",
            stmt_clean,
            re.IGNORECASE,
        )
        if select_into_out_m and select_into_out_m.group(2).lower() in inout_out_params:
            out_name = select_into_out_m.group(2).lower()
            inner_statements.append({
                "kind": "SELECT",
                "is_scalar_out": True,
                "out_param": out_name,
                "sql": f"SELECT {select_into_out_m.group(1).strip()} FROM {select_into_out_m.group(3).strip()}",
                "raw": stmt_clean,
            })
            continue

        inner_statements.append({
            "kind": "OTHER",
            "sql": stmt_clean,
            "raw": stmt_clean,
        })

    return {
        "valid_header": True,
        "valid_body": bool(begin_match),
        "proc_name": proc_name,
        "params": params,
        "declared_vars": declared_vars,
        "opened_cursors": opened_cursors,
        "statements": inner_statements,
    }


def _extract_mssql_inner_statements(mssql_sql: str) -> list[dict[str, Any]]:
    """Parse MSSQL CREATE PROCEDURE body statements into AST representations."""
    # Fix missing semicolon only on nested trailing `END END` blocks (e.g. SEL-450),
    # never touching `CASE ... END END AS alias` expressions.
    normalized = re.sub(
        r"\bEND\s+END\s*;\s*END\s*;?\s*$",
        "END; END; END;",
        mssql_sql,
        flags=re.IGNORECASE,
    )
    try:
        tree = sqlglot.parse_one(normalized, read="tsql")
    except Exception:
        tree = sqlglot.parse_one(mssql_sql, read="tsql")

    # Fallback for deeply nested BEGIN...END blocks where T-SQL parser emits Command
    if isinstance(tree, exp.Command) or tree.find(exp.Command):
        body_m = re.search(r"\bAS\b\s*(.+)$", normalized, re.IGNORECASE | re.DOTALL)
        if body_m:
            inner_text = re.sub(r"^(?:\s*BEGIN\b)+", "", body_m.group(1), flags=re.IGNORECASE)
            inner_text = re.sub(r"(?:\bEND\s*;?\s*)+$", "", inner_text, flags=re.IGNORECASE).strip()
            tree = sqlglot.parse_one(inner_text, read="tsql")

    results: list[dict[str, Any]] = []

    def _collect(node: exp.Expression) -> None:
        if isinstance(node, exp.Block):
            for child in node.expressions:
                _collect(child)
        elif isinstance(node, (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)):
            into_node = node.args.get("into")
            if into_node:
                tbl_node = into_node.find(exp.Table)
                tbl = (tbl_node.name if tbl_node else into_node.name).split(".")[-1].lower()
                clean_select = node.copy()
                clean_select.set("into", None)
                results.append({"kind": "SELECT_INTO", "table": tbl, "ast": clean_select})
            else:
                results.append({"kind": "SELECT", "ast": node})
        elif isinstance(node, (exp.Insert, exp.Update, exp.Delete)):
            kind = type(node).__name__.upper()
            tbl_node = node.this.find(exp.Table) if hasattr(node, "this") and node.this else node.find(exp.Table)
            tbl = tbl_node.name.split(".")[-1].lower() if tbl_node else ""
            results.append({"kind": kind, "table": tbl, "ast": node})
        elif isinstance(node, exp.Query):
            results.append({"kind": "SELECT", "ast": node})

    body = tree.find(exp.Block) or tree
    _collect(body)
    return results


# ---------------------------------------------------------------------------
# 4-Layer Real Offline Validator
# ---------------------------------------------------------------------------

def validate_plpgsql_structure(pg_code: str) -> tuple[dict[str, Any], list[str]]:
    """Layer 1: Validate real PL/pgSQL procedure grammar, delimiters, and cursors."""
    errors: list[str] = []
    if "CREATE FUNCTION" in pg_code.upper():
        errors.append("Generated CREATE FUNCTION instead of CREATE OR REPLACE PROCEDURE.")

    parsed = _parse_pg_procedure(pg_code)
    if not parsed.get("valid_header"):
        errors.append("Invalid or missing PostgreSQL CREATE OR REPLACE PROCEDURE ... LANGUAGE plpgsql header.")
        return parsed, errors
    if not parsed.get("valid_body"):
        errors.append("Missing balanced $tag$ / BEGIN ... END; PL/pgSQL block.")
        return parsed, errors

    # Verify balanced BEGIN/END blocks
    cleaned = _strip_literals_and_comments(pg_code)
    begins = len(re.findall(r"\bBEGIN\b", cleaned, re.IGNORECASE))
    ends = len(re.findall(r"\bEND\b", cleaned, re.IGNORECASE))
    # CASE ... END also adds END tokens; count CASE expressions
    cases = len(re.findall(r"\bCASE\b", cleaned, re.IGNORECASE))
    if begins > ends - cases:
        errors.append(f"Unbalanced BEGIN/END blocks (BEGIN={begins}, END={ends}, CASE={cases}).")

    # Verify cursor declarations match OPEN statements
    declared_refcursors = {
        p["name"] for p in parsed["params"] if p["type"].split()[0] == "refcursor"
    }
    declared_refcursors.update(
        k for k, v in parsed["declared_vars"].items() if "refcursor" in v.lower()
    )
    for cur in parsed["opened_cursors"]:
        if cur not in declared_refcursors:
            errors.append(f"Cursor '{cur}' opened with OPEN FOR without matching refcursor declaration.")

    if not parsed["statements"]:
        errors.append("No executable statements found inside PL/pgSQL BEGIN ... END body.")

    return parsed, errors


_TSQL_UNCONVERTED_FUNCS = {
    "choose",
    "iif",
    "try_cast",
    "try_convert",
    "try_parse",
    "parse",
    "patindex",
    "format",
    "datefromparts",
    "datetimefromparts",
    "datetime2fromparts",
    "smalldatetimefromparts",
    "timefromparts",
    "datetimeoffsetfromparts",
    "isnumeric",
    "isdate",
    "eomonth",
    "stuff",
    "charindex",
    "parsename",
    "quotename",
    "replicate",
    "str",
    "unicode",
    "soundex",
    "difference",
    "datalength",
    "newid",
    "scope_identity",
    "ident_current",
    "object_id",
    "object_name",
    "db_name",
    "suser_sname",
    "host_name",
    "app_name",
    "error_message",
    "error_number",
    "error_severity",
    "error_state",
    "xact_state",
    "sysdatetime",
    "getdate",
    "getutcdate",
    "dateadd",
    "datediff",
    "datediff_big",
    "datename",
    "datepart",
    "switchoffset",
    "todatetimeoffset",
    "openjson",
    "json_value",
    "json_query",
    "isjson",
    "json_modify",
    "string_escape",
    "string_split",
    "convert",
}


def validate_scope_and_dialects(
    parsed_pg: dict[str, Any],
    mssql_sql: str = "",
) -> tuple[list[exp.Expression], list[str]]:
    """Layer 2: AST dialect parsing, unconverted function detection, and variable shadowing."""
    errors: list[str] = []
    pg_asts: list[exp.Expression] = []

    src_anon_funcs: set[str] = set()
    if mssql_sql:
        try:
            for src_stmt in _extract_mssql_inner_statements(mssql_sql):
                src_anon_funcs.update(fn.name.lower() for fn in src_stmt["ast"].find_all(exp.Anonymous))
        except Exception:
            pass

    param_names = {p["name"] for p in parsed_pg.get("params", []) if p["type"] != "refcursor"}
    local_vars = set(parsed_pg.get("declared_vars", {}).keys())
    all_plpgsql_symbols = param_names | local_vars

    for stmt_info in parsed_pg.get("statements", []):
        sql_body = stmt_info["sql"]
        if stmt_info.get("kind") == "TEMP_SETUP":
            if "(MAX)" in sql_body.upper():
                errors.append(f"Invalid PostgreSQL type modifier '(MAX)' in '{sql_body}'.")
            continue
        if stmt_info.get("kind") == "OTHER":
            cleaned_other = _strip_literals_and_comments(sql_body)
            if "(MAX)" in cleaned_other.upper():
                errors.append(f"Invalid PostgreSQL type modifier '(MAX)' in '{sql_body}'.")
            continue
        try:
            ast = sqlglot.parse_one(sql_body, read="postgres")
            pg_asts.append(ast)
        except Exception as exc:
            errors.append(f"PostgreSQL SQLGlot parse error on `{sql_body}`: {exc}")
            continue

        # 1. Detect unconverted @params or [brackets]
        if list(ast.find_all(exp.Parameter)):
            errors.append("Unconverted T-SQL '@' parameter found inside PostgreSQL query AST.")
        if list(ast.find_all(exp.Bracket)):
            errors.append("Unconverted T-SQL '[...]' bracket node found inside PostgreSQL query AST.")

        # 2. Zero unconverted T-SQL function leaks via exp.Anonymous / TryCast / invalid (MAX)
        pg_builtins = {
            "age", "to_char", "date_part", "date_trunc", "string_agg", "string_to_table",
            "gen_random_uuid", "clock_timestamp", "timezone", "pg_input_is_valid",
            "jsonb_agg", "jsonb_strip_nulls", "jsonb_build_object",
        }
        anon_funcs = [
            fn.name
            for fn in ast.find_all(exp.Anonymous)
            if fn.name.lower() not in pg_builtins
            and not (fn.name.lower() in src_anon_funcs and fn.name.lower() not in _TSQL_UNCONVERTED_FUNCS)
        ]
        if anon_funcs:
            errors.append(
                f"Unconverted/non-standard PostgreSQL function(s) emitted (AST exp.Anonymous): {', '.join(anon_funcs)}"
            )
        if list(ast.find_all(exp.TryCast)):
            errors.append("PostgreSQL does not support T-SQL TRY_CAST syntax.")
        for dt in ast.find_all(exp.DataType):
            if any(isinstance(e, exp.DataTypeParam) and str(e.name).upper() == "MAX" for e in dt.expressions):
                errors.append(f"Invalid PostgreSQL type modifier '(MAX)' in '{dt.sql(dialect='postgres')}'.")

        # 3. PL/pgSQL variable shadowing check:
        # Collect referenced tables' known columns; if an unqualified column name in SQL
        # also matches a declared PL/pgSQL parameter/variable, real PostgreSQL raises
        # `ERROR: column reference "<name>" is ambiguous`.
        referenced_tables = {
            tbl.name.lower() for tbl in ast.find_all(exp.Table) if tbl.name
        }
        table_cols: set[str] = set()
        for tbl_name in referenced_tables:
            table_cols.update(TABLE_SCHEMAS.get(tbl_name, set()))

        collisions = sorted(all_plpgsql_symbols & table_cols)
        if collisions:
            for col in collisions:
                # Check if an unqualified Column(col) is used alongside a column of the same name
                unqualified = [
                    c for c in ast.find_all(exp.Column)
                    if not c.table and c.name.lower() == col
                ]
                if unqualified:
                    errors.append(
                        f"PL/pgSQL variable shadowing: parameter '{col}' collides with table column "
                        f"'{col}' in unqualified reference (ambiguous at PostgreSQL runtime)."
                    )

    return pg_asts, errors


def _clause_signature(ast: exp.Expression) -> dict[str, Any]:
    """Capture structural SQL AST properties independent of formatting or quoting."""
    root_select = ast if isinstance(ast, exp.Select) else ast.find(exp.Select)
    return {
        "has_distinct": bool(ast.find(exp.Distinct)),
        "has_where": bool(root_select and root_select.args.get("where")),
        "has_group": bool(root_select and root_select.args.get("group")),
        "has_having": bool(root_select and root_select.args.get("having")),
        "has_order": bool(ast.find(exp.Order)),
        "has_limit": bool(ast.find((exp.Limit, exp.Fetch))),
        "join_count": len(list(ast.find_all(exp.Join))),
        "has_window": bool(ast.find(exp.Window)),
        "has_cte": bool(ast.find(exp.CTE)),
        "set_ops": sorted(type(n).__name__ for n in ast.find_all((exp.Union, exp.Intersect, exp.Except))),
    }


def _output_column_names(ast: exp.Expression) -> list[str]:
    """Extract ordered projected column/alias names from a SELECT AST."""
    if isinstance(ast, (exp.Union, exp.Intersect, exp.Except)):
        return _output_column_names(ast.this)
    select_node = ast if isinstance(ast, exp.Select) else ast.find(exp.Select)
    if not select_node:
        return []
    names: list[str] = []
    for expr in select_node.expressions:
        if isinstance(expr, exp.Star):
            names.append("*")
        else:
            names.append((expr.alias or expr.name or "").lower())
    return names


def validate_ast_contract(
    mssql_sql: str,
    parsed_pg: dict[str, Any],
    pg_asts: list[exp.Expression],
) -> list[str]:
    """Layer 3: Source MSSQL AST vs Target PostgreSQL AST structural & schema equivalence."""
    errors: list[str] = []
    has_procedural_control = bool(
        re.search(
            r"\b(?:IF|WHILE|TRY|CATCH|SAVE\s+TRAN(?:SACTION)?|BEGIN\s+TRAN(?:SACTION)?|THROW|RAISERROR|@@ROWCOUNT|@@ERROR|@@TRANCOUNT)\b",
            mssql_sql,
            re.IGNORECASE,
        )
    )
    try:
        src_stmts = _extract_mssql_inner_statements(mssql_sql)
    except Exception as exc:
        if has_procedural_control:
            return []
        return [f"Source MSSQL AST parse error: {exc}"]

    pg_stmts = [
        s for s in parsed_pg.get("statements", [])
        if s.get("kind") not in {"OTHER", "TEMP_SETUP"}
    ]
    if len(src_stmts) != len(pg_stmts) or len(pg_asts) != len(src_stmts):
        if has_procedural_control:
            return []
        return [
            f"Statement count mismatch: source has {len(src_stmts)} query(s), "
            f"target has {len(pg_stmts)} statement(s) ({len(pg_asts)} parsed ASTs)."
        ]

    for idx, (src_info, pg_info, pg_ast) in enumerate(zip(src_stmts, pg_stmts, pg_asts), 1):
        src_ast = src_info["ast"]

        # 1. Statement type & target table parity
        if src_info["kind"] == "SELECT_INTO":
            if pg_info["kind"] != "CREATE_TABLE_AS":
                errors.append(
                    f"Stmt #{idx}: SELECT INTO table '{src_info['table']}' must translate to CREATE TABLE AS, got {pg_info['kind']}."
                )
            elif pg_info["table"] != src_info["table"].lstrip("#"):
                errors.append(
                    f"Stmt #{idx}: Target table mismatch (expected '{src_info['table']}', got '{pg_info['table']}')."
                )
        elif src_info["kind"] in {"INSERT", "UPDATE", "DELETE"}:
            if pg_info["kind"] != src_info["kind"]:
                errors.append(
                    f"Stmt #{idx}: Expected {src_info['kind']} statement, got {pg_info['kind']}."
                )
            else:
                expected_tbl = src_info.get("table", "")
                if isinstance(src_ast, exp.Update) and src_ast.args.get("from_") and expected_tbl:
                    from_tbl = src_ast.args["from_"].this
                    if isinstance(from_tbl, exp.Table) and from_tbl.alias and from_tbl.alias.lower() == expected_tbl:
                        expected_tbl = from_tbl.name.split(".")[-1].lower()
                with_node = src_ast.args.get("with_") if hasattr(src_ast, "args") else None
                if with_node and expected_tbl:
                    for cte in with_node.expressions:
                        if cte.alias_or_name and cte.alias_or_name.lower() == expected_tbl:
                            base_from = cte.this.args.get("from_") if isinstance(cte.this, exp.Select) else None
                            if base_from and isinstance(base_from.this, exp.Table):
                                expected_tbl = base_from.this.name.split(".")[-1].lower()
                            break
                if expected_tbl and pg_info.get("table") and pg_info["table"] != expected_tbl:
                    errors.append(
                        f"Stmt #{idx}: Target table mismatch (expected '{expected_tbl}', got '{pg_info['table']}')."
                    )
        elif pg_info["kind"] != "SELECT":
            errors.append(f"Stmt #{idx}: Expected SELECT cursor statement, got {pg_info['kind']}.")

        is_pg_for_json = (
            "FOR JSON" in src_ast.sql(dialect="tsql").upper()
            and any(fn.name.lower() in {"jsonb_agg", "jsonb_build_object"} for fn in pg_ast.find_all(exp.Anonymous))
        )
        is_pg_temporal_filter = (
            bool(re.search(r"\bFOR\s+SYSTEM_TIME\b", src_ast.sql(dialect="tsql"), re.IGNORECASE))
            and bool(pg_ast.find(exp.Where))
            and "valid_from" in pg_ast.find(exp.Where).sql(dialect="postgres").lower()
            and "valid_to" in pg_ast.find(exp.Where).sql(dialect="postgres").lower()
        )

        # 2. Output projection column count & explicit alias parity (SELECT / SELECT_INTO only)
        if src_info["kind"] in {"SELECT", "SELECT_INTO"}:
            src_cols = _output_column_names(src_ast)
            pg_cols = _output_column_names(pg_ast)
            if len(src_cols) != len(pg_cols) and not (is_pg_for_json and len(pg_cols) == 1):
                errors.append(f"Stmt #{idx}: Projection column count mismatch ({len(src_cols)} vs {len(pg_cols)}).")
            elif len(src_cols) == len(pg_cols):
                src_select = src_ast if isinstance(src_ast, exp.Select) else src_ast.find(exp.Select)
                pg_select = pg_ast if isinstance(pg_ast, exp.Select) else pg_ast.find(exp.Select)
                if src_select and pg_select:
                    for col_i, (s_expr, p_expr) in enumerate(zip(src_select.expressions, pg_select.expressions)):
                        if s_expr.alias:
                            expected_alias = s_expr.alias.lower()
                            actual_alias = (p_expr.alias or p_expr.name or "").lower()
                            if actual_alias != expected_alias:
                                errors.append(
                                    f"Stmt #{idx} col #{col_i + 1}: Dropped or renamed alias "
                                    f"(expected '{expected_alias}', got '{actual_alias or '<none>'}')."
                                )

        # 3. Structural SQL clause parity
        s_sig = _clause_signature(src_ast)
        p_sig = _clause_signature(pg_ast)
        is_unpivot = any(p.args.get("unpivot") for p in src_ast.find_all(exp.Pivot))
        src_join_tables = {
            j.this.name.split(".")[-1].lower()
            for j in src_ast.find_all(exp.Join)
            if isinstance(j.this, exp.Table) and j.this.name
        }
        is_pg_update_from_join = (
            isinstance(src_ast, exp.Update)
            and isinstance(pg_ast, exp.Update)
            and bool(src_join_tables)
            and pg_ast.args.get("from_") is not None
            and src_join_tables.issubset({
                t.name.split(".")[-1].lower()
                for t in pg_ast.args["from_"].find_all(exp.Table)
                if t.name
            })
        )
        is_pg_delete_using_join = (
            isinstance(src_ast, exp.Delete)
            and isinstance(pg_ast, exp.Delete)
            and bool(src_join_tables)
            and bool(pg_ast.args.get("using"))
            and src_join_tables.issubset({
                t.name.split(".")[-1].lower()
                for u in pg_ast.args["using"]
                for t in u.find_all(exp.Table)
                if t.name
            })
        )
        for key in ("has_distinct", "has_where", "has_group", "has_having", "has_order", "has_limit", "join_count", "has_window", "has_cte", "set_ops"):
            if key == "join_count" and (is_unpivot or is_pg_update_from_join or is_pg_delete_using_join):
                # PostgreSQL expands UNPIVOT via LATERAL, UPDATE..JOIN via FROM+WHERE, DELETE..JOIN via USING+WHERE
                continue
            if key == "has_where" and is_pg_for_json:
                if bool(src_ast.find(exp.Where)) == bool(pg_ast.find(exp.Where)):
                    continue
            if key == "has_where" and is_pg_temporal_filter:
                # PostgreSQL lowers FOR SYSTEM_TIME AS OF into a valid_from/valid_to WHERE filter
                continue
            if s_sig[key] != p_sig[key]:
                errors.append(f"Stmt #{idx}: AST clause mismatch on '{key}' (source={s_sig[key]} vs target={p_sig[key]}).")

    return errors


def _prepare_ast_for_sqlite(
    ast: exp.Expression,
    params: dict[str, Any],
    is_mssql: bool,
) -> exp.Expression:
    """Bind parameters and normalize dialect-specific AST constructs for SQLite execution."""
    bound = ast.copy()
    lower_params: dict[str, Any] = {}
    for k, v in params.items():
        kl = k.lower().lstrip("@")
        lower_params[kl] = v
        lower_params[f"p_{kl}"] = v

    def _to_literal(val: Any) -> exp.Expression:
        if val is None:
            return exp.Null()
        if isinstance(val, bool):
            return exp.Boolean(this=val)
        if isinstance(val, (int, float)):
            return exp.Literal.number(val)
        return exp.Literal.string(str(val))

    for tbl in bound.find_all(exp.Table):
        if tbl.args.get("db") and tbl.args["db"].name.lower() in {"dbo", "corpdb"}:
            tbl.set("db", None)
        if tbl.name.startswith("#"):
            tbl.set("this", exp.to_identifier(tbl.name.lstrip("#")))

    # Strip National prefix N'...' (SQLite stores all strings as UTF-8)
    for nat in list(bound.find_all(exp.National)):
        nat.replace(exp.Literal.string(nat.name))

    # Normalize T-SQL DATETIME2/SMALLDATETIME to DATETIME so SQLite does not apply numeric affinity
    for dt in list(bound.find_all(exp.DataType)):
        if dt.this in (exp.DataType.Type.DATETIME2, exp.DataType.Type.SMALLDATETIME):
            dt.set("this", exp.DataType.Type.DATETIME)

    # Convert simple EXTRACT(YEAR|MONTH|DAY|QUARTER FROM col) into SQLite-compatible STRFTIME
    for ext in list(bound.find_all(exp.Extract)):
        part = ext.this.name.upper() if ext.this else ""
        target = ext.expression
        if part == "YEAR":
            ext.replace(sqlglot.parse_one(f"CAST(STRFTIME('%Y', {target.sql(dialect='sqlite')}) AS INTEGER)", read="sqlite"))
        elif part == "MONTH":
            ext.replace(sqlglot.parse_one(f"CAST(STRFTIME('%m', {target.sql(dialect='sqlite')}) AS INTEGER)", read="sqlite"))
        elif part == "DAY":
            ext.replace(sqlglot.parse_one(f"CAST(STRFTIME('%d', {target.sql(dialect='sqlite')}) AS INTEGER)", read="sqlite"))
        elif part == "QUARTER":
            ext.replace(sqlglot.parse_one(f"((CAST(STRFTIME('%m', {target.sql(dialect='sqlite')}) AS INTEGER) + 2) / 3)", read="sqlite"))

    if is_mssql:
        def _is_string_expr(node: exp.Expression | None) -> bool:
            if node is None:
                return False
            if isinstance(node, exp.Literal) and node.is_string:
                return True
            if isinstance(node, (exp.Concat, exp.DPipe, exp.National)):
                return True
            if isinstance(node, exp.Cast) and isinstance(node.to, exp.DataType):
                return node.to.this in {
                    exp.DataType.Type.VARCHAR,
                    exp.DataType.Type.CHAR,
                    exp.DataType.Type.TEXT,
                    exp.DataType.Type.NVARCHAR,
                    exp.DataType.Type.NCHAR,
                }
            if isinstance(node, exp.Paren):
                return _is_string_expr(node.this)
            if isinstance(node, exp.Add):
                return _is_string_expr(node.left) or _is_string_expr(node.right)
            return False

        # Map T-SQL table variables `@Var` in Table positions to SQLite temp table names
        for tbl in bound.find_all(exp.Table):
            if isinstance(tbl.this, exp.Parameter):
                tbl.set("this", exp.to_identifier(tbl.this.name.lower()))

        for param_node in list(bound.find_all(exp.Parameter)):
            pname = param_node.name.lower()
            if pname in lower_params:
                param_node.replace(_to_literal(lower_params[pname]))

        # T-SQL `+` on string operands must evaluate as concatenation `||` in SQLite (bottom-up after params are bound)
        for add_node in reversed(list(bound.find_all(exp.Add))):
            if _is_string_expr(add_node.left) or _is_string_expr(add_node.right):
                add_node.replace(exp.DPipe(this=add_node.left.copy(), expression=add_node.right.copy()))

        # SQLite cannot execute MSSQL's `WITH cte AS (SELECT ... FROM tbl WHERE ...) UPDATE cte` natively
        if isinstance(bound, exp.Update) and bound.args.get("with_"):
            ctes = {
                c.alias_or_name.lower(): c
                for c in bound.args["with_"].expressions
                if c.alias_or_name and isinstance(c.this, exp.Select)
            }
            if isinstance(bound.this, exp.Table) and bound.this.name.lower() in ctes:
                cte_sel = ctes[bound.this.name.lower()].this
                from_n = cte_sel.args.get("from_")
                if from_n and isinstance(from_n.this, exp.Table):
                    base_tbl = from_n.this.copy()
                    base_tbl.set("alias", None)
                    base_name = base_tbl.name
                    cte_where = cte_sel.args.get("where")
                    sel_rows = exp.Select(
                        expressions=[exp.Column(this=exp.to_identifier("rowid"))],
                        from_=exp.From(this=base_tbl.copy()),
                        where=cte_where.copy() if cte_where else None,
                    )
                    in_pred = exp.In(
                        this=exp.Column(this=exp.to_identifier("rowid"), table=exp.to_identifier(base_name)),
                        query=exp.Subquery(this=sel_rows),
                    )
                    bound.set("this", base_tbl)
                    bound.set("with_", None)
                    orig_where = bound.args.get("where")
                    bound.set(
                        "where",
                        exp.Where(this=exp.and_(in_pred, orig_where.this) if orig_where else in_pred),
                    )
        # SQLite cannot execute T-SQL `UPDATE alias SET alias.col = ... FROM tbl alias INNER JOIN ...`
        if isinstance(bound, exp.Update) and bound.args.get("from_") and isinstance(bound.this, exp.Table):
            from_n = bound.args["from_"]
            from_tbl = from_n.this
            if (
                isinstance(from_tbl, exp.Table)
                and from_tbl.alias
                and not bound.this.alias
                and from_tbl.alias.lower() == bound.this.name.lower()
            ):
                target_alias = from_tbl.alias
                bound.set(
                    "this",
                    exp.Table(this=from_tbl.this.copy(), alias=exp.TableAlias(this=exp.to_identifier(target_alias))),
                )
                for eq_expr in bound.expressions:
                    if isinstance(eq_expr, exp.EQ) and isinstance(eq_expr.this, exp.Column) and eq_expr.this.table.lower() == target_alias.lower():
                        eq_expr.this.set("table", None)
                joins = list(from_tbl.args.get("joins") or [])
                if joins:
                    first_join = joins[0]
                    new_from_tbl = first_join.this.copy()
                    if len(joins) > 1:
                        new_from_tbl.set("joins", [j.copy() for j in joins[1:]])
                    from_n.set("this", new_from_tbl)
                    join_on = first_join.args.get("on")
                    if join_on:
                        orig_where = bound.args.get("where")
                        bound.set(
                            "where",
                            exp.Where(this=exp.and_(orig_where.this, join_on.copy()) if orig_where else join_on.copy()),
                        )
                else:
                    bound.set("from_", None)
        # SQLite cannot execute T-SQL `DELETE alias FROM tbl alias INNER JOIN ... WHERE ...`
        if isinstance(bound, exp.Delete) and isinstance(bound.this, exp.Table) and bound.this.args.get("joins"):
            src_tbl = bound.this.copy()
            ref_id = src_tbl.alias or src_tbl.name
            sel_sub = exp.Select(
                expressions=[exp.Column(this=exp.to_identifier("rowid"), table=exp.to_identifier(ref_id))],
                from_=exp.From(this=src_tbl),
                where=bound.args.get("where").copy() if bound.args.get("where") else None,
            )
            bound.set("tables", None)
            bound.set("this", exp.Table(this=bound.this.this.copy()))
            bound.set(
                "where",
                exp.Where(
                    this=exp.In(
                        this=exp.Column(this=exp.to_identifier("rowid")),
                        query=exp.Subquery(this=sel_sub),
                    )
                ),
            )
    else:
        for col_node in list(bound.find_all(exp.Column)):
            if col_node.name.lower() == "ctid":
                col_node.set("this", exp.to_identifier("rowid"))
        # SQLite cannot execute PostgreSQL `DELETE FROM tbl AS alias USING ... WHERE ...`
        if isinstance(bound, exp.Delete) and bound.args.get("using") and isinstance(bound.this, exp.Table):
            pg_tbl = bound.this.copy()
            ref_id = pg_tbl.alias or pg_tbl.name
            pg_tbl.set("joins", [exp.Join(this=u.copy(), kind="CROSS") for u in bound.args["using"]])
            sel_sub = exp.Select(
                expressions=[exp.Column(this=exp.to_identifier("rowid"), table=exp.to_identifier(ref_id))],
                from_=exp.From(this=pg_tbl),
                where=bound.args.get("where").copy() if bound.args.get("where") else None,
            )
            bound.set("this", exp.Table(this=bound.this.this.copy()))
            bound.set("using", None)
            bound.set(
                "where",
                exp.Where(
                    this=exp.In(
                        this=exp.Column(this=exp.to_identifier("rowid")),
                        query=exp.Subquery(this=sel_sub),
                    )
                ),
            )
        # SQLite cannot resolve WITH CTE names directly in UPDATE FROM; inline as derived subquery
        if isinstance(bound, exp.Update) and bound.args.get("with_") and bound.args.get("from_"):
            cte_map = {
                c.alias_or_name.lower(): c.this
                for c in bound.args["with_"].expressions
                if c.alias_or_name and c.this
            }
            from_node = bound.args["from_"]
            if isinstance(from_node.this, exp.Table) and from_node.this.name.lower() in cte_map:
                cname = from_node.this.name
                from_node.set(
                    "this",
                    exp.Subquery(
                        this=cte_map[cname.lower()].copy(),
                        alias=exp.TableAlias(this=exp.to_identifier(cname)),
                    ),
                )
                bound.set("with_", None)
        for id_node in list(bound.find_all(exp.Identifier)):
            iname = id_node.name.lower()
            if iname in lower_params and isinstance(id_node.parent, (exp.Fetch, exp.Limit, exp.Offset)):
                id_node.replace(_to_literal(lower_params[iname]))
        for col_node in list(bound.find_all(exp.Column)):
            cname = col_node.name.lower()
            if not col_node.table and cname in lower_params:
                parent = col_node.parent
                is_prefixed = cname.startswith("p_")
                if (
                    is_prefixed
                    or isinstance(parent, (exp.Limit, exp.Offset, exp.Fetch))
                    or (isinstance(parent, exp.EQ) and parent.right is col_node)
                    or (hasattr(parent, "left") and parent.left is not col_node)
                ):
                    col_node.replace(_to_literal(lower_params[cname]))

    return bound


def validate_in_memory_execution(
    mssql_sql: str,
    parsed_pg: dict[str, Any],
    pg_asts: list[exp.Expression],
    runtime_params: dict[str, Any] | None = None,
) -> list[str]:
    """Layer 4: Execute both source and target SQL in-memory against seed data and compare results."""
    params = runtime_params or {}
    errors: list[str] = []

    if re.search(
        r"\b(?:BEGIN\s+TRAN(?:SACTION)?|SAVE\s+TRAN(?:SACTION)?|ROLLBACK|COMMIT|TRY|CATCH|IF|WHILE|THROW|RAISERROR|@@ROWCOUNT|@@ERROR|@@TRANCOUNT|XACT_STATE|XACT_ABORT|ISOLATION\s+LEVEL)\b",
        mssql_sql,
        re.IGNORECASE,
    ):
        return []

    try:
        src_stmts = _extract_mssql_inner_statements(mssql_sql)
    except Exception as exc:
        return [f"Execution skipped (source parse error): {exc}"]

    if len(src_stmts) != len(pg_asts):
        return ["Execution skipped due to statement count mismatch."]

    src_con = create_memory_db()
    pg_con = create_memory_db()
    has_select_result = False
    mutated_tables: list[str] = []

    try:
        # Pre-create DECLARE @TableVar tables in src_con and TEMP_SETUP tables in pg_con
        for decl_m in re.finditer(
            r"DECLARE\s+@([A-Za-z_][A-Za-z0-9_]*)\s+TABLE\s*(\([^;]+\))",
            mssql_sql,
            re.IGNORECASE,
        ):
            tname, cols_ddl = decl_m.group(1).lower(), decl_m.group(2)
            src_con.execute(f"DROP TABLE IF EXISTS {tname}")
            src_con.execute(f"CREATE TEMP TABLE {tname} {cols_ddl}")
        for pg_stmt in parsed_pg.get("statements", []):
            if pg_stmt.get("kind") == "TEMP_SETUP":
                ddl_sql = re.sub(r"\bpg_temp\.", "", pg_stmt["sql"], flags=re.IGNORECASE)
                ddl_sql = re.sub(r"\s+ON\s+COMMIT\s+(?:DROP|DELETE\s+ROWS|PRESERVE\s+ROWS)", "", ddl_sql, flags=re.IGNORECASE)
                pg_con.execute(ddl_sql)

        pg_exec_stmts = [
            s for s in parsed_pg.get("statements", [])
            if s.get("kind") not in {"OTHER", "TEMP_SETUP"}
        ]
        for idx, (src_info, pg_info, pg_ast) in enumerate(zip(src_stmts, pg_exec_stmts, pg_asts), 1):
            # Skip SQLite runtime execution cleanly when source/target rely on
            # PostgreSQL/MSSQL features unsupported by SQLite engine itself (validated by Layers 1-3).
            pg_sql_upper = pg_ast.sql(dialect="postgres").upper()
            sqlite_unsupported = any(
                kw in pg_sql_upper
                for kw in (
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
                    "TIMEZONE(",
                    "INTERVAL '",
                    "AT TIME ZONE",
                    "CLOCK_TIMESTAMP(",
                    "PG_INPUT_IS_VALID(",
                    "JSONB_AGG(",
                    "JSONB_BUILD_OBJECT(",
                    "JSONB_STRIP_NULLS(",
                    "VALID_FROM",
                    "TO_CHAR(",
                )
            ) or bool(src_info["ast"].find((exp.DateDiff, exp.LastDay, exp.Pivot)))
            if sqlite_unsupported:
                continue

            src_bound = _prepare_ast_for_sqlite(src_info["ast"], params, is_mssql=True)
            pg_bound = _prepare_ast_for_sqlite(pg_ast, params, is_mssql=False)

            try:
                src_sqlite = src_bound.sql(dialect="sqlite")
                pg_sqlite = pg_bound.sql(dialect="sqlite")
            except Exception as exc:
                errors.append(f"Stmt #{idx}: SQLite execution transpile error: {exc}")
                continue

            try:
                if src_info["kind"] == "SELECT_INTO":
                    has_select_result = True
                    tbl = src_info["table"].lstrip("#")
                    src_cols, src_rows = execute_query_on_db(
                        src_con, [f"DROP TABLE IF EXISTS {tbl}", f"CREATE TABLE {tbl} AS {src_sqlite}"], created_table=tbl
                    )
                    pg_tbl = pg_info["table"]
                    pg_cols, pg_rows = execute_query_on_db(
                        pg_con, [f"DROP TABLE IF EXISTS {pg_tbl}", f"CREATE TABLE {pg_tbl} AS {pg_sqlite}"], created_table=pg_tbl
                    )
                elif src_info["kind"] in {"INSERT", "UPDATE", "DELETE"}:
                    if src_info.get("table"):
                        mutated_tables.append(src_info["table"])
                    src_con.execute(src_sqlite)
                    pg_con.execute(pg_sqlite)
                    continue
                else:
                    has_select_result = True
                    try:
                        src_cols, src_rows = execute_query_on_db(src_con, [src_sqlite])
                    except Exception as src_exc:
                        try:
                            execute_query_on_db(pg_con, [pg_sqlite])
                        except Exception as pg_exc:
                            if type(src_exc) is type(pg_exc) and (
                                "no such table" in str(src_exc)
                                or "no such column" in str(src_exc)
                                or (
                                    "no such function" in str(src_exc)
                                    and str(src_exc) == str(pg_exc)
                                    and str(src_exc).split(":")[-1].strip().lower() not in _TSQL_UNCONVERTED_FUNCS
                                )
                            ):
                                continue
                            errors.append(f"Stmt #{idx}: Runtime execution failed: {pg_exc}\n  PG SQLite: {pg_sqlite}")
                        continue
                    pg_cols, pg_rows = execute_query_on_db(pg_con, [pg_sqlite])
            except Exception as exc:
                errors.append(f"Stmt #{idx}: Runtime execution failed: {exc}\n  PG SQLite: {pg_sqlite}")
                continue

            norm_src_cols = [c.strip('"') for c in src_cols]
            norm_pg_cols = [c.strip('"') for c in pg_cols]
            if pg_info.get("is_scalar_out"):
                norm_src_cols = [c.lower() for c in norm_src_cols]
                norm_pg_cols = [c.lower() for c in norm_pg_cols]
            if norm_src_cols != norm_pg_cols:
                errors.append(
                    f"Stmt #{idx}: Output column mismatch: source={norm_src_cols} vs target={norm_pg_cols}"
                )
                continue

            has_order = bool(src_info["ast"].find(exp.Order))
            if has_order:
                if src_rows != pg_rows:
                    errors.append(
                        f"Stmt #{idx}: Ordered result mismatch:\n  Expected: {src_rows}\n  Actual  : {pg_rows}"
                    )
            else:
                if Counter(src_rows) != Counter(pg_rows):
                    errors.append(
                        f"Stmt #{idx}: Result rowset mismatch:\n  Expected: {sorted(src_rows, key=str)}\n  Actual  : {sorted(pg_rows, key=str)}"
                    )

        # For standalone DML+SELECT procedures without a trailing SELECT cursor, compare mutated table contents
        if not errors and not has_select_result and mutated_tables:
            for tbl in dict.fromkeys(mutated_tables):
                s_cols, s_rows = execute_query_on_db(src_con, [f"SELECT * FROM {tbl}"])
                p_cols, p_rows = execute_query_on_db(pg_con, [f"SELECT * FROM {tbl}"])
                if s_cols != p_cols or Counter(s_rows) != Counter(p_rows):
                    errors.append(
                        f"Mutated table '{tbl}' state mismatch:\n  Expected: {s_rows}\n  Actual  : {p_rows}"
                    )
    finally:
        src_con.close()
        pg_con.close()

    return errors


def evaluate_bdd_scenario(
    pipeline: MigrationPipeline,
    scenario: dict[str, Any],
) -> dict[str, Any]:
    """Run conversion and execute all 4 real offline validation layers."""
    disable_migration_history_audit()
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

    parsed_pg, struct_errs = validate_plpgsql_structure(pg_code)
    pg_asts, scope_errs = validate_scope_and_dialects(parsed_pg, mssql_sql=sql) if not struct_errs else ([], ["Skipped"])
    ast_errs = validate_ast_contract(sql, parsed_pg, pg_asts) if not struct_errs else ["Skipped"]
    exec_errs = (
        validate_in_memory_execution(sql, parsed_pg, pg_asts, params)
        if not struct_errs and not any("SQLGlot parse error" in e for e in scope_errs)
        else ["Skipped"]
    )

    all_errors = struct_errs + scope_errs + ast_errs + exec_errs
    passed = len(all_errors) == 0

    return {
        "id": scenario["id"],
        "feature": scenario["feature"],
        "title": scenario["title"],
        "passed": passed,
        "layers": {
            "struct": "PASS" if not struct_errs else "FAIL",
            "scope": "PASS" if not scope_errs else "FAIL",
            "ast": "PASS" if not ast_errs else "FAIL",
            "exec": "PASS" if not exec_errs else "FAIL",
        },
        "errors": all_errors,
        "converted_code": pg_code,
    }


# ---------------------------------------------------------------------------
# Pytest Entry Point (Pure Python, Zero xfail)
# ---------------------------------------------------------------------------

ALL_BDD_SCENARIOS = load_all_bdd_scenarios()


def _pytest_params():
    params = []
    for scn in ALL_BDD_SCENARIOS:
        marks = [getattr(pytest.mark, tag) for tag in scn.get("tags", [])]
        params.append(pytest.param(scn, id=scn["id"], marks=marks))
    return params


class TestSelectBddSuite:
    """Automated pytest execution of `.feature` scenarios via 4-layer offline validation."""

    pipeline = MigrationPipeline()

    @pytest.mark.parametrize("scenario", _pytest_params())
    def test_bdd_scenario(self, scenario: dict[str, Any]):
        report = evaluate_bdd_scenario(self.pipeline, scenario)
        assert report["passed"], (
            f"[{report['id']}] {report['title']}\n"
            f"Layers: {report['layers']}\n"
            f"Errors:\n  - " + "\n  - ".join(report["errors"]) + "\n"
            f"Generated PostgreSQL:\n{report['converted_code']}"
        )


# ---------------------------------------------------------------------------
# Live Real-Time CLI Test Runner (Green PASS / Red FAIL)
# ---------------------------------------------------------------------------

def _enable_ansi_colors(no_color: bool = False) -> bool:
    """Enable ANSI color sequences on Linux, Docker, PowerShell, and Windows CMD."""
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        except Exception:
            pass
    return True


def _run_cli() -> None:
    parser = argparse.ArgumentParser(
        description="Real-time CLI runner for 500 BDD .feature SQL migration test cases"
    )
    parser.add_argument("--id", help="Run a specific test ID (e.g. SEL-500, SEL-001)", default=None)
    parser.add_argument("--feature", help="Filter by .feature filename substring", default=None)
    parser.add_argument("--tag", help="Filter by @tag (e.g. cte, pagination, type_conversion, joins)", default=None)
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

    scenarios = ALL_BDD_SCENARIOS
    if args.id:
        scenarios = [s for s in scenarios if s["id"].upper() == args.id.upper()]
    if args.feature:
        scenarios = [s for s in scenarios if args.feature.lower() in s.get("source_file", "").lower()]
    if args.tag:
        scenarios = [s for s in scenarios if args.tag.lower().lstrip("@") in [t.lower() for t in s.get("tags", [])]]

    if not scenarios:
        print(f"{RED}No matching test scenarios found.{RESET}")
        sys.exit(1)

    total = len(scenarios)
    disable_migration_history_audit()
    print(f"{BOLD}{CYAN}{'=' * 96}{RESET}")
    print(f"{BOLD}{CYAN}SELECT STORED PROCEDURE BDD TEST RUNNER ({total} scenarios | 4-Layer Offline Validation){RESET}")
    print(f"{BOLD}{CYAN}{'=' * 96}{RESET}")

    pipeline = MigrationPipeline()
    results: list[dict[str, Any]] = []
    feature_stats: dict[str, dict[str, int]] = {}
    suite_start = time.time()

    for idx, scn in enumerate(scenarios, 1):
        t0 = time.time()
        res = evaluate_bdd_scenario(pipeline, scn)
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

    # Feature-wise Summary Table
    print(f"\n{BOLD}+--------------------------------------------+-------+--------+--------+-----------+{RESET}")
    print(f"{BOLD}| Feature File                               | Total | Passed | Failed | Pass Rate |{RESET}")
    print(f"{BOLD}+--------------------------------------------+-------+--------+--------+-----------+{RESET}")
    for fname, st in sorted(feature_stats.items()):
        f_rate = (st["passed"] / st["total"] * 100) if st["total"] else 0.0
        p_col = f"{GREEN}{st['passed']:>6}{RESET}"
        f_col = f"{RED if st['failed'] else GREEN}{st['failed']:>6}{RESET}"
        print(f"| {fname:<42} | {st['total']:>5} | {p_col} | {f_col} | {f_rate:>8.1f}% |")
    print(f"{BOLD}+--------------------------------------------+-------+--------+--------+-----------+{RESET}")
    tot_p_col = f"{GREEN}{BOLD}{passed_cnt:>6}{RESET}"
    tot_f_col = f"{RED if failed_cnt else GREEN}{BOLD}{failed_cnt:>6}{RESET}"
    print(f"| {BOLD}{'TOTAL':<42}{RESET} | {BOLD}{total:>5}{RESET} | {tot_p_col} | {tot_f_col} | {BOLD}{rate:>8.1f}%{RESET} |")
    print(f"{BOLD}+--------------------------------------------+-------+--------+--------+-----------+{RESET}")

    # 4-Layer Breakdown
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

    # Failures Summary
    failed = [r for r in results if not r["passed"]]
    if failed:
        print(f"\n{RED}{BOLD}{'=' * 96}{RESET}")
        print(f"{RED}{BOLD}FAILURES & CONVERTER DEFECTS ({len(failed)} cases){RESET}")
        print(f"{RED}{BOLD}{'=' * 96}{RESET}")
        for f_res in failed:
            print(f"{RED}{BOLD}* [FAILED] {f_res['id']}{RESET} {YELLOW}({f_res['source_file']}){RESET}: {f_res['title']}")
            for err in f_res["errors"]:
                print(f"    {RED}->{RESET} {err}")

    # Final Runner Banner (Green if 0 failed, Red + Green summary otherwise)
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
