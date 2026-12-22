"""Integration and live PostgreSQL tests for MSSQL-to-PostgreSQL identity retrieval.

Covers:
- SCOPE_IDENTITY() preferring INSERT ... RETURNING ... INTO (with guarded fallback)
- @@IDENTITY preserving trigger-generated identities via guarded session-wide LASTVAL()
- IDENT_CURRENT('table') dynamic cross-session catalog lookup via pg_catalog.pg_sequences
- SP_INS_098 and SP_INS_099 conversions, multiple sequences, triggers, and concurrent inserts
"""

from __future__ import annotations

import re
import psycopg
import pytest

from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.database.connection import engine
from src.formatters.registry import output_formatter_registry
from src.generators.postgres_generator import PostgreSQLGenerator
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor


def _convert_ir_and_sql(source_sql: str):
    tree = MSSQLParser().parse(source_sql)
    ir = MSSQLIRVisitor().visit(tree)[0]
    pg_ir = MSSQLProcedureConverter().convert(ir)
    raw_sql = PostgreSQLGenerator().generate(pg_ir)
    formatter = output_formatter_registry.get("postgres")
    try:
        sql = formatter.format(raw_sql)
    except Exception:
        sql = raw_sql
    return pg_ir, sql


def _pg_dsn() -> str:
    return engine.url.render_as_string(hide_password=False).replace(
        "postgresql+psycopg://", "postgresql://"
    )


@pytest.fixture(scope="module")
def pg_conn():
    """Isolated PostgreSQL schema fixture for identity retrieval execution tests."""
    with psycopg.connect(_pg_dsn(), autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS _ident_suite CASCADE")
            cur.execute("CREATE SCHEMA _ident_suite")
            cur.execute(
                """
                CREATE TABLE _ident_suite.parentorders (
                    parentid INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    ordercode VARCHAR(30)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE _ident_suite.identityitems (
                    itemid INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    itemname VARCHAR(50),
                    qty INTEGER,
                    unitprice NUMERIC(10, 2),
                    totalval NUMERIC(10, 2)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE _ident_suite.importlogs (
                    logid INTEGER GENERATED ALWAYS AS IDENTITY (START WITH 1000) PRIMARY KEY,
                    batchid INTEGER,
                    loglevel VARCHAR(20),
                    message TEXT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE _ident_suite.triggeraudit (
                    auditid INTEGER GENERATED ALWAYS AS IDENTITY (START WITH 500) PRIMARY KEY,
                    source_table VARCHAR(50)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE _ident_suite.customorders (
                    customid INTEGER GENERATED ALWAYS AS IDENTITY (START WITH 100 INCREMENT BY 5) PRIMARY KEY,
                    code VARCHAR(30)
                )
                """
            )
            cur.execute(
                """
                CREATE SEQUENCE _ident_suite.standalone_seq START WITH 9001;
                CREATE TABLE _ident_suite.plain_no_ident (
                    plainid INT PRIMARY KEY,
                    seq_val BIGINT DEFAULT nextval('_ident_suite.standalone_seq')
                );
                CREATE TABLE _ident_suite.multi_seq_items (
                    itemid INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    ticket_num BIGINT DEFAULT nextval('_ident_suite.standalone_seq'),
                    note VARCHAR(50)
                );
                """
            )
        try:
            yield conn
        finally:
            with conn.cursor() as cur:
                cur.execute("DROP SCHEMA IF EXISTS _ident_suite CASCADE")


def test_scope_identity_prefers_insert_returning_into():
    source_sql = """
    CREATE PROCEDURE dbo.sp_ins_097
        @OrderCode VARCHAR(30),
        @NewID INT OUTPUT
    AS
    BEGIN
        DECLARE @GeneratedID INT;
        INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode);
        SET @GeneratedID = SCOPE_IDENTITY();
        SET @NewID = @GeneratedID;
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(source_sql)

    assert re.search(r"\bRETURNING\s+parentid\s+INTO\s+p_generatedid\b", pg_sql, re.IGNORECASE)
    assert "LASTVAL()" not in pg_sql.upper()
    assert not any(
        w.get("code") == "IDENTITY_SCOPE_FALLBACK_SEMANTIC_DIFFERENCE"
        for w in pg_ir.metadata["warnings"]
    )


def test_scope_identity_falls_back_gracefully_for_unmapped_table():
    source_sql = """
    CREATE PROCEDURE dbo.sp_scope_unmapped
        @Code VARCHAR(30),
        @NewID INT OUTPUT
    AS
    BEGIN
        INSERT INTO _ident_suite.CustomOrders (Code) VALUES (@Code);
        SET @NewID = SCOPE_IDENTITY();
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(source_sql)

    assert "LASTVAL()" in pg_sql
    assert "object_not_in_prerequisite_state" in pg_sql
    assert any(
        w.get("code") == "IDENTITY_SCOPE_FALLBACK_SEMANTIC_DIFFERENCE"
        for w in pg_ir.metadata["warnings"]
    )


def test_sp_ins_098_at_at_identity_preserves_trigger_semantics_and_warnings():
    source_sql = """
    CREATE PROCEDURE dbo.sp_ins_098
        @OrderCode VARCHAR(30)
    AS
    BEGIN
        DECLARE @LastIdent INT;
        INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode);
        SET @LastIdent = @@IDENTITY;
        INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message)
        VALUES (@LastIdent, 'INFO', 'Created ParentOrder');
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(source_sql)

    assert "pg_catalog.pg_trigger" in pg_sql
    assert "LASTVAL()" in pg_sql
    assert "CURRVAL(_ident_seq)" in pg_sql
    assert "object_not_in_prerequisite_state" in pg_sql
    assert not re.search(r"\bRETURNING\s+parentid\s+INTO\b", pg_sql, re.IGNORECASE)
    assert any(
        w.get("code") == "IDENTITY_TRIGGER_SEMANTIC_DIFFERENCE"
        for w in pg_ir.metadata["warnings"]
    )


def test_sp_ins_099_ident_current_uses_dynamic_catalog_sequence_lookup():
    source_sql = """
    CREATE PROCEDURE dbo.sp_ins_099
        @ItemName VARCHAR(50)
    AS
    BEGIN
        DECLARE @CurrentIdent INT;
        INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal)
        VALUES (@ItemName, 2, 10.00, 20.00);
        SET @CurrentIdent = IDENT_CURRENT('dbo.IdentityItems');
        INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message)
        VALUES (@CurrentIdent, 'INFO', 'IDENT_CURRENT logged');
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(source_sql)

    assert "pg_catalog.pg_sequences" in pg_sql
    assert "s.last_value" in pg_sql
    assert "FROM identityitems_itemid_seq" not in pg_sql.lower()
    assert any(
        w.get("code") == "IDENTITY_TABLE_WIDE_SEMANTIC_DIFFERENCE"
        for w in pg_ir.metadata["warnings"]
    )


