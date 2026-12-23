"""Tests for context-aware MSSQL-to-PostgreSQL transaction & exception handling.

Covers IR analysis, structured warnings/errors, REF CURSOR + INOUT preservation,
XACT_STATE() / savepoint / nesting diagnostics, and live PostgreSQL 18.3 execution.
"""

from __future__ import annotations

import psycopg
import pytest

from src.converters.mssql_to_postgres.procedure_converter import MSSQLProcedureConverter
from src.database.connection import engine
from src.formatters.registry import output_formatter_registry
from src.generators.postgres_generator import (
    PostgreSQLGenerationError,
    PostgreSQLGenerator,
)
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor


def _convert_ir_and_sql(source_sql: str, *, procedure_type: str | None = None):
    tree = MSSQLParser().parse(source_sql)
    ir = MSSQLIRVisitor().visit(tree)[0]
    if procedure_type is not None:
        ir.header.procedure_type = procedure_type
    pg_ir = MSSQLProcedureConverter().convert(ir)
    raw_sql = PostgreSQLGenerator().generate(pg_ir)
    formatter = output_formatter_registry.get("postgres")
    try:
        sql = formatter.format(raw_sql)
    except Exception:
        sql = raw_sql
    return pg_ir, sql


def _convert_ir_only(source_sql: str, *, procedure_type: str | None = None):
    tree = MSSQLParser().parse(source_sql)
    ir = MSSQLIRVisitor().visit(tree)[0]
    if procedure_type is not None:
        ir.header.procedure_type = procedure_type
    return MSSQLProcedureConverter().convert(ir)


@pytest.fixture(scope="module")
def pg_conn():
    """Isolated PostgreSQL schema fixture verified on live PostgreSQL."""
    dsn = engine.url.render_as_string(hide_password=False).replace(
        "postgresql+psycopg://", "postgresql://"
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS _tx_ctx_suite CASCADE")
            cur.execute("CREATE SCHEMA _tx_ctx_suite")
            cur.execute(
                """
                CREATE TABLE _tx_ctx_suite.accounts (
                    accountid INT PRIMARY KEY,
                    balance NUMERIC(12, 2) NOT NULL CHECK (balance >= 0)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE _tx_ctx_suite.audit_log (
                    id SERIAL PRIMARY KEY,
                    note TEXT NOT NULL
                )
                """
            )
        yield conn
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS _tx_ctx_suite CASCADE")


@pytest.fixture(autouse=True)
def _reset_suite_rows(pg_conn):
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("TRUNCATE _tx_ctx_suite.accounts, _tx_ctx_suite.audit_log RESTART IDENTITY")
        cur.execute("INSERT INTO _tx_ctx_suite.accounts (accountid, balance) VALUES (1, 100.00), (2, 200.00)")


# ---------------------------------------------------------------------------
# 1. Context Analysis & Incompatible Case Detection
# ---------------------------------------------------------------------------


def test_nested_transactions_supported_in_compatible_contexts(pg_conn):
    sql = """
    CREATE PROCEDURE _tx_ctx_suite.sp_nested AS
    BEGIN
        BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 10 WHERE accountid = 1;
            BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.accounts SET balance = balance + 20 WHERE accountid = 2;
            COMMIT TRANSACTION;
        COMMIT TRANSACTION;
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(sql)
    tx_ctx = pg_ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "procedure_managed"
    assert tx_ctx["has_nested_transactions"] is True
    assert tx_ctx["max_transaction_depth"] == 2
    assert not tx_ctx["issues"]
    # Inner COMMIT is omitted; only outermost COMMIT finalizes the PostgreSQL transaction
    assert "Nested COMMIT omitted" in pg_sql
    assert pg_sql.count("\n    COMMIT;") == 1

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)
        cur.execute("CALL _tx_ctx_suite.sp_nested()")
        cur.execute(
            "SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid"
        )
        assert [(r[0], float(r[1])) for r in cur.fetchall()] == [
            (1, 110.00),
            (2, 220.00),
        ]


def test_savepoint_subtransaction_conversion_and_live_execution(pg_conn):
    sql = """
    CREATE PROCEDURE _tx_ctx_suite.sp_savepoint AS
    BEGIN
        BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 10 WHERE accountid = 1;
            SAVE TRANSACTION sp_before_second;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 20 WHERE accountid = 2;
            ROLLBACK TRANSACTION sp_before_second;
        COMMIT TRANSACTION;
    END;
    """
    pg_ir, pg_sql = _convert_ir_and_sql(sql)
    tx_ctx = pg_ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "procedure_managed"
    assert tx_ctx["has_savepoints"] is True
    assert not tx_ctx["issues"]
    assert "SAVEPOINT " not in pg_sql
    assert "ROLLBACK TO SAVEPOINT" not in pg_sql
    assert "EXCEPTION WHEN SQLSTATE 'PS001'" in pg_sql
    assert "RAISE SQLSTATE 'PS001';" in pg_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)
        cur.execute("CALL _tx_ctx_suite.sp_savepoint()")
        cur.execute(
            "SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid"
        )
        assert [(r[0], float(r[1])) for r in cur.fetchall()] == [
            (1, 110.00),
            (2, 200.00),
        ]


def test_xact_state_non_guard_rejected_without_silent_zero():
    for label, sql in [
        (
            "outside_catch",
            "CREATE PROCEDURE _tx_ctx_suite.sp_xs1 AS BEGIN IF XACT_STATE() = 1 COMMIT; END;",
        ),
        (
            "committable_in_catch",
            "CREATE PROCEDURE _tx_ctx_suite.sp_xs2 AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 50 WHERE accountid = 1; END TRY BEGIN CATCH IF XACT_STATE() = 1 COMMIT; END CATCH; END;",
        ),
        (
            "scalar_projection",
            "CREATE PROCEDURE _tx_ctx_suite.sp_xs3 AS BEGIN SELECT XACT_STATE() AS st; END;",
        ),
    ]:
        pg_ir = _convert_ir_only(sql)
        assert pg_ir.metadata["transaction_context"]["ownership"] == "incompatible", label
        assert any(
            w.get("reason_code") == "XACT_STATE_UNSUPPORTED"
            for w in pg_ir.metadata["warnings"]
        ), label
        with pytest.raises(PostgreSQLGenerationError):
            PostgreSQLGenerator().generate(pg_ir)


def test_xact_state_catch_diagnostic_and_cursor_before_throw_converted_safely():
    pg_ir = _convert_ir_only(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_xs_catch AS
        BEGIN
            BEGIN TRY
                UPDATE _tx_ctx_suite.accounts SET balance = 50 WHERE accountid = 1;
            END TRY
            BEGIN CATCH
                DECLARE @TransactionState INT = XACT_STATE();
                IF XACT_STATE() <> 0
                    ROLLBACK TRANSACTION;
                SELECT ERROR_NUMBER() AS ErrorNumber, @TransactionState AS TransactionState;
                THROW;
            END CATCH;
        END;
        """
    )
    assert any(
        warning.get("code") == "XACT_STATE_SEMANTIC_DIFFERENCE"
        for warning in pg_ir.metadata["warnings"]
    )
    assert any(
        warning.get("code") == "CATCH_DIAGNOSTIC_PROPAGATED_IN_EXCEPTION"
        for warning in pg_ir.metadata["warnings"]
    )
    assert not any(
        warning.get("reason_code") == "XACT_STATE_UNSUPPORTED"
        for warning in pg_ir.metadata["warnings"]
    )
    pg_sql = PostgreSQLGenerator().generate(pg_ir)
    assert "NULL::INTEGER" not in pg_sql and "CAST(NULL AS INT)" not in pg_sql
    assert "CASE SQLSTATE" not in pg_sql
    assert "PERFORM " not in pg_sql
    assert "DETAIL = " in pg_sql
    assert "pg_sqlstate=%s" in pg_sql
    assert "mssql_error_number=UNSUPPORTED_IN_POSTGRESQL" in pg_sql
    assert "mssql_xact_state=UNSUPPORTED_IN_POSTGRESQL" in pg_sql
    assert "refcursor" not in pg_sql
    assert "ROLLBACK;" not in pg_sql


