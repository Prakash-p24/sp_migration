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


def test_xact_state_catch_diagnostic_with_rollback_guard_is_supported():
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
                SELECT @TransactionState AS TransactionState;
                THROW;
            END CATCH;
        END;
        """
    )
    assert not any(
        warning.get("reason_code") == "XACT_STATE_UNSUPPORTED"
        for warning in pg_ir.metadata["warnings"]
    )
    pg_sql = PostgreSQLGenerator().generate(pg_ir)
    assert "ROLLBACK;" not in pg_sql
    assert "XACT_STATE" not in pg_sql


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
    assert not ir.metadata.get("warnings")
    tx_ctx = ir.metadata["transaction_context"]
    assert tx_ctx["ownership"] == "caller_owned"
    assert tx_ctx["has_nested_transactions"] is True
    assert tx_ctx["max_transaction_depth"] == 2
    assert tx_ctx["result_cursor_count"] == 1

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(pg_sql)

    pg_conn.autocommit = False
    with pg_conn.cursor() as cur:
        cur.execute(
            "CALL _tx_ctx_suite.sp_tran_004_nested_rollback(1, 'c_nested_rb', NULL, NULL, NULL)"
        )
        out_row = cur.fetchone()
        cur_name, outer_tc, inner_tc, after_tc = out_row
        assert str(outer_tc) == "1"
        assert str(inner_tc) == "2"
        assert str(after_tc) == "0"
        cur.execute(f'FETCH ALL FROM "{cur_name}"')
        fetched = [(r[0], float(r[1])) for r in cur.fetchall()]
        assert fetched == [(1, 100.00)]
        pg_conn.commit()


def test_pg_live_trancount_all_scenarios(pg_conn):
    # 1) Defensive start/commit guard + DECLARE @tc = @@TRANCOUNT + WHILE drain
    ir1, sql1 = _convert_ir_and_sql(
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
        """
    )
    assert not ir1.metadata.get("warnings")

    # 2) Mixed TRY/CATCH rollback guard + @@TRANCOUNT inspection before and after CATCH
    ir2, sql2 = _convert_ir_and_sql(
        """
        CREATE PROCEDURE _tx_ctx_suite.sp_tc_try_catch @BadAmt DECIMAL(12,2), @AfterTC INT OUTPUT AS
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
        """
    )
    assert not ir2.metadata.get("warnings")

    pg_conn.autocommit = True
    with pg_conn.cursor() as cur:
        cur.execute(sql1)
        cur.execute(sql2)

        cur.execute("CALL _tx_ctx_suite.sp_tc_guards(1, NULL)")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 130.00

        cur.execute("CALL _tx_ctx_suite.sp_tc_try_catch(-10.00, NULL)")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT balance FROM _tx_ctx_suite.accounts WHERE accountid = 1")
        assert float(cur.fetchone()[0]) == 130.00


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