def test_inline_ident_current_null_and_uninitialized_sequences(pg_conn):
    source_sql = """
    CREATE PROCEDURE _ident_suite.sp_sel_custom_ident
    AS
    BEGIN
        SELECT IDENT_CURRENT('_ident_suite.CustomOrders') AS CurrentCustomID;
    END;
    """
    null_sql = """
    CREATE PROCEDURE _ident_suite.sp_sel_ident_null
        @OutVal INT OUTPUT
    AS
    BEGIN
        SET @OutVal = IDENT_CURRENT(NULL);
    END;
    """
    no_ident_sql = """
    CREATE PROCEDURE _ident_suite.sp_sel_plain_ident
        @OutVal INT OUTPUT
    AS
    BEGIN
        SET @OutVal = IDENT_CURRENT('_ident_suite.plain_no_ident');
    END;
    """
    _, pg_sql = _convert_ir_and_sql(source_sql)
    _, pg_null_sql = _convert_ir_and_sql(null_sql)
    _, pg_no_ident_sql = _convert_ir_and_sql(no_ident_sql)

    assert "INOUT P_CURRENTCUSTOMID BIGINT" in pg_sql.upper()
    assert "REGCLASS DEFAULT" not in pg_sql.upper()

    with pg_conn.cursor() as cur:
        cur.execute("TRUNCATE _ident_suite.customorders RESTART IDENTITY")
        cur.execute(pg_sql)
        cur.execute(pg_null_sql)
        cur.execute(pg_no_ident_sql)

        # Uninitialized sequence returns NULL cleanly
        cur.execute("CALL _ident_suite.sp_sel_custom_ident(NULL)")
        assert cur.fetchone()[0] is None

        # IDENT_CURRENT(NULL) and table without identity return NULL
        cur.execute("CALL _ident_suite.sp_sel_ident_null(NULL)")
        assert cur.fetchone()[0] is None
        cur.execute("CALL _ident_suite.sp_sel_plain_ident(NULL)")
        assert cur.fetchone()[0] is None

        # After insert, returns generated sequence value
        cur.execute("INSERT INTO _ident_suite.customorders (code) VALUES ('INIT-1')")
        cur.execute("CALL _ident_suite.sp_sel_custom_ident(NULL)")
        assert cur.fetchone()[0] == 100