def test_error_number_variable_rewrite_preserves_declaration_and_select_alias():
    proc = MSSQLIRVisitor().visit(
        MSSQLParser().parse(
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_error_number_alias AS
            BEGIN
                BEGIN TRY
                    SELECT 1;
                END TRY
                BEGIN CATCH
                    DECLARE @ErrorNumber INT = ERROR_NUMBER();
                    SELECT @ErrorNumber AS ErrorNumber;
                END CATCH;
            END;
            """
        )
    )[0]
    MSSQLProcedureConverter._inline_error_number_variables(proc)
    catch = next(
        statement
        for statement in MSSQLProcedureConverter._walk_statements(proc.body)
        if statement.attributes.get("handler_type") == "TRY_CATCH"
    )
    declaration, select = catch.attributes["catch_body"]
    assert declaration.original_sql == (
        "DECLARE @ErrorNumber INT = ERROR_NUMBER();"
    )
    assert select.original_sql == "SELECT ERROR_NUMBER() AS ErrorNumber;"
    assert select.attributes["columns"][0]["alias"] == "ErrorNumber"


def test_invalid_postgresql_transaction_contexts_detected():
    # 1) Function with transaction control
    fn_ir = _convert_ir_only(
        "CREATE PROCEDURE _tx_ctx_suite.fn_bad AS BEGIN BEGIN TRAN; UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; COMMIT TRAN; END;",
        procedure_type="FUNCTION",
    )
    assert any(
        w.get("reason_code") == "TRANSACTION_NOT_ALLOWED_IN_FUNCTION"
        for w in fn_ir.metadata["warnings"]
    )
    with pytest.raises(PostgreSQLGenerationError):
        PostgreSQLGenerator().generate(fn_ir)

    # 2) Explicit ROLLBACK inside TRY subtransaction body
    try_rb_ir = _convert_ir_only(
        "CREATE PROCEDURE _tx_ctx_suite.sp_try_rb AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; ROLLBACK TRANSACTION; END TRY BEGIN CATCH THROW; END CATCH; END;"
    )
    assert any(
        w.get("reason_code") == "SUBTRANSACTION_TERMINATION_UNSUPPORTED"
        for w in try_rb_ir.metadata["warnings"]
    )

    # 3) Mid-TRY COMMIT before subsequent DML
    mid_commit_ir = _convert_ir_only(
        "CREATE PROCEDURE _tx_ctx_suite.sp_mid_commit AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; COMMIT TRANSACTION; UPDATE _tx_ctx_suite.accounts SET balance = 20 WHERE accountid = 2; END TRY BEGIN CATCH THROW; END CATCH; END;"
    )
    assert any(
        w.get("reason_code") == "SUBTRANSACTION_COMMIT_UNSUPPORTED"
        for w in mid_commit_ir.metadata["warnings"]
    )

    # 4) Pre-TRY DML + non-propagating CATCH ROLLBACK (scope mismatch)
    scope_ir = _convert_ir_only(
        "CREATE PROCEDURE _tx_ctx_suite.sp_scope_mismatch AS BEGIN BEGIN TRAN; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('before_try'); BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = -1 WHERE accountid = 1; END TRY BEGIN CATCH ROLLBACK TRANSACTION; END CATCH; END;"
    )
    assert any(
        w.get("reason_code") == "SUBTRANSACTION_ROLLBACK_SCOPE_MISMATCH"
        for w in scope_ir.metadata["warnings"]
    )

    # 5) REF CURSOR opened BEFORE ROLLBACK without THROW cannot undo pre-cursor state cleanly
    cur_rb_ir = _convert_ir_only(
        "CREATE PROCEDURE _tx_ctx_suite.sp_cur_rb @Fail INT AS BEGIN SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid; UPDATE _tx_ctx_suite.accounts SET balance = 99 WHERE accountid = 1; IF @Fail = 1 BEGIN ROLLBACK TRAN; END; END;"
    )
    assert any(
        w.get("reason_code") == "ROLLBACK_WITHOUT_ERROR_PROPAGATION_IN_CURSOR_PROC"
        for w in cur_rb_ir.metadata["warnings"]
    )


def test_non_transactional_and_multi_result_inout_preserved(pg_conn):
    no_tx_ir, no_tx_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_no_tx @ID INT, @OutBal DECIMAL(12,2) OUTPUT AS
        BEGIN
            SELECT @OutBal = balance FROM _tx_ctx_suite.accounts WHERE accountid = @ID;
            SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid;
            SELECT COUNT(*) AS total_cnt FROM _tx_ctx_suite.audit_log;
        END;
        """
    )
    assert no_tx_ir.metadata["transaction_context"]["ownership"] == "none"
    assert no_tx_ir.metadata["transaction_context"]["has_result_cursors"] is True
    assert no_tx_ir.metadata["transaction_context"]["has_output_parameters"] is True
    assert "INOUT p_outbal" in no_tx_sql
    assert no_tx_sql.count("refcursor") >= 2
    assert "COMMIT;" not in no_tx_sql
    assert "ROLLBACK;" not in no_tx_sql

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        cur.execute(no_tx_sql)
        pg_conn.commit()
        cur.execute("CALL _tx_ctx_suite.sp_no_tx(1, NULL, 'c_no_tx_1', 'c_no_tx_2')")
        out_row = cur.fetchone()
        assert float(out_row[0]) == 100.00
        cur.execute(f'FETCH ALL FROM "{out_row[1]}"')
        assert [(r[0], float(r[1])) for r in cur.fetchall()] == [(1, 100.00), (2, 200.00)]
        cur.execute(f'FETCH ALL FROM "{out_row[2]}"')
        assert [r[0] for r in cur.fetchall()] == [0]
        pg_conn.commit()


def test_pg_live_refcursor_conditional_rollback_with_throw(pg_conn):
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_cursor_cond_throw @Bad BIT AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = 650.00 WHERE accountid = 1;
            IF @Bad = TRUE
            BEGIN
                ROLLBACK TRANSACTION;
                THROW 50002, 'Caller must rollback failed cursor call', 1;
            END;
            SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert ir.metadata["transaction_context"]["ownership"] == "caller_owned"
    assert "ROLLBACK;" not in pg_sql
    assert "\n    COMMIT;" not in pg_sql
    assert "RAISE EXCEPTION USING MESSAGE" in pg_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        with pytest.raises(psycopg.Error, match="Caller must rollback failed cursor call"):
            cur.execute("CALL _tx_ctx_suite.sp_cursor_cond_throw(TRUE, 'c_abort')")
        pg_conn.rollback()

        cur.execute("CALL _tx_ctx_suite.sp_cursor_cond_throw(FALSE, 'c_ok')")
        cname = cur.fetchone()[0]
        cur.execute(f'FETCH ALL FROM "{cname}"')
        assert [(r[0], float(r[1])) for r in cur.fetchall()] == [(1, 650.00), (2, 200.00)]
        pg_conn.commit()


def test_pg_live_sp_tran_002_conditional_rollback_and_return_variants(pg_conn):
    # Variant 1: sp_tran_002_conditional_rollback (UPDATE + @@ROWCOUNT THROW + IF EXISTS ROLLBACK ELSE COMMIT + final SELECT cursor)
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS _tx_ctx_suite.employees")
        cur.execute(
            """
            CREATE TABLE _tx_ctx_suite.employees (
                employeeid INT PRIMARY KEY,
                name TEXT NOT NULL,
                salary NUMERIC(12, 2) NOT NULL
            )
            """
        )
        cur.execute("INSERT INTO _tx_ctx_suite.employees VALUES (1, 'John Doe', 75000.00)")

    ir_002, sql_002 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_002_conditional_rollback
            @EmployeeID INT,
            @MinimumSalary DECIMAL(12,2)
        AS
        BEGIN
            SET NOCOUNT ON;

            BEGIN TRANSACTION;

            UPDATE _tx_ctx_suite.employees
            SET salary = salary + 5000
            WHERE employeeid = @EmployeeID;

            IF @@ROWCOUNT = 0
            BEGIN
                ROLLBACK TRANSACTION;
                THROW 50002, 'Employee not found.', 1;
            END;

            IF EXISTS
            (
                SELECT 1
                FROM _tx_ctx_suite.employees
                WHERE employeeid = @EmployeeID
                  AND salary < @MinimumSalary
            )
            BEGIN
                ROLLBACK TRANSACTION;
            END
            ELSE
            BEGIN
                COMMIT TRANSACTION;
            END;

            SELECT employeeid, name, salary
            FROM _tx_ctx_suite.employees
            WHERE employeeid = @EmployeeID;
        END;
        """
    )
    assert ir_002.metadata["transaction_context"]["ownership"] == "caller_owned"
    assert "RAISE SQLSTATE 'PTX01';" in sql_002
    assert "RAISE EXCEPTION USING MESSAGE = 'Employee not found.';" in sql_002

    # Variant 2: Conditional ROLLBACK + RETURN before SELECT cursor
    ir_ret, sql_ret = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_cur_cond_return @EmployeeID INT, @Abort INT AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.employees SET salary = salary + 5000 WHERE employeeid = @EmployeeID;
            IF @Abort = 1
            BEGIN
                ROLLBACK TRANSACTION;
                RETURN;
            END;
            COMMIT TRANSACTION;
            SELECT employeeid, salary FROM _tx_ctx_suite.employees WHERE employeeid = @EmployeeID;
        END;
        """
    )
    assert ir_ret.metadata["transaction_context"]["ownership"] == "caller_owned"
    assert "EXCEPTION WHEN SQLSTATE 'PTX01' THEN" in sql_ret

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        cur.execute(sql_002)
        cur.execute(sql_ret)
        pg_conn.commit()

        # 1a: Missing employee -> THROW 50002 propagates
        with pytest.raises(psycopg.Error, match="Employee not found."):
            cur.execute("CALL _tx_ctx_suite.sp_tran_002_conditional_rollback(999, 70000.00, 'c_missing')")
        pg_conn.rollback()

        # 1b: Updated salary 80000 < 90000 -> rolls back +5000 cleanly AND returns original 75000 in cursor!
        cur.execute("CALL _tx_ctx_suite.sp_tran_002_conditional_rollback(1, 90000.00, 'c_rb')")
        cname = cur.fetchone()[0]
        cur.execute(f'FETCH ALL FROM "{cname}"')
        assert [(r[0], r[1], float(r[2])) for r in cur.fetchall()] == [(1, "John Doe", 75000.00)]
        pg_conn.commit()

        # 1c: Updated salary 80000 >= 78000 -> keeps +5000 AND returns 80000 in cursor!
        cur.execute("CALL _tx_ctx_suite.sp_tran_002_conditional_rollback(1, 78000.00, 'c_ok')")
        cname = cur.fetchone()[0]
        cur.execute(f'FETCH ALL FROM "{cname}"')
        assert [(r[0], r[1], float(r[2])) for r in cur.fetchall()] == [(1, "John Doe", 80000.00)]
        pg_conn.commit()

        # 2: Conditional ROLLBACK + RETURN keeps original 80000
        cur.execute("CALL _tx_ctx_suite.sp_cur_cond_return(1, 1, 'c_early')")
        pg_conn.commit()
        cur.execute("SELECT salary FROM _tx_ctx_suite.employees WHERE employeeid = 1")
        assert float(cur.fetchone()[0]) == 80000.00
        pg_conn.commit()


# ---------------------------------------------------------------------------
# 2. Live PostgreSQL 18.3 Execution Tests (Transaction, Cursors, INOUT, Errors)
# ---------------------------------------------------------------------------


def test_pg_live_update_commit_and_conditional_rollback_throw(pg_conn):
    # Case A: BEGIN TRAN + UPDATE + COMMIT (no result set)
    ir_commit, pg_commit_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_upd_commit @ID INT, @NewBal DECIMAL(12,2) AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = @NewBal WHERE accountid = @ID;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert ir_commit.metadata["transaction_context"]["ownership"] == "procedure_managed"
    assert "COMMIT;" in pg_commit_sql

    # Case B: BEGIN TRAN + UPDATE + conditional ROLLBACK + THROW
    ir_cond, pg_cond_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_upd_cond @ID INT, @Delta DECIMAL(12,2), @Abort INT AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + @Delta WHERE accountid = @ID;
            IF @Abort = 1
            BEGIN
                ROLLBACK TRANSACTION;
                THROW 50001, 'Aborted by business rule', 1;
            END;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert ir_cond.metadata["transaction_context"]["ownership"] == "procedure_managed"
    assert "ROLLBACK;" in pg_cond_sql
    assert "COMMIT;" in pg_cond_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_commit_sql)
        cur.execute(pg_cond_sql)

        cur.execute("CALL _tx_ctx_suite.sp_upd_commit(1, 555.00)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 555.00

        # Conditional ROLLBACK + THROW must undo update AND raise exception
        with pytest.raises(psycopg.Error, match="Aborted by business rule"):
            cur.execute("CALL _tx_ctx_suite.sp_upd_cond(1, 999.00, 1)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 555.00

        # Conditional False commits update
        cur.execute("CALL _tx_ctx_suite.sp_upd_cond(1, 45.00, 0)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 600.00


def test_pg_live_try_catch_rollback_and_xact_state_guard(pg_conn):
    # Pure CATCH XACT_STATE() = -1 guard + TRY/CATCH CHECK violation rollback
    ir_tc, pg_tc_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_try_xact @FailAmt DECIMAL(12,2) AS
        BEGIN
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.accounts SET balance = 777.00 WHERE accountid = 2;
                UPDATE _tx_ctx_suite.accounts SET balance = @FailAmt WHERE accountid = 1;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                IF XACT_STATE() = -1
                    ROLLBACK TRANSACTION;
                THROW;
            END CATCH;
        END;
        """
    )
    assert ir_tc.metadata["transaction_context"]["ownership"] == "procedure_managed"
    assert "ROLLBACK;" not in pg_tc_sql  # Never emit ROLLBACK inside EXCEPTION
    assert "EXCEPTION WHEN OTHERS THEN" in pg_tc_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_tc_sql)
        # Passing -50 violates CHECK (balance >= 0), triggering subtx rollback of accountid=2 + re-raise
        with pytest.raises(psycopg.Error):
            cur.execute("CALL _tx_ctx_suite.sp_try_xact(-50.00)")
        cur.execute("SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid")
        rows = [(r[0], float(r[1])) for r in cur.fetchall()]
        assert rows == [(1, 100.00), (2, 200.00)]


def test_pg_live_transaction_with_inout_no_cursor(pg_conn):
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tx_inout @ID INT, @NewBal DECIMAL(12,2), @UpdatedBal DECIMAL(12,2) OUTPUT AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = @NewBal WHERE accountid = @ID;
            SELECT @UpdatedBal = balance FROM _tx_ctx_suite.accounts WHERE accountid = @ID;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert ir.metadata["transaction_context"]["ownership"] == "procedure_managed"
    assert ir.metadata["transaction_context"]["has_output_parameters"] is True
    assert "COMMIT;" in pg_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)
        cur.execute("CALL _tx_ctx_suite.sp_tx_inout(1, 333.50, NULL)")
        out_val = cur.fetchone()[0]
        assert float(out_val) == 333.50
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 333.50


def test_pg_live_transaction_with_refcursor_multi_cursor_and_inout(pg_conn):
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tx_multi_cursor @ID INT, @NewBal DECIMAL(12,2), @AppliedBal DECIMAL(12,2) OUTPUT AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = @NewBal WHERE accountid = @ID;
            INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('updated');
            SET @AppliedBal = @NewBal;
            COMMIT TRANSACTION;
            SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid;
            SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id;
        END;
        """
    )
    tx_ctx = ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "caller_owned"
    assert tx_ctx["has_result_cursors"] is True
    assert tx_ctx["result_cursor_count"] == 2
    assert tx_ctx["has_output_parameters"] is True
    # No internal COMMIT emitted inside cursor-returning procedure
    assert "\n    COMMIT;" not in pg_sql

    # Caller owns transaction: BEGIN -> CALL -> FETCH BOTH CURSORS -> COMMIT
    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)
        pg_conn.commit()

        cur.execute("CALL _tx_ctx_suite.sp_tx_multi_cursor(1, 888.00, NULL, 'c_acc', 'c_log')")
        out_row = cur.fetchone()
        assert float(out_row[0]) == 888.00
        c1, c2 = out_row[1], out_row[2]
        cur.execute(f'FETCH ALL FROM "{c1}"')
        acc_rows = [(r[0], float(r[1])) for r in cur.fetchall()]
        cur.execute(f'FETCH ALL FROM "{c2}"')
        log_rows = [r[0] for r in cur.fetchall()]
        assert acc_rows == [(1, 888.00), (2, 200.00)]
        assert log_rows == ["updated"]
        pg_conn.commit()

    # Verify committed by caller
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 888.00


def test_pg_live_refcursor_with_catch_rollback_propagates_to_caller(pg_conn):
    # CATCH contains ROLLBACK without THROW inside REF CURSOR proc:
    # converter injects RAISE; so caller's transaction rolls back instead of committing partial error!
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_cursor_catch_prop @BadAmt DECIMAL(12,2) AS
        BEGIN
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.accounts SET balance = 444.00 WHERE accountid = 2;
                UPDATE _tx_ctx_suite.accounts SET balance = @BadAmt WHERE accountid = 1;
                COMMIT TRANSACTION;
                SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid;
            END TRY
            BEGIN CATCH
                IF @@TRANCOUNT > 0
                    ROLLBACK TRANSACTION;
            END CATCH;
        END;
        """
    )
    assert ir.metadata["transaction_context"]["ownership"] == "caller_owned"
    assert "RAISE;" in pg_sql
    assert "ROLLBACK;" not in pg_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        with pytest.raises(psycopg.Error):
            cur.execute("CALL _tx_ctx_suite.sp_cursor_catch_prop(-1.00, 'c_err')")
        pg_conn.rollback()

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid")
        rows = [(r[0], float(r[1])) for r in cur.fetchall()]
        assert rows == [(1, 100.00), (2, 200.00)]


def test_pg_live_sp_tran_004_nested_rollback_and_trancount(pg_conn):
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_004_nested_rollback
            @AccountID INT
        AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts
            SET balance = balance + 10000
            WHERE accountid = @AccountID;
            SELECT @@TRANCOUNT AS OuterTransactionCount;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts
            SET balance = balance + 5000
            WHERE accountid = @AccountID;
            SELECT @@TRANCOUNT AS InnerTransactionCount;
            ROLLBACK TRANSACTION;
            SELECT @@TRANCOUNT AS TransactionCountAfterRollback;
            SELECT
                accountid,
                balance
            FROM _tx_ctx_suite.accounts
            WHERE accountid = @AccountID;
        END;
        """
    )
    assert any(
        w.get("code") == "TRANCOUNT_SEMANTIC_DIFFERENCE"
        for w in ir.metadata.get("warnings", [])
    )
    assert "p__trancount" not in pg_sql
    tx_ctx = ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "caller_owned"
    assert tx_ctx["has_nested_transactions"] is True
    assert tx_ctx["max_transaction_depth"] == 2
    assert tx_ctx["result_cursor_count"] == 1

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)

    pg_conn.autocommit = False
    try:
        with pg_conn.cursor() as cur:
            cur.execute(
                "CALL _tx_ctx_suite.sp_tran_004_nested_rollback(1, 'c_nested_rb', NULL, NULL, NULL)"
            )
            out_row = cur.fetchone()
            cur_name, outer_tc, inner_tc, after_tc = out_row
            assert all(
                isinstance(val, str) and "UNSUPPORTED_IN_POSTGRESQL" in val
                for val in (outer_tc, inner_tc, after_tc)
            )
            cur.execute(f'FETCH ALL FROM "{cur_name}"')
            fetched = [(r[0], float(r[1])) for r in cur.fetchall()]
            assert fetched == [(1, 100.00)]
            pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        raise