def test_live_sp_ins_098_trigger_vs_scope_identity_behavior(pg_conn):
    sp_098_sql = """
    CREATE PROCEDURE _ident_suite.sp_ins_098_live
        @OrderCode VARCHAR(30)
    AS
    BEGIN
        DECLARE @LastIdent INT;
        INSERT INTO _ident_suite.ParentOrders (OrderCode) VALUES (@OrderCode);
        SET @LastIdent = @@IDENTITY;
        INSERT INTO _ident_suite.ImportLogs (BatchID, LogLevel, Message)
        VALUES (@LastIdent, 'INFO', 'Created ParentOrder');
    END;
    """
    sp_scope_sql = """
    CREATE PROCEDURE dbo.sp_scope_live
        @OrderCode VARCHAR(30),
        @ScopedID INT OUTPUT
    AS
    BEGIN
        INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode);
        SET @ScopedID = SCOPE_IDENTITY();
    END;
    """
    _, pg_098 = _convert_ir_and_sql(sp_098_sql)

    _, pg_scope = _convert_ir_and_sql(sp_scope_sql)
    # Scope RETURNING requires parentorders metadata -> map ParentID via dbo.ParentOrders;
    # rewrite schema reference to _ident_suite for isolated live execution.
    assert re.search(r"\bRETURNING\s+parentid\s+INTO\s+p_scopedid\b", pg_scope, re.IGNORECASE)
    pg_scope = pg_scope.replace("dbo.", "_ident_suite.")

    with pg_conn.cursor() as cur:
        cur.execute("TRUNCATE _ident_suite.parentorders, _ident_suite.importlogs, _ident_suite.triggeraudit RESTART IDENTITY")
        cur.execute(pg_098)
        cur.execute(pg_scope)

        # 1. Without trigger: @@IDENTITY captures ParentOrders.ParentID (= 1)
        cur.execute("CALL _ident_suite.sp_ins_098_live('NO-TRG')")
        cur.execute("SELECT batchid, message FROM _ident_suite.importlogs ORDER BY logid DESC LIMIT 1")
        assert cur.fetchone() == (1, "Created ParentOrder")

        # 2. Install AFTER INSERT trigger inserting into TriggerAudit (START WITH 500)
        cur.execute(
            """
            CREATE OR REPLACE FUNCTION _ident_suite.fn_parentorders_after_ins()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                INSERT INTO _ident_suite.triggeraudit (source_table) VALUES ('parentorders');
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER trg_parentorders_after_ins
            AFTER INSERT ON _ident_suite.parentorders
            FOR EACH ROW EXECUTE FUNCTION _ident_suite.fn_parentorders_after_ins();
            """
        )

        # @@IDENTITY captures trigger-generated AuditID (= 500)
        cur.execute("CALL _ident_suite.sp_ins_098_live('WITH-TRG')")
        cur.execute("SELECT batchid FROM _ident_suite.importlogs ORDER BY logid DESC LIMIT 1")
        assert cur.fetchone()[0] == 500

        # SCOPE_IDENTITY() captures ParentOrders.ParentID (= 3), ignoring trigger (= 501)
        cur.execute("CALL _ident_suite.sp_scope_live('SCOPE-WITH-TRG', NULL)")
        assert cur.fetchone()[0] == 3

        cur.execute("DROP TRIGGER trg_parentorders_after_ins ON _ident_suite.parentorders")


def test_live_at_at_identity_ignores_non_identity_sequences(pg_conn):
    sp_plain_sql = """
    CREATE PROCEDURE _ident_suite.sp_plain_at_identity
        @PlainID INT,
        @OutIdent INT OUTPUT
    AS
    BEGIN
        INSERT INTO _ident_suite.plain_no_ident (PlainID) VALUES (@PlainID);
        SET @OutIdent = @@IDENTITY;
    END;
    """
    sp_multi_col_sql = """
    CREATE PROCEDURE _ident_suite.sp_multi_col_at_identity
        @Note VARCHAR(50),
        @OutIdent INT OUTPUT
    AS
    BEGIN
        INSERT INTO _ident_suite.multi_seq_items (Note) VALUES (@Note);
        SET @OutIdent = @@IDENTITY;
    END;
    """
    _, pg_plain = _convert_ir_and_sql(sp_plain_sql)
    _, pg_multi_col = _convert_ir_and_sql(sp_multi_col_sql)

    with pg_conn.cursor() as cur:
        cur.execute("TRUNCATE _ident_suite.plain_no_ident, _ident_suite.multi_seq_items RESTART IDENTITY")
        cur.execute(pg_plain)
        cur.execute(pg_multi_col)

        # Table with only a standalone non-identity sequence default -> @@IDENTITY returns NULL (not 9001)
        cur.execute("CALL _ident_suite.sp_plain_at_identity(10, NULL)")
        assert cur.fetchone()[0] is None

        # Table with both IDENTITY column and standalone DEFAULT nextval(standalone_seq) ->
        # @@IDENTITY captures the IDENTITY column (1), not standalone_seq (9002).
        cur.execute("CALL _ident_suite.sp_multi_col_at_identity('M1', NULL)")
        assert cur.fetchone()[0] == 1