def test_pg_live_trancount_all_scenarios(pg_conn):
    # 1) Control-flow / arithmetic @@TRANCOUNT outside CATCH guards cannot safely simulate depth
    for sql in (
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tc_guards @AccountID INT, @FinalTC INT OUTPUT AS
        BEGIN
            DECLARE @EntryTC INT = @@TRANCOUNT;
            IF @@TRANCOUNT = 0
                BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 25 WHERE accountid = @AccountID;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 5 WHERE accountid = @AccountID;
            WHILE @@TRANCOUNT > 0
                COMMIT TRANSACTION;
            SET @FinalTC = @@TRANCOUNT + @EntryTC;
        END;
        """,
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tc_arith @BadAmt DECIMAL(12,2), @AfterTC INT OUTPUT AS
        BEGIN
            DECLARE @MidTC INT;
            BEGIN TRY
                BEGIN TRANSACTION;
                SET @MidTC = @@TRANCOUNT;
                UPDATE _tx_ctx_suite.accounts SET balance = @BadAmt WHERE accountid = 1;
                IF @@TRANCOUNT > 0
                    COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                IF @@TRANCOUNT > 0
                    ROLLBACK TRANSACTION;
            END CATCH;
            SET @AfterTC = @@TRANCOUNT + (@MidTC - 1);
        END;
        """,
    ):
        ir_bad = _convert_ir_only(sql)
        assert ir_bad.metadata["transaction_context"]["ownership"] == "incompatible"
        assert any(
            w.get("reason_code") == "TRANCOUNT_CONTROL_FLOW_UNSUPPORTED"
            for w in ir_bad.metadata.get("warnings", [])
        )
        with pytest.raises(PostgreSQLGenerationError):
            PostgreSQLGenerator().generate(ir_bad)

    # 2) Pure TRY/CATCH @@TRANCOUNT rollback guard is structurally handled and live-executes cleanly
    ir2, sql2 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tc_try_catch @BadAmt DECIMAL(12,2) AS
        BEGIN
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.accounts SET balance = @BadAmt WHERE accountid = 1;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                IF @@TRANCOUNT > 0
                    ROLLBACK TRANSACTION;
            END CATCH;
        END;
        """
    )
    assert not ir2.metadata.get("warnings")
    assert "p__trancount" not in sql2

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(sql2)
        cur.execute("CALL _tx_ctx_suite.sp_tc_try_catch(-10.00)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 100.00


def test_pg_live_sp_tran_005_savepoint_rollback_refcursor(pg_conn):
    ir, pg_sql = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_005_savepoint_rollback
            @AccountID INT
        AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts
            SET balance = balance + 5000
            WHERE accountid = @AccountID;
            SAVE TRANSACTION SalaryUpdated;
            UPDATE _tx_ctx_suite.accounts
            SET balance = 0
            WHERE accountid = @AccountID;
            ROLLBACK TRANSACTION SalaryUpdated;
            COMMIT TRANSACTION;
            SELECT accountid, balance
            FROM _tx_ctx_suite.accounts
            WHERE accountid = @AccountID;
        END;
        """
    )
    assert not ir.metadata.get("warnings")
    tx_ctx = ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "caller_owned"
    assert tx_ctx["has_savepoints"] is True
    assert "EXCEPTION WHEN SQLSTATE 'PS001'" in pg_sql
    assert "SAVEPOINT " not in pg_sql

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        cur.execute("CALL _tx_ctx_suite.sp_tran_005_savepoint_rollback(1, 'c_sp5')")
        cursor_name = cur.fetchone()[0]
        cur.execute(f'FETCH ALL FROM "{cursor_name}"')
        rows = [(r[0], float(r[1])) for r in cur.fetchall()]
        assert rows == [(1, 5100.00)]
        pg_conn.commit()


def test_pg_live_savepoint_multiple_repeated_earlier_and_full_rollback(pg_conn):
    # 1) Sibling multiple savepoints + repeated rollback to same savepoint
    _, sql_multi = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_multi_repeat AS
        BEGIN
            BEGIN TRANSACTION;
                INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('before_all');
                SAVE TRANSACTION sp1;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('sp1_attempt_1');
                    ROLLBACK TRANSACTION sp1;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('sp1_attempt_2');
                    ROLLBACK TRANSACTION sp1;
                SAVE TRANSACTION sp2;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('sp2_kept');
                COMMIT TRANSACTION;
        END;
        """
    )

    # 2) Nested savepoints with conditional rollback to inner OR earlier outer savepoint
    _, sql_earlier = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_earlier @Mode INT AS
        BEGIN
            BEGIN TRANSACTION;
                INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('base');
                SAVE TRANSACTION sp1;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('step1');
                    SAVE TRANSACTION sp2;
                        INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('step2');
                        IF @Mode = 2
                            ROLLBACK TRANSACTION sp2;
                        IF @Mode = 1
                            ROLLBACK TRANSACTION sp1;
                INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('after');
            COMMIT TRANSACTION;
        END;
        """
    )

    # 3) Partial savepoint rollback followed by full ROLLBACK TRANSACTION
    _, sql_full = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_full_rollback @AbortAll INT AS
        BEGIN
            BEGIN TRANSACTION;
                INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('keep_or_abort');
                SAVE TRANSACTION sp1;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('discarded_step');
                ROLLBACK TRANSACTION sp1;
                INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('post_sp1');
                IF @AbortAll = 1
                    ROLLBACK TRANSACTION;
                ELSE
                    COMMIT TRANSACTION;
        END;
        """
    )

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(sql_multi)
        cur.execute(sql_earlier)
        cur.execute(sql_full)

        cur.execute("CALL _tx_ctx_suite.sp_sp_multi_repeat()")
        cur.execute("SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == ["before_all", "sp2_kept"]

        cur.execute("TRUNCATE _tx_ctx_suite.audit_log RESTART IDENTITY")
        cur.execute("CALL _tx_ctx_suite.sp_sp_earlier(2)")
        cur.execute("SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == ["base", "step1", "after"]

        cur.execute("TRUNCATE _tx_ctx_suite.audit_log RESTART IDENTITY")
        cur.execute("CALL _tx_ctx_suite.sp_sp_earlier(1)")
        cur.execute("SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == ["base", "after"]

        cur.execute("TRUNCATE _tx_ctx_suite.audit_log RESTART IDENTITY")
        cur.execute("CALL _tx_ctx_suite.sp_sp_full_rollback(1)")
        cur.execute("SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == []


def test_pg_live_savepoint_loop_conditional_and_exception_propagation(pg_conn):
    # 1) Savepoint inside WHILE loop + conditional IF/ELSE
    _, sql_loop = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_loop AS
        BEGIN
            DECLARE @i INT = 1;
            BEGIN TRANSACTION;
                WHILE @i <= 3
                BEGIN
                    SAVE TRANSACTION sp_iter;
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('iter');
                    IF @i = 2
                        ROLLBACK TRANSACTION sp_iter;
                    ELSE
                        UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
                    SET @i = @i + 1;
                END;
            COMMIT TRANSACTION;
        END;
        """
    )

    # 2) Unhandled CHECK violation inside savepoint must NOT be swallowed by savepoint handler
    _, sql_err_prop = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_err_prop AS
        BEGIN
            BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.accounts SET balance = balance + 50 WHERE accountid = 1;
                SAVE TRANSACTION sp1;
                    UPDATE _tx_ctx_suite.accounts SET balance = -1 WHERE accountid = 1;
                    ROLLBACK TRANSACTION sp1;
            COMMIT TRANSACTION;
        END;
        """
    )

    # 3) Savepoint inside BEGIN TRY isolates inner rollback while TRY catches real errors
    _, sql_try = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_sp_inside_try @FailOuter INT AS
        BEGIN
            BEGIN TRANSACTION;
                BEGIN TRY
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('in_try_keep');
                    SAVE TRANSACTION sp_try;
                        INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('in_try_rb');
                        ROLLBACK TRANSACTION sp_try;
                    IF @FailOuter = 1
                        UPDATE _tx_ctx_suite.accounts SET balance = -5 WHERE accountid = 2;
                END TRY
                BEGIN CATCH
                    INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('caught_try');
                END CATCH;
            COMMIT TRANSACTION;
        END;
        """
    )

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(sql_loop)
        cur.execute(sql_err_prop)
        cur.execute(sql_try)

        cur.execute("CALL _tx_ctx_suite.sp_sp_loop()")
        cur.execute("SELECT COUNT(*) FROM _tx_ctx_suite.audit_log")
        assert cur.fetchone()[0] == 2
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 102.00

        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute("CALL _tx_ctx_suite.sp_sp_err_prop()")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 102.00

        cur.execute("TRUNCATE _tx_ctx_suite.audit_log RESTART IDENTITY")
        cur.execute("CALL _tx_ctx_suite.sp_sp_inside_try(1)")
        cur.execute("SELECT note FROM _tx_ctx_suite.audit_log ORDER BY id")
        assert [r[0] for r in cur.fetchall()] == ["caught_try"]


def test_unsupported_savepoint_patterns_rejected_with_specific_warning():
    unsupported_cases = [
        (
            "orphan_rollback_sp",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp1 AS BEGIN BEGIN TRAN; ROLLBACK TRAN no_such_sp; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "cross_loop_savepoint",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp2 AS BEGIN DECLARE @i INT = 0; BEGIN TRAN; SAVE TRAN sp1; WHILE @i < 1 BEGIN INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); ROLLBACK TRAN sp1; SET @i = 1; END; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "cross_try_savepoint",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp3 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; BEGIN TRY INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); ROLLBACK TRAN sp1; END TRY BEGIN CATCH PRINT 'err'; END CATCH; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "conditional_repeated_rollback",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp4 @A INT, @B INT AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); IF @A = 1 ROLLBACK TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('y'); IF @B = 1 ROLLBACK TRAN sp1; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "trailing_work_in_conditional_branch",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp5 @A INT AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); IF @A = 1 BEGIN ROLLBACK TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('after'); END; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "non_lifo_invalidated_inner_savepoint",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp6 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('1'); SAVE TRAN sp2; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('2'); ROLLBACK TRAN sp1; ROLLBACK TRAN sp2; COMMIT; END;",
            "SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL",
        ),
        (
            "commit_inside_savepoint_span",
            "CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp7 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('1'); COMMIT TRAN; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('2'); ROLLBACK TRAN sp1; END;",
            "SUBTRANSACTION_COMMIT_UNSUPPORTED",
        ),
    ]
    for label, sql, expected_reason in unsupported_cases:
        ir = _convert_ir_only(sql)
        assert ir.metadata["transaction_context"]["ownership"] == "incompatible", label
        assert any(
            w.get("reason_code") == expected_reason
            for w in ir.metadata.get("warnings", [])
        ), (label, ir.metadata.get("warnings"))
        with pytest.raises(PostgreSQLGenerationError, match="TRANSACTION_CONTEXT_INCOMPATIBLE"):
            PostgreSQLGenerator().generate(ir)