def test_live_sp_ins_098_uninitialized_session_returns_null(pg_conn):
    sp_no_insert = """
    CREATE PROCEDURE _ident_suite.sp_uninit_at_identity
        @OutIdent INT OUTPUT
    AS
    BEGIN
        SET @OutIdent = @@IDENTITY;
    END;
    """
    _, pg_sql = _convert_ir_and_sql(sp_no_insert)
    with psycopg.connect(_pg_dsn(), autocommit=True) as fresh_conn:
        with fresh_conn.cursor() as cur:
            cur.execute(pg_sql)
            cur.execute("CALL _ident_suite.sp_uninit_at_identity(NULL)")
            assert cur.fetchone()[0] is None


def test_live_sp_ins_099_multiple_sequences_and_concurrent_inserts(pg_conn):
    sp_099_sql = """
    CREATE PROCEDURE _ident_suite.sp_ins_099_live
        @ItemName VARCHAR(50),
        @OutIdent INT OUTPUT
    AS
    BEGIN
        DECLARE @CurrentIdent INT;
        INSERT INTO _ident_suite.IdentityItems (ItemName, Qty, UnitPrice, TotalVal)
        VALUES (@ItemName, 2, 10.00, 20.00);
        SET @CurrentIdent = IDENT_CURRENT('_ident_suite.IdentityItems');
        SET @OutIdent = @CurrentIdent;
        INSERT INTO _ident_suite.ImportLogs (BatchID, LogLevel, Message)
        VALUES (@CurrentIdent, 'INFO', 'IDENT_CURRENT logged');
    END;
    """
    sp_multi_seq_sql = """
    CREATE PROCEDURE _ident_suite.sp_multi_seq_live
        @OrderCode VARCHAR(30),
        @ItemName VARCHAR(50),
        @OrderIdent INT OUTPUT,
        @ItemIdent INT OUTPUT,
        @ParentTableCurrent INT OUTPUT,
        @CustomTableCurrent INT OUTPUT
    AS
    BEGIN
        INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode);
        SET @OrderIdent = SCOPE_IDENTITY();

        INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal)
        VALUES (@ItemName, 1, 5.00, 5.00);
        SET @ItemIdent = SCOPE_IDENTITY();

        SET @ParentTableCurrent = IDENT_CURRENT('_ident_suite.ParentOrders');
        SET @CustomTableCurrent = IDENT_CURRENT('_ident_suite.CustomOrders');
    END;
    """
    _, pg_099 = _convert_ir_and_sql(sp_099_sql)
    _, pg_multi = _convert_ir_and_sql(sp_multi_seq_sql)
    pg_multi = pg_multi.replace("dbo.", "_ident_suite.")

    with pg_conn.cursor() as cur:
        cur.execute("TRUNCATE _ident_suite.parentorders, _ident_suite.identityitems, _ident_suite.importlogs, _ident_suite.customorders RESTART IDENTITY")
        cur.execute("SET search_path TO public")
        cur.execute(pg_099)
        cur.execute(pg_multi)

        # Concurrent Session 2 inserts twice into IdentityItems and commits before Session 1 runs sp_ins_099_live
        with psycopg.connect(_pg_dsn()) as conn2:
            with conn2.cursor() as c2:
                c2.execute("INSERT INTO _ident_suite.identityitems (itemname, qty, unitprice, totalval) VALUES ('Concurrent1', 1, 1.00, 1.00)")
                c2.execute("INSERT INTO _ident_suite.identityitems (itemname, qty, unitprice, totalval) VALUES ('Concurrent2', 1, 1.00, 1.00)")
            conn2.commit()

        # Verify table-wide cross-session IDENT_CURRENT before Session 1 inserts into IdentityItems
        cur.execute("CALL _ident_suite.sp_ins_099_live('Bolt', NULL)")
        assert cur.fetchone()[0] == 3
        cur.execute("SELECT batchid FROM _ident_suite.importlogs ORDER BY logid DESC LIMIT 1")
        assert cur.fetchone()[0] == 3

        # Concurrent Session 2 inserts into CustomOrders (START WITH 100, INCREMENT BY 5 -> 100 then 105)
        with psycopg.connect(_pg_dsn()) as conn2:
            with conn2.cursor() as c2:
                c2.execute("INSERT INTO _ident_suite.customorders (code) VALUES ('C1'), ('C2')")
            conn2.commit()

        # Multiple identity sequences in one procedure:
        # OrderIdent captures ParentOrders (1), ItemIdent captures IdentityItems (4),
        # ParentTableCurrent still sees ParentOrders (1), CustomTableCurrent sees Session 2's CustomOrders (105).
        cur.execute("CALL _ident_suite.sp_multi_seq_live('ORD-M1', 'Nut', NULL, NULL, NULL, NULL)")
        assert cur.fetchone() == (1, 4, 1, 105)