def test_pg_live_mandatory_tran_001_003_007_008_009_010_and_nested_catch(pg_conn):
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            DROP TABLE IF EXISTS _tx_ctx_suite.employees, _tx_ctx_suite.employeeaudit, _tx_ctx_suite.employeedepartmentarchive CASCADE;
            CREATE TABLE _tx_ctx_suite.employees (
                employeeid INT PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                departmentid INT NOT NULL,
                salary NUMERIC(12, 2) NOT NULL,
                isactive BOOLEAN NOT NULL DEFAULT TRUE,
                email VARCHAR(200)
            );
            CREATE TABLE _tx_ctx_suite.employeeaudit (
                auditid SERIAL PRIMARY KEY,
                actionname VARCHAR(100) NOT NULL,
                createdat TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                isprocessed BOOLEAN NOT NULL DEFAULT FALSE
            );
            CREATE TABLE _tx_ctx_suite.employeedepartmentarchive (
                employeeid INT PRIMARY KEY,
                archivedat TIMESTAMP
            );
            INSERT INTO _tx_ctx_suite.employees (employeeid, name, departmentid, salary, isactive, email)
            VALUES (1, 'Alice', 10, 50000.00, TRUE, 'a@ex.com'), (2, 'Bob', 10, 80000.00, TRUE, 'b@ex.com');
            INSERT INTO _tx_ctx_suite.employeedepartmentarchive (employeeid, archivedat) VALUES (1, NULL), (2, NULL);
            """
        )

    # TRAN-001: Basic commit + @@ROWCOUNT + THROW
    _, sql_001 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_001 @EmployeeID INT, @NewSalary DECIMAL(12, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.employees SET salary = @NewSalary WHERE employeeid = @EmployeeID;
            IF @@ROWCOUNT = 0
            BEGIN
                ROLLBACK TRANSACTION;
                THROW 50001, 'Employee not found.', 1;
            END;
            COMMIT TRANSACTION;
            SELECT employeeid, name, salary FROM _tx_ctx_suite.employees WHERE employeeid = @EmployeeID;
        END;
        """
    )

    # TRAN-003: Nested commit + @@TRANCOUNT projections
    _, sql_003 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_003 @EmployeeID INT, @NewSalary DECIMAL(12, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.employees SET salary = @NewSalary WHERE employeeid = @EmployeeID;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.employees SET IsActive = 1 WHERE employeeid = @EmployeeID;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.employees SET email = CONCAT('updated_', employeeid, '@example.com') WHERE employeeid = @EmployeeID;
            SELECT @@TRANCOUNT AS TransactionCountBeforeCommit;
            COMMIT TRANSACTION;
            SELECT @@TRANCOUNT AS TransactionCountAfterFirstCommit;
            COMMIT TRANSACTION;
            SELECT @@TRANCOUNT AS TransactionCountAfterSecondCommit;
            COMMIT TRANSACTION;
            SELECT employeeid, name, salary, IsActive, email FROM _tx_ctx_suite.employees WHERE employeeid = @EmployeeID;
        END;
        """
    )

    # TRAN-007: Conditional transaction with nested IF/ELSE
    _, sql_007 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_007 @DepartmentID INT, @MinimumSalary DECIMAL(12, 2), @Increment DECIMAL(12, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRANSACTION;
            IF EXISTS (SELECT 1 FROM _tx_ctx_suite.employees WHERE departmentid = @DepartmentID AND IsActive = 1)
            BEGIN
                UPDATE _tx_ctx_suite.employees SET salary = salary + @Increment WHERE departmentid = @DepartmentID AND IsActive = 1;
                IF EXISTS (SELECT 1 FROM _tx_ctx_suite.employees WHERE departmentid = @DepartmentID AND IsActive = 1 AND salary > @MinimumSalary)
                BEGIN
                    UPDATE _tx_ctx_suite.employees SET IsActive = 0 WHERE departmentid = @DepartmentID AND IsActive = 1 AND salary > @MinimumSalary;
                    COMMIT TRANSACTION;
                END
                ELSE
                BEGIN
                    ROLLBACK TRANSACTION;
                END;
            END
            ELSE
            BEGIN
                ROLLBACK TRANSACTION;
                THROW 50008, 'No active employees found.', 1;
            END;
            SELECT employeeid, name, departmentid, salary, IsActive FROM _tx_ctx_suite.employees WHERE departmentid = @DepartmentID ORDER BY employeeid;
        END;
        """
    )

    # TRAN-008: Multiple DML within TRY/CATCH + XACT_STATE guard
    _, sql_008 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_008 @EmployeeID INT, @NewSalary DECIMAL(12, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('SALARY_UPDATE_STARTED', 0);
                UPDATE _tx_ctx_suite.employees SET salary = @NewSalary WHERE employeeid = @EmployeeID;
                IF @@ROWCOUNT = 0
                BEGIN
                    THROW 50009, 'Employee not found.', 1;
                END;
                DELETE FROM _tx_ctx_suite.employeeaudit WHERE actionname = 'SALARY_UPDATE_STARTED' AND IsProcessed = 0;
                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('SALARY_UPDATE_COMPLETED', 1);
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                IF XACT_STATE() <> 0
                BEGIN
                    ROLLBACK TRANSACTION;
                END;
                THROW;
            END CATCH;
            SELECT auditid, actionname, isprocessed FROM _tx_ctx_suite.employeeaudit ORDER BY auditid DESC;
        END;
        """
    )

    # TRAN-009: Nested transaction + SAVE TRANSACTION + conditional rollback
    _, sql_009 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_009 @EmployeeID INT, @SalaryIncrement DECIMAL(12, 2), @MinimumSalary DECIMAL(12, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.employees SET salary = salary + @SalaryIncrement WHERE employeeid = @EmployeeID;
                IF @@ROWCOUNT = 0
                    THROW 50010, 'Employee not found.', 1;
                BEGIN TRANSACTION;
                SAVE TRANSACTION BeforeStatusUpdate;
                UPDATE _tx_ctx_suite.employees SET IsActive = 0 WHERE employeeid = @EmployeeID AND salary < @MinimumSalary;
                IF @@ROWCOUNT > 0
                BEGIN
                    ROLLBACK TRANSACTION BeforeStatusUpdate;
                END;
                COMMIT TRANSACTION;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                IF XACT_STATE() <> 0
                    ROLLBACK TRANSACTION;
                THROW;
            END CATCH;
            SELECT employeeid, name, salary, IsActive FROM _tx_ctx_suite.employees WHERE employeeid = @EmployeeID;
        END;
        """
    )

    # TRAN-010: Transaction with OUTPUT INSERTED/DELETED into table variable
    _, sql_010 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_010 @DepartmentID INT, @IncrementPercentage DECIMAL(5, 2) AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                DECLARE @SalaryChanges TABLE (employeeid INT, employeename VARCHAR(100), oldsalary DECIMAL(12, 2), newsalary DECIMAL(12, 2), salarydifference DECIMAL(12, 2));
                UPDATE _tx_ctx_suite.employees
                SET salary = salary + (salary * @IncrementPercentage / 100.0)
                OUTPUT INSERTED.employeeid, INSERTED.name, DELETED.salary, INSERTED.salary, INSERTED.salary - DELETED.salary
                INTO @SalaryChanges
                WHERE departmentid = @DepartmentID AND IsActive = 1;
                IF NOT EXISTS (SELECT 1 FROM @SalaryChanges)
                BEGIN
                    THROW 50011, 'No employees found for this department.', 1;
                END;
                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('DEPARTMENT_SALARY_REVISION', 1);
                IF EXISTS (SELECT 1 FROM @SalaryChanges WHERE newsalary <= oldsalary)
                BEGIN
                    THROW 50012, 'Salary revision validation failed.', 1;
                END;
                COMMIT TRANSACTION;
                SELECT employeeid, employeename, oldsalary, newsalary, salarydifference FROM @SalaryChanges ORDER BY employeeid;
            END TRY
            BEGIN CATCH
                IF XACT_STATE() <> 0
                    ROLLBACK TRANSACTION;
                THROW;
            END CATCH;
        END;
        """
    )
    assert "old_values.salary AS oldsalary" in sql_010
    assert "new_values.salary - old_values.salary AS salarydifference" in sql_010

    # 5-level nested TRY/CATCH + CATCH diagnostic capture (ERROR_NUMBER/MESSAGE/LINE/@@TRANCOUNT)
    _, sql_5lvl = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_012_live
            @EmployeeID INT,
            @SalaryIncrement DECIMAL(12, 2),
            @ForceErrorLevel INT,
            @CapturedMsg NVARCHAR(4000) OUTPUT,
            @CapturedLine INT OUTPUT,
            @CapturedTC INT OUTPUT
        AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.employees SET salary = salary + @SalaryIncrement WHERE employeeid = @EmployeeID;
                BEGIN TRY
                    BEGIN TRANSACTION;
                    BEGIN TRY
                        BEGIN TRANSACTION;
                        SAVE TRANSACTION L3Save;
                        UPDATE _tx_ctx_suite.employees SET IsActive = 0 WHERE employeeid = @EmployeeID;
                        IF @ForceErrorLevel = 3
                            THROW 50023, 'Level 3: Forced error.', 1;
                        BEGIN TRY
                            BEGIN TRANSACTION;
                            BEGIN TRY
                                BEGIN TRANSACTION;
                                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('L5', 1);
                                IF @ForceErrorLevel = 5
                                    THROW 50025, 'Level 5: Forced error.', 1;
                                COMMIT TRANSACTION;
                            END TRY
                            BEGIN CATCH
                                IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                                THROW;
                            END CATCH;
                            COMMIT TRANSACTION;
                        END TRY
                        BEGIN CATCH
                            IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                            THROW;
                        END CATCH;
                        COMMIT TRANSACTION;
                    END TRY
                    BEGIN CATCH
                        IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                        THROW;
                    END CATCH;
                    COMMIT TRANSACTION;
                END TRY
                BEGIN CATCH
                    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                    THROW;
                END CATCH;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                DECLARE @ErrNum INT = ERROR_NUMBER();
                DECLARE @ErrMsg NVARCHAR(4000) = ERROR_MESSAGE();
                DECLARE @ErrLine INT = ERROR_LINE();
                DECLARE @ErrTC INT = @@TRANCOUNT;
                IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                SET @CapturedMsg = @ErrMsg;
                SET @CapturedLine = @ErrLine;
                SET @CapturedTC = @ErrTC;
            END CATCH;
        END;
        """
    )

    with pg_conn.cursor() as cur:
        for ddl in (sql_001, sql_003, sql_007, sql_008, sql_009, sql_010, sql_5lvl):
            cur.execute(ddl)

    # Execute TRAN-001 (error path & commit path)
    pg_conn.autocommit = False
    try:
        with pg_conn.cursor() as cur:
            with pytest.raises(psycopg.Error, match="Employee not found"):
                cur.execute("CALL _tx_ctx_suite.sp_tran_001(999, 60000.00, 'c1')")
            pg_conn.rollback()

            cur.execute("CALL _tx_ctx_suite.sp_tran_001(1, 55000.00, 'c1')")
            cname = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{cname}"')
            r = cur.fetchone()
            assert (r[0], float(r[2])) == (1, 55000.00)
            pg_conn.commit()

            # Execute TRAN-003 (explicit unsupported text instead of NULL or fake p__trancount)
            cur.execute("CALL _tx_ctx_suite.sp_tran_003(1, 60000.00, 'c3', NULL, NULL, NULL)")
            c3, b_tc, f_tc, s_tc = cur.fetchone()
            assert all(
                isinstance(val, str) and "UNSUPPORTED_IN_POSTGRESQL" in val
                for val in (b_tc, f_tc, s_tc)
            )
            cur.execute(f'FETCH ALL FROM "{c3}"')
            row3 = cur.fetchone()
            assert (float(row3[2]), row3[4]) == (60000.00, "updated_1@example.com")
            pg_conn.commit()

            # Execute TRAN-007 (conditional rollback when threshold too high vs commit)
            cur.execute("CALL _tx_ctx_suite.sp_tran_007(10, 999999.00, 1000.00, 'c7a')")
            c7a = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c7a}"')
            assert [(r[0], float(r[3])) for r in cur.fetchall()] == [(1, 60000.00), (2, 80000.00)]
            pg_conn.commit()

            # Execute TRAN-008 (rollback when missing vs commit)
            with pytest.raises(psycopg.Error, match="Employee not found"):
                cur.execute("CALL _tx_ctx_suite.sp_tran_008(999, 70000.00, 'c8a')")
            pg_conn.rollback()

            cur.execute("CALL _tx_ctx_suite.sp_tran_008(1, 65000.00, 'c8b')")
            c8b = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c8b}"')
            assert cur.fetchall()[0][1] == "SALARY_UPDATE_COMPLETED"
            pg_conn.commit()

            # Execute TRAN-009 (salary below min -> savepoint rolls back IsActive=0 while salary kept!)
            cur.execute("CALL _tx_ctx_suite.sp_tran_009(1, 5000.00, 100000.00, 'c9')")
            c9 = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c9}"')
            r9 = cur.fetchone()
            assert (float(r9[2]), r9[3]) == (70000.00, True)
            pg_conn.commit()

            # Execute TRAN-010 (verify OLD vs NEW, SalaryDifference, and repeated CALL in same transaction!)
            cur.execute("CALL _tx_ctx_suite.sp_tran_010(10, 10.00, 'c10')")
            c10 = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c10}"')
            rows10 = [(r[0], float(r[2]), float(r[3]), float(r[4])) for r in cur.fetchall()]
            assert rows10 == [(1, 70000.00, 77000.00, 7000.00), (2, 80000.00, 88000.00, 8000.00)]
            cur.execute(f'CLOSE "{c10}"')
            # Second call within same uncommitted transaction must succeed via DROP TABLE IF EXISTS pg_temp.salarychanges
            cur.execute("CALL _tx_ctx_suite.sp_tran_010(10, 5.00, 'c10_repeat')")
            c10_rep = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c10_rep}"')
            rows10_rep = [(r[0], float(r[2]), float(r[3]), float(r[4])) for r in cur.fetchall()]
            assert len(rows10_rep) == 2 and all(r[2] > r[1] for r in rows10_rep)
            pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        raise

    # Execute 5-level nested TRY/CATCH diagnostic capture
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("CALL _tx_ctx_suite.sp_tran_012_live(1, 1000.00, 5, NULL, NULL, NULL)")
        msg, line, tc = cur.fetchone()
        assert msg == "Level 5: Forced error."
        assert isinstance(line, int) and line > 0
        assert tc == "UNSUPPORTED_IN_POSTGRESQL" or tc is None or isinstance(tc, str)
        cur.execute("SELECT salary FROM _tx_ctx_suite.employees WHERE employeeid = 1")
        assert float(cur.fetchone()[0]) == 80850.00


def test_pg_live_sp_tran_006_011_and_012_exact_procedures(pg_conn):
    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            DROP TABLE IF EXISTS _tx_ctx_suite.employees, _tx_ctx_suite.employeeaudit, _tx_ctx_suite.employeedepartmentarchive CASCADE;
            CREATE TABLE _tx_ctx_suite.employees (
                employeeid INT PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                departmentid INT NOT NULL,
                salary NUMERIC(12, 2) NOT NULL,
                isactive BOOLEAN NOT NULL DEFAULT TRUE,
                email VARCHAR(200)
            );
            CREATE TABLE _tx_ctx_suite.employeeaudit (
                auditid SERIAL PRIMARY KEY,
                actionname VARCHAR(100) NOT NULL,
                createdat TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                isprocessed BOOLEAN NOT NULL DEFAULT FALSE
            );
            CREATE TABLE _tx_ctx_suite.employeedepartmentarchive (
                employeeid INT PRIMARY KEY,
                archivedat TIMESTAMP
            );
            INSERT INTO _tx_ctx_suite.employees (employeeid, name, departmentid, salary, isactive, email)
            VALUES (1, 'Alice', 10, 50000.00, TRUE, 'a@ex.com'), (2, 'Bob', 10, 80000.00, TRUE, 'b@ex.com');
            INSERT INTO _tx_ctx_suite.employeedepartmentarchive (employeeid, archivedat) VALUES (1, NULL), (2, NULL);
            """
        )

    ir_006, sql_006 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_006_exact
            @EmployeeID INT,
            @NewSalary DECIMAL(12, 2)
        AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.employees
                SET salary = @NewSalary
                WHERE employeeid = @EmployeeID;
                IF @@ROWCOUNT = 0
                BEGIN
                    THROW 50006, 'Employee not found.', 1;
                END;
                IF @NewSalary <= 0
                BEGIN
                    THROW 50007, 'Salary must be greater than zero.', 1;
                END;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                SELECT
                    ERROR_NUMBER() AS ErrorNumber,
                    ERROR_MESSAGE() AS ErrorMessage,
                    ERROR_LINE() AS ErrorLine,
                    XACT_STATE() AS TransactionState,
                    @@TRANCOUNT AS TransactionCount;
                IF XACT_STATE() <> 0
                BEGIN
                    ROLLBACK TRANSACTION;
                END;
                THROW;
            END CATCH;
        END;
        """
    )
    assert "refcursor" not in sql_006
    assert "PERFORM " not in sql_006
    assert "DETAIL = " in sql_006
    assert "CASE SQLSTATE" not in sql_006
    assert "CAST(NULL AS INT)" not in sql_006
    assert "p__trancount" not in sql_006

    ir_011, sql_011 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_011_exact
            @DepartmentID INT,
            @IncrementPercentage DECIMAL(5,2),
            @MinimumSalary DECIMAL(12,2),
            @RollbackStatusChanges BIT,
            @ForceError BIT
        AS
        BEGIN
            SET NOCOUNT ON;
            DECLARE @SalaryChanges TABLE (
                employeeid INT,
                employeename VARCHAR(100),
                oldsalary DECIMAL(12,2),
                newsalary DECIMAL(12,2),
                salarydifference DECIMAL(12,2)
            );
            DECLARE @AffectedRows INT;
            DECLARE @InitialTransactionCount INT;
            SET @InitialTransactionCount = @@TRANCOUNT;
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.employees
                SET salary = salary + (salary * @IncrementPercentage / 100.0)
                OUTPUT INSERTED.employeeid, INSERTED.name, DELETED.salary, INSERTED.salary, INSERTED.salary - DELETED.salary
                INTO @SalaryChanges
                WHERE departmentid = @DepartmentID AND IsActive = 1;
                SET @AffectedRows = @@ROWCOUNT;
                IF @AffectedRows = 0
                BEGIN
                    THROW 50013, 'No active employees found for this department.', 1;
                END;
                SAVE TRANSACTION SalaryUpdateCompleted;
                UPDATE _tx_ctx_suite.employees
                SET IsActive = 0
                WHERE departmentid = @DepartmentID AND IsActive = 1 AND salary >= @MinimumSalary;
                SET @AffectedRows = @@ROWCOUNT;
                IF @RollbackStatusChanges = 1
                BEGIN
                    ROLLBACK TRANSACTION SalaryUpdateCompleted;
                END;
                BEGIN TRANSACTION;
                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed)
                VALUES ('COMPREHENSIVE_SALARY_REVISION', 1);
                UPDATE _tx_ctx_suite.employeedepartmentarchive
                SET archivedat = GETDATE()
                WHERE employeeid IN (SELECT employeeid FROM @SalaryChanges);
                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed)
                VALUES ('COMPREHENSIVE_TRANSACTION_COMPLETED', 1);
                COMMIT TRANSACTION;
                IF @ForceError = 1
                BEGIN
                    THROW 50014, 'Forced error for transaction rollback testing.', 1;
                END;
                IF EXISTS (SELECT 1 FROM @SalaryChanges WHERE newsalary <= oldsalary)
                BEGIN
                    THROW 50015, 'Salary validation failed.', 1;
                END;
                COMMIT TRANSACTION;
                SELECT employeeid, employeename, oldsalary, newsalary, salarydifference
                FROM @SalaryChanges
                ORDER BY employeeid;
                SELECT @@TRANCOUNT AS FinalTransactionCount, @InitialTransactionCount AS InitialTransactionCount, @AffectedRows AS LastAffectedRows;
            END TRY
            BEGIN CATCH
                DECLARE @ErrorNumber INT = ERROR_NUMBER();
                DECLARE @ErrorMessage NVARCHAR(4000) = ERROR_MESSAGE();
                DECLARE @ErrorLine INT = ERROR_LINE();
                DECLARE @TransactionState INT = XACT_STATE();
                DECLARE @TransactionCount INT = @@TRANCOUNT;
                IF XACT_STATE() <> 0
                BEGIN
                    ROLLBACK TRANSACTION;
                END;
                SELECT @ErrorNumber AS ErrorNumber, @ErrorMessage AS ErrorMessage, @ErrorLine AS ErrorLine, @TransactionState AS TransactionState, @TransactionCount AS TransactionCount;
                THROW;
            END CATCH;
        END;
        """
    )
    assert any(w.get("code") == "XACT_STATE_SEMANTIC_DIFFERENCE" for w in ir_011.metadata["warnings"])
    assert any(w.get("code") == "TRANCOUNT_SEMANTIC_DIFFERENCE" for w in ir_011.metadata["warnings"])
    assert any(w.get("code") == "ERROR_LINE_SEMANTIC_DIFFERENCE" for w in ir_011.metadata["warnings"])
    assert any(w.get("code") == "ERROR_NUMBER_SEMANTIC_DIFFERENCE" for w in ir_011.metadata["warnings"])
    assert any(w.get("code") == "CATCH_DIAGNOSTIC_PROPAGATED_IN_EXCEPTION" for w in ir_011.metadata["warnings"])
    assert "p__trancount" not in sql_011
    assert "p_initialtransactioncount" not in sql_011
    assert "p_transactionstate" not in sql_011
    assert "p_transactioncount" not in sql_011
    assert "CAST(NULL AS INT)" not in sql_011
    assert "CASE SQLSTATE" not in sql_011
    assert "PERFORM " not in sql_011
    assert "DROP TABLE IF EXISTS pg_temp.salarychanges" in sql_011

    ir_012, sql_012 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tran_012_exact
            @EmployeeID INT,
            @SalaryIncrement DECIMAL(12, 2),
            @MinimumSalary DECIMAL(12, 2),
            @DepartmentID INT,
            @ForceErrorLevel INT
        AS
        BEGIN
            SET NOCOUNT ON;
            BEGIN TRY
                BEGIN TRANSACTION;
                UPDATE _tx_ctx_suite.employees SET salary = salary + @SalaryIncrement WHERE employeeid = @EmployeeID;
                IF @@ROWCOUNT = 0 THROW 50021, 'Level 1: Employee not found.', 1;
                BEGIN TRY
                    BEGIN TRANSACTION;
                    UPDATE _tx_ctx_suite.employees SET IsActive = 1 WHERE employeeid = @EmployeeID;
                    IF @ForceErrorLevel = 2 THROW 50022, 'Level 2: Forced error.', 1;
                    BEGIN TRY
                        BEGIN TRANSACTION;
                        SAVE TRANSACTION Level3Savepoint;
                        UPDATE _tx_ctx_suite.employees SET email = CONCAT('level3_', employeeid, '@example.com') WHERE employeeid = @EmployeeID;
                        IF @ForceErrorLevel = 3 THROW 50023, 'Level 3: Forced error.', 1;
                        BEGIN TRY
                            BEGIN TRANSACTION;
                            INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('LEVEL4_TRANSACTION_STARTED', 0);
                            IF @ForceErrorLevel = 4 THROW 50024, 'Level 4: Forced error.', 1;
                            BEGIN TRY
                                BEGIN TRANSACTION;
                                INSERT INTO _tx_ctx_suite.employeeaudit (actionname, IsProcessed) VALUES ('LEVEL5_TRANSACTION_COMPLETED', 1);
                                UPDATE _tx_ctx_suite.employees SET salary = salary + 1000 WHERE employeeid = @EmployeeID;
                                IF @ForceErrorLevel = 5 THROW 50025, 'Level 5: Forced error.', 1;
                                COMMIT TRANSACTION;
                            END TRY
                            BEGIN CATCH
                                IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                                THROW;
                            END CATCH;
                            COMMIT TRANSACTION;
                        END TRY
                        BEGIN CATCH
                            IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                            THROW;
                        END CATCH;
                        COMMIT TRANSACTION;
                    END TRY
                    BEGIN CATCH
                        IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                        THROW;
                    END CATCH;
                    COMMIT TRANSACTION;
                END TRY
                BEGIN CATCH
                    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                    THROW;
                END CATCH;
                COMMIT TRANSACTION;
            END TRY
            BEGIN CATCH
                DECLARE @ErrorNumber INT = ERROR_NUMBER();
                DECLARE @ErrorMessage NVARCHAR(4000) = ERROR_MESSAGE();
                DECLARE @ErrorLine INT = ERROR_LINE();
                DECLARE @TransactionState INT = XACT_STATE();
                DECLARE @TransactionCount INT = @@TRANCOUNT;
                IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                SELECT @ErrorNumber AS ErrorNumber, @ErrorMessage AS ErrorMessage, @ErrorLine AS ErrorLine, @TransactionState AS TransactionState, @TransactionCount AS TransactionCount;
                THROW;
            END CATCH;
            SELECT employeeid, name, salary, IsActive, email FROM _tx_ctx_suite.employees WHERE employeeid = @EmployeeID;
        END;
        """
    )

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(sql_006)
        cur.execute(sql_011)
        cur.execute(sql_012)

        # Verify sp_tran_006 commit + rollback error propagation with exception DETAIL
        cur.execute("CALL _tx_ctx_suite.sp_tran_006_exact(1, 55000.00)")
        cur.execute("SELECT salary FROM _tx_ctx_suite.employees WHERE employeeid = 1")
        assert float(cur.fetchone()[0]) == 55000.00
        with pytest.raises(psycopg.Error, match="Salary must be greater than zero") as exc_info_006:
            cur.execute("CALL _tx_ctx_suite.sp_tran_006_exact(1, -10.00)")
        detail_006 = exc_info_006.value.diag.message_detail or ""
        assert "pg_sqlstate=P0001" in detail_006
        assert "pg_message_text=Salary must be greater than zero." in detail_006
        assert "pg_context_line=" in detail_006
        assert "mssql_error_number=UNSUPPORTED_IN_POSTGRESQL" in detail_006
        assert "mssql_xact_state=UNSUPPORTED_IN_POSTGRESQL" in detail_006
        assert "mssql_trancount=UNSUPPORTED_IN_POSTGRESQL" in detail_006
        cur.execute("SELECT salary FROM _tx_ctx_suite.employees WHERE employeeid = 1")
        assert float(cur.fetchone()[0]) == 55000.00

    # Verify sp_tran_011 savepoint rollback path + forced error rollback + repeated CALL inside same tx
    pg_conn.autocommit = False
    try:
        with pg_conn.cursor() as cur:
            with pytest.raises(psycopg.Error, match="Forced error for transaction rollback testing") as exc_info_011:
                cur.execute("CALL _tx_ctx_suite.sp_tran_011_exact(10, 10.00, 70000.00, TRUE, TRUE, 'c11a', 'c11b')")
            detail_011 = exc_info_011.value.diag.message_detail or ""
            assert "pg_sqlstate=P0001" in detail_011
            assert "pg_context_line=" in detail_011
            assert "mssql_error_number=UNSUPPORTED_IN_POSTGRESQL" in detail_011
            assert "mssql_xact_state=UNSUPPORTED_IN_POSTGRESQL" in detail_011
            assert "mssql_trancount=UNSUPPORTED_IN_POSTGRESQL" in detail_011
            pg_conn.rollback()

            cur.execute("CALL _tx_ctx_suite.sp_tran_011_exact(10, 10.00, 70000.00, TRUE, FALSE, 'c11a', 'c11b')")
            c11a, c11b = cur.fetchone()
            cur.execute(f'FETCH ALL FROM "{c11a}"')
            changes = [(r[0], float(r[2]), float(r[3]), float(r[4])) for r in cur.fetchall()]
            assert changes == [(1, 55000.00, 60500.00, 5500.00), (2, 80000.00, 88000.00, 8000.00)]
            cur.execute(f'FETCH ALL FROM "{c11b}"')
            tc_row = cur.fetchone()
            assert tc_row == (1,)
            cur.execute(f'CLOSE "{c11a}"; CLOSE "{c11b}";')
            # Second call within same uncommitted tx must succeed cleanly without temp-table collision
            cur.execute("CALL _tx_ctx_suite.sp_tran_011_exact(10, 5.00, 70000.00, TRUE, FALSE, 'c11a2', 'c11b2')")
            c11a2, _ = cur.fetchone()
            cur.execute(f'FETCH ALL FROM "{c11a2}"')
            assert len(cur.fetchall()) == 2
            pg_conn.commit()
            cur.execute("SELECT IsActive FROM _tx_ctx_suite.employees WHERE employeeid = 2")
            assert cur.fetchone()[0] is True  # Rolled back by savepoint SalaryUpdateCompleted!
            pg_conn.commit()

            # Verify sp_tran_012 forced error at level 5 + success path at level 0
            with pytest.raises(psycopg.Error, match="Level 5: Forced error") as exc_info_012:
                cur.execute("CALL _tx_ctx_suite.sp_tran_012_exact(1, 500.00, 10000.00, 10, 5, 'c12e')")
            detail_012 = exc_info_012.value.diag.message_detail or ""
            assert "pg_sqlstate=P0001" in detail_012
            pg_conn.rollback()

            cur.execute("CALL _tx_ctx_suite.sp_tran_012_exact(1, 500.00, 10000.00, 10, 0, 'c12ok')")
            c12ok = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c12ok}"')
            r12 = cur.fetchone()
            assert (float(r12[2]), r12[4]) == (65025.00, "level3_1@example.com")
            pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        raise


def test_pg_version_compatibility_update_returning_old_new_and_local_temp_repeat(pg_conn):
    ir_out = _convert_ir_only(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_upd_ver_compat @DeptID INT AS
        BEGIN
            DECLARE @Diffs TABLE (employeeid INT, oldsalary DECIMAL(12,2), newsalary DECIMAL(12,2));
            UPDATE _tx_ctx_suite.employees
            SET salary = salary + 1000
            OUTPUT INSERTED.employeeid, DELETED.salary, INSERTED.salary INTO @Diffs
            WHERE departmentid = @DeptID;
            SELECT employeeid, oldsalary, newsalary FROM @Diffs ORDER BY employeeid;
        END;
        """
    )
    sql_pg18 = PostgreSQLGenerator(target_pg_version=18).generate(ir_out)
    sql_pg17 = PostgreSQLGenerator(target_pg_version=17).generate(ir_out)
    assert "RETURNING WITH (OLD AS " in sql_pg18
    assert "RETURNING WITH (" not in sql_pg17
    assert "AS MATERIALIZED" in sql_pg17

    _, sql_tmp_repeat = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_temp_repeat AS
        BEGIN
            CREATE TABLE #WorkItems (id INT, note VARCHAR(50));
            INSERT INTO #WorkItems (id, note) VALUES (1, 'ok');
            SELECT id, note FROM #WorkItems;
        END;
        """
    )
    assert "DROP TABLE IF EXISTS pg_temp.WorkItems;" in sql_tmp_repeat

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            TRUNCATE TABLE _tx_ctx_suite.employees;
            INSERT INTO _tx_ctx_suite.employees (employeeid, name, departmentid, salary, isactive, email)
            VALUES (1, 'Alice', 10, 50000.00, TRUE, 'a@ex.com');
            """
        )
        cur.execute(sql_pg17)
        cur.execute(sql_tmp_repeat)

    pg_conn.autocommit = False
    try:
        with pg_conn.cursor() as cur:
            # PG <= 17 CTE snapshot fallback executes accurately on PostgreSQL too
            cur.execute("CALL _tx_ctx_suite.sp_upd_ver_compat(10, 'c_v17')")
            c17 = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{c17}"')
            assert [(r[0], float(r[1]), float(r[2])) for r in cur.fetchall()] == [(1, 50000.00, 51000.00)]
            cur.execute(f'CLOSE "{c17}"')

            # Repeated #local_temp CALL in same transaction must succeed
            cur.execute("CALL _tx_ctx_suite.sp_temp_repeat('c_t1')")
            t1 = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{t1}"')
            assert cur.fetchall() == [(1, "ok")]
            cur.execute(f'CLOSE "{t1}"')
            cur.execute("CALL _tx_ctx_suite.sp_temp_repeat('c_t2')")
            t2 = cur.fetchone()[0]
            cur.execute(f'FETCH ALL FROM "{t2}"')
            assert cur.fetchall() == [(1, "ok")]
            pg_conn.commit()
    except Exception:
        pg_conn.rollback()
        raise


def test_transaction_isolation_level_conversion_and_live_execution(pg_conn):
    """DB-driven SET TRANSACTION ISOLATION LEVEL converts cleanly and blocks incompatible contexts."""
    _, sql_serializable = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_iso_serializable
            @AccountID INT,
            @Delta DECIMAL(12, 2)
        AS
        BEGIN
            SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts
            SET balance = balance + @Delta
            WHERE accountid = @AccountID;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert "COMMIT;" in sql_serializable
    assert "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;" in sql_serializable

    _, sql_snapshot = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_iso_snapshot AS
        BEGIN
            SET TRANSACTION ISOLATION LEVEL SNAPSHOT;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;" in sql_snapshot

    _, sql_read_uncommitted = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_iso_read_uncommitted AS
        BEGIN
            SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert "SET TRANSACTION ISOLATION LEVEL READ COMMITTED;" in sql_read_uncommitted

    for label, bad_sql, expected_reason in (
        (
            "cursor",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_iso_cursor AS
            BEGIN
                SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
                SELECT accountid, balance FROM _tx_ctx_suite.accounts;
            END;
            """,
            "ISOLATION_LEVEL_CURSOR_CONFLICT",
        ),
        (
            "subtransaction",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_iso_try AS
            BEGIN
                BEGIN TRY
                    SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
                    UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
                END TRY
                BEGIN CATCH
                    THROW;
                END CATCH;
            END;
            """,
            "ISOLATION_LEVEL_SUBTRANSACTION_UNSUPPORTED",
        ),
        (
            "after_dml",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_iso_after_dml AS
            BEGIN
                UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
                SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
            END;
            """,
            "ISOLATION_LEVEL_AFTER_DML_UNSUPPORTED",
        ),
    ):
        pg_ir = _convert_ir_only(bad_sql)
        assert pg_ir.metadata["transaction_context"]["ownership"] == "incompatible", label
        warnings = pg_ir.metadata.get("warnings", [])
        assert any(
            w.get("code") == "TRANSACTION_CONTEXT_INCOMPATIBLE"
            and w.get("reason_code") == expected_reason
            for w in warnings
        ), (label, warnings)

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("UPDATE _tx_ctx_suite.accounts SET balance = 100.00 WHERE accountid = 1")
        cur.execute(sql_serializable)
        cur.execute("CALL _tx_ctx_suite.sp_iso_serializable(1, 25.50)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 125.50


def test_legacy_error_status_guard_conversion_and_live_rollback(pg_conn):
    """DB-driven @@ERROR zero/non-zero guards convert to exception-block semantics without explicit COMMIT/ROLLBACK."""
    _, sql_guard = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_err_guard
            @AccountID INT,
            @Delta DECIMAL(12, 2)
        AS
        BEGIN
            BEGIN TRANSACTION;
            UPDATE _tx_ctx_suite.accounts
            SET balance = balance + @Delta
            WHERE accountid = 1;
            INSERT INTO _tx_ctx_suite.accounts (accountid, balance)
            VALUES (@AccountID, 50.00);
            IF @@ERROR <> 0
            BEGIN
                ROLLBACK TRANSACTION;
                RETURN;
            END;
            COMMIT TRANSACTION;
        END;
        """
    )
    assert "BOOLEAN" not in sql_guard
    assert "ROLLBACK;" not in sql_guard
    assert "COMMIT;" not in sql_guard
    assert "EXCEPTION WHEN OTHERS THEN" in sql_guard
    assert "RETURN;" in sql_guard

    _, sql_zero = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_err_zero @AccountID INT AS
        BEGIN
            BEGIN TRANSACTION;
            INSERT INTO _tx_ctx_suite.accounts (accountid, balance)
            VALUES (@AccountID, 10.00);
            IF @@ERROR = 0
                COMMIT TRANSACTION;
            ELSE
                ROLLBACK TRANSACTION;
        END;
        """
    )
    assert "BOOLEAN" not in sql_zero
    assert "ROLLBACK;" not in sql_zero
    assert "COMMIT;" not in sql_zero
    assert "EXCEPTION WHEN OTHERS THEN" in sql_zero

    for label, bad_sql in (
        (
            "integer_code",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_err_code AS
            BEGIN
                INSERT INTO _tx_ctx_suite.accounts (accountid, balance)
                VALUES (99, 10.00);
                IF @@ERROR = 2627 ROLLBACK TRANSACTION;
            END;
            """,
        ),
        (
            "select_error",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_err_select AS
            BEGIN
                SELECT @@ERROR AS ErrorCode;
            END;
            """,
        ),
        (
            "no_preceding_stmt",
            """
            CREATE PROCEDURE _tx_ctx_suite.sp_err_first AS
            BEGIN
                IF @@ERROR <> 0 RETURN;
            END;
            """,
        ),
    ):
        pg_ir = _convert_ir_only(bad_sql)
        assert pg_ir.metadata["transaction_context"]["ownership"] == "incompatible", label
        warnings = pg_ir.metadata.get("warnings", [])
        assert any(
            w.get("code") == "TRANSACTION_CONTEXT_INCOMPATIBLE"
            and w.get("reason_code") == "ERROR_STATUS_UNSUPPORTED"
            for w in warnings
        ), (label, warnings)

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute("DELETE FROM _tx_ctx_suite.accounts WHERE accountid = 99")
        cur.execute("UPDATE _tx_ctx_suite.accounts SET balance = 100.00 WHERE accountid = 1")
        cur.execute(sql_guard)
        # Success path commits both UPDATE and INSERT
        cur.execute("CALL _tx_ctx_suite.sp_err_guard(99, 25.00)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 125.00
        # Duplicate PK triggers EXCEPTION guard and rolls back prior UPDATE cleanly
        cur.execute("CALL _tx_ctx_suite.sp_err_guard(99, 50.00)")
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 125.00
