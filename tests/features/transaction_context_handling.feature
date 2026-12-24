@transactions @tsql_specific
Feature: Context-Aware Transaction, Exception, TVP, Isolation, EXEC, and XML Shredding
  BDD-organized feature scenarios covering transaction ownership, savepoints, XACT_STATE/TRANCOUNT,
  TRY/CATCH diagnostics, isolation levels, legacy @@ERROR, INSERT EXEC, READONLY TVPs, and XML shredding.

  @level3 @transactions @nested
  Scenario: TXCTX-001 - Nested transactions commit cleanly at outermost level
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then nested COMMIT is omitted and outermost COMMIT succeeds live on PostgreSQL

  @level4 @transactions @savepoints
  Scenario: TXCTX-002 - Savepoint subtransaction preserves prior update on partial rollback
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then savepoint subtransaction commits first update and rolls back second update

  @level3 @xact_state @incompatible
  Scenario: TXCTX-003 - XACT_STATE outside CATCH rejects generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xs1 AS BEGIN IF XACT_STATE() = 1 COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with XACT_STATE_UNSUPPORTED

  @level3 @xact_state @incompatible
  Scenario: TXCTX-004 - XACT_STATE committable check in CATCH rejects generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xs2 AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 50 WHERE accountid = 1; END TRY BEGIN CATCH IF XACT_STATE() = 1 COMMIT; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with XACT_STATE_UNSUPPORTED

  @level3 @xact_state @incompatible
  Scenario: TXCTX-005 - XACT_STATE scalar projection rejects generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xs3 AS BEGIN SELECT XACT_STATE() AS st; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with XACT_STATE_UNSUPPORTED

  @level4 @xact_state @diagnostics
  Scenario: TXCTX-006 - CATCH XACT_STATE diagnostic and rollback guard before THROW propagates DETAIL
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then conversion omits fake scalar defaults and propagates diagnostic DETAIL without ROLLBACK

  @level3 @diagnostics @error_number
  Scenario: TXCTX-007 - ERROR_NUMBER variable rewrite preserves declaration and SELECT alias
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then declaration and ErrorNumber alias remain preserved in IR

  @level3 @transactions @incompatible
  Scenario: TXCTX-008 - Transaction control in FUNCTION procedure type is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.fn_bad AS BEGIN BEGIN TRAN; UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; COMMIT TRAN; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with TRANSACTION_NOT_ALLOWED_IN_FUNCTION

  @level3 @transactions @incompatible
  Scenario: TXCTX-009 - Explicit ROLLBACK inside TRY subtransaction body is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_try_rb AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; ROLLBACK TRANSACTION; END TRY BEGIN CATCH THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion detects SUBTRANSACTION_TERMINATION_UNSUPPORTED

  @level3 @transactions @incompatible
  Scenario: TXCTX-010 - Mid-TRY COMMIT before subsequent DML is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_mid_commit AS BEGIN BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = 10 WHERE accountid = 1; COMMIT TRANSACTION; UPDATE _tx_ctx_suite.accounts SET balance = 20 WHERE accountid = 2; END TRY BEGIN CATCH THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion detects SUBTRANSACTION_COMMIT_UNSUPPORTED

  @level3 @transactions @incompatible
  Scenario: TXCTX-011 - Pre-TRY DML with non-propagating CATCH ROLLBACK is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_scope_mismatch AS BEGIN BEGIN TRAN; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('before_try'); BEGIN TRY UPDATE _tx_ctx_suite.accounts SET balance = -1 WHERE accountid = 1; END TRY BEGIN CATCH ROLLBACK TRANSACTION; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion detects SUBTRANSACTION_ROLLBACK_SCOPE_MISMATCH

  @level3 @transactions @incompatible @cursor
  Scenario: TXCTX-012 - REF CURSOR opened before ROLLBACK without THROW is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_cur_rb @Fail INT AS BEGIN SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid; UPDATE _tx_ctx_suite.accounts SET balance = 99 WHERE accountid = 1; IF @Fail = 1 BEGIN ROLLBACK TRAN; END; END;
      """
    When migrated from mssql to postgres
    Then conversion detects ROLLBACK_WITHOUT_ERROR_PROPAGATION_IN_CURSOR_PROC

  @level3 @cursor @inout @live_pg
  Scenario: TXCTX-013 - Non-transactional procedure preserves INOUT and multiple REFCURSOR outputs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_no_tx @ID INT, @OutBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          SELECT @OutBal = balance FROM _tx_ctx_suite.accounts WHERE accountid = @ID;
          SELECT accountid, balance FROM _tx_ctx_suite.accounts ORDER BY accountid;
          SELECT COUNT(*) AS total_cnt FROM _tx_ctx_suite.audit_log;
      END;
      """
    When migrated from mssql to postgres
    Then live caller execution retrieves INOUT parameter and both cursors

  @level3 @transactions @cursor @live_pg
  Scenario: TXCTX-014 - Caller-owned REF CURSOR procedure with conditional ROLLBACK and THROW
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then error path raises to caller for rollback and success path fetches cursor cleanly

  @level4 @transactions @cursor @live_pg
  Scenario: TXCTX-015 - SP_TRAN_002 conditional rollback with internal PTX01 subtransaction and cursor
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution handles THROW, internal rollback below minimum salary, and commit path

  @level4 @transactions @cursor @live_pg
  Scenario: TXCTX-016 - Conditional ROLLBACK with early RETURN before REF CURSOR
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live abort path rolls back DML safely and preserves caller cursor contract

  @level2 @transactions @live_pg
  Scenario: TXCTX-017 - Procedure-managed BEGIN TRAN UPDATE COMMIT without result sets
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_upd_commit @ID INT, @NewBal DECIMAL(12,2) AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE _tx_ctx_suite.accounts SET balance = @NewBal WHERE accountid = @ID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then live execution commits updated balance

  @level3 @transactions @live_pg
  Scenario: TXCTX-018 - Procedure-managed conditional ROLLBACK and THROW
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then abort raises and rolls back while non-abort commits

  @level3 @transactions @xact_state @live_pg
  Scenario: TXCTX-019 - TRY CATCH with XACT_STATE equals -1 rollback guard on constraint violation
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then CHECK violation rolls back earlier update and rethrows cleanly

  @level3 @transactions @inout @live_pg
  Scenario: TXCTX-020 - Procedure-managed transaction with INOUT parameter and no cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_tx_inout @ID INT, @NewBal DECIMAL(12,2), @UpdatedBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE _tx_ctx_suite.accounts SET balance = @NewBal WHERE accountid = @ID;
          SELECT @UpdatedBal = balance FROM _tx_ctx_suite.accounts WHERE accountid = @ID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then live execution commits update and returns INOUT parameter

  @level4 @transactions @cursor @inout @live_pg
  Scenario: TXCTX-021 - Caller-owned transaction with multiple REF CURSORs and INOUT parameter
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then caller transaction fetches both cursors and INOUT output before committing

  @level4 @transactions @cursor @try_catch @live_pg
  Scenario: TXCTX-022 - REF CURSOR CATCH rollback injects propagation to caller
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then failure propagates exception so caller rolls back transaction cleanly

  @level4 @transactions @trancount @nested @live_pg
  Scenario: TXCTX-023 - SP_TRAN_004 nested rollback and @@TRANCOUNT metadata outputs
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then nested rollback preserves original balance and reports UNSUPPORTED_IN_POSTGRESQL for @@TRANCOUNT

  @level4 @trancount @incompatible
  Scenario: TXCTX-024 - WHILE/IF control-flow @@TRANCOUNT loop rejected without fake counter
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then conversion fails safely with TRANCOUNT_CONTROL_FLOW_UNSUPPORTED

  @level4 @trancount @incompatible
  Scenario: TXCTX-025 - Arithmetic @@TRANCOUNT calculation rejected without fake counter
    Given the MSSQL stored procedure:
      """sql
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
      """
    When migrated from mssql to postgres
    Then conversion fails safely with TRANCOUNT_CONTROL_FLOW_UNSUPPORTED

  @level3 @trancount @try_catch @live_pg
  Scenario: TXCTX-026 - Pure TRY/CATCH @@TRANCOUNT rollback guard executes cleanly
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then pure CATCH guard is folded cleanly and rolls back invalid CHECK update

  @level4 @savepoints @cursor @live_pg
  Scenario: TXCTX-027 - SP_TRAN_005 savepoint partial rollback with REF CURSOR
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution keeps pre-savepoint update and returns updated row in cursor

  @level4 @savepoints @live_pg
  Scenario: TXCTX-028 - Sibling multiple savepoints with repeated rollback
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution rolls back both attempts inside sp1 and commits sp2

  @level4 @savepoints @nested @live_pg
  Scenario: TXCTX-029 - Nested savepoints rolling back conditionally to inner or earlier outer savepoint
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution honors both inner sp2 and earlier outer sp1 rollback modes

  @level4 @savepoints @live_pg
  Scenario: TXCTX-030 - Partial savepoint rollback followed by full ROLLBACK TRANSACTION
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then full rollback undoes all transaction work cleanly

  @level4 @savepoints @loops @live_pg
  Scenario: TXCTX-031 - Savepoint inside WHILE loop with conditional IF/ELSE rollback
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live loop keeps non-rolled-back iterations and rolls back iteration 2

  @level4 @savepoints @exceptions @live_pg
  Scenario: TXCTX-032 - Real constraint error inside savepoint block is not swallowed
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then CHECK violation propagates out of subtransaction cleanly

  @level4 @savepoints @try_catch @live_pg
  Scenario: TXCTX-033 - Savepoint inside BEGIN TRY isolates inner rollback while catching real errors
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then outer TRY/CATCH handles real errors cleanly while savepoint stays isolated

  @level3 @savepoints @incompatible
  Scenario: TXCTX-034 - Orphan ROLLBACK TO savepoint without SAVE TRANSACTION is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp1 AS BEGIN BEGIN TRAN; ROLLBACK TRAN no_such_sp; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-035 - Savepoint crossing into WHILE loop boundary is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp2 AS BEGIN DECLARE @i INT = 0; BEGIN TRAN; SAVE TRAN sp1; WHILE @i < 1 BEGIN INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); ROLLBACK TRAN sp1; SET @i = 1; END; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-036 - Savepoint crossing TRY/CATCH boundary is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp3 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; BEGIN TRY INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); ROLLBACK TRAN sp1; END TRY BEGIN CATCH PRINT 'err'; END CATCH; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-037 - Conditional repeated savepoint rollback across distinct IFs is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp4 @A INT, @B INT AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); IF @A = 1 ROLLBACK TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('y'); IF @B = 1 ROLLBACK TRAN sp1; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-038 - Conditional savepoint branch with trailing DML after rollback is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp5 @A INT AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('x'); IF @A = 1 BEGIN ROLLBACK TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('after'); END; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-039 - Non-LIFO savepoint rollback to invalidated inner savepoint is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp6 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('1'); SAVE TRAN sp2; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('2'); ROLLBACK TRAN sp1; ROLLBACK TRAN sp2; COMMIT; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SAVEPOINT_NOT_SUPPORTED_IN_PLPGSQL

  @level3 @savepoints @incompatible
  Scenario: TXCTX-040 - COMMIT inside active savepoint span is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_bad_sp7 AS BEGIN BEGIN TRAN; SAVE TRAN sp1; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('1'); COMMIT TRAN; INSERT INTO _tx_ctx_suite.audit_log (note) VALUES ('2'); ROLLBACK TRAN sp1; END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with SUBTRANSACTION_COMMIT_UNSUPPORTED

  @level3 @transactions @mandatory @live_pg
  Scenario: TXCTX-041 - TRAN-001 basic commit with @@ROWCOUNT check and THROW
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution handles missing-employee THROW and valid update cursor

  @level4 @transactions @nested @mandatory @live_pg
  Scenario: TXCTX-042 - TRAN-003 nested transaction multiple commits and @@TRANCOUNT projections
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution commits nested updates and surfaces UNSUPPORTED_IN_POSTGRESQL for @@TRANCOUNT

  @level4 @transactions @conditional @mandatory @live_pg
  Scenario: TXCTX-043 - TRAN-007 conditional transaction with nested IF/ELSE
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution honors conditional rollback threshold and commits above threshold

  @level4 @transactions @try_catch @mandatory @live_pg
  Scenario: TXCTX-044 - TRAN-008 multiple DML inside TRY/CATCH with XACT_STATE guard
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution rolls back missing-employee error and commits audit completion

  @level4 @transactions @savepoints @mandatory @live_pg
  Scenario: TXCTX-045 - TRAN-009 nested transaction with SAVE TRANSACTION and conditional rollback
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution keeps salary increment while rolling back IsActive flag via savepoint

  @level4 @transactions @output_clause @table_variable @mandatory @live_pg
  Scenario: TXCTX-046 - TRAN-010 transaction with OUTPUT INSERTED/DELETED into table variable
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution captures old/new salaries across repeated calls without temp table collision

  @level4 @transactions @try_catch @nested @live_pg
  Scenario: TXCTX-047 - TRAN-012 live 5-level nested TRY/CATCH diagnostic capture
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution unwinds all 5 levels cleanly and captures ERROR_MESSAGE/ERROR_LINE

  @level4 @transactions @try_catch @diagnostics @mandatory @live_pg
  Scenario: TXCTX-048 - TRAN-006 exact TRY/CATCH diagnostic SELECT before THROW
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live error propagation exposes PostgreSQL DETAIL diagnostics without fake scalar values

  @level4 @transactions @savepoints @output_clause @mandatory @live_pg
  Scenario: TXCTX-049 - TRAN-011 comprehensive transaction savepoint OUTPUT and TRY/CATCH integration
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution handles forced-error rollback, savepoint status rollback, cursors, and repeated CALLs

  @level4 @transactions @try_catch @nested @mandatory @live_pg
  Scenario: TXCTX-050 - TRAN-012 exact 5-level nested TRY/CATCH with REF CURSOR result
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution handles Level 5 forced error propagation and Level 0 cursor result

  @level4 @output_clause @pg_version @live_pg
  Scenario: TXCTX-051 - PG18 RETURNING WITH OLD NEW vs PG17 materialized CTE snapshot fallback
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then PG18 uses RETURNING WITH OLD/NEW and PG17 uses MATERIALIZED CTE executed live

  @level3 @temp_table @live_pg
  Scenario: TXCTX-052 - Local temp table drops existing pg_temp copy for repeated CALLs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_temp_repeat AS
      BEGIN
          CREATE TABLE #WorkItems (id INT, note VARCHAR(50));
          INSERT INTO #WorkItems (id, note) VALUES (1, 'ok');
          SELECT id, note FROM #WorkItems;
      END;
      """
    When migrated from mssql to postgres
    Then repeated CALLs inside one uncommitted transaction succeed live

  @level3 @isolation @live_pg
  Scenario: TXCTX-053 - SET TRANSACTION ISOLATION LEVEL SERIALIZABLE converts and executes live
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then conversion emits SERIALIZABLE isolation level and executes live

  @level3 @isolation
  Scenario: TXCTX-054 - SET TRANSACTION ISOLATION LEVEL SNAPSHOT maps to REPEATABLE READ
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_iso_snapshot AS
      BEGIN
          SET TRANSACTION ISOLATION LEVEL SNAPSHOT;
          BEGIN TRANSACTION;
          UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits REPEATABLE READ isolation level

  @level3 @isolation
  Scenario: TXCTX-055 - SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED maps to READ COMMITTED
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_iso_read_uncommitted AS
      BEGIN
          SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;
          BEGIN TRANSACTION;
          UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits READ COMMITTED isolation level

  @level3 @isolation @incompatible
  Scenario: TXCTX-056 - Isolation level in REF CURSOR procedure flags ISOLATION_LEVEL_CURSOR_CONFLICT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_iso_cursor AS
      BEGIN
          SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
          SELECT accountid, balance FROM _tx_ctx_suite.accounts;
      END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ISOLATION_LEVEL_CURSOR_CONFLICT

  @level3 @isolation @incompatible
  Scenario: TXCTX-057 - Isolation level inside TRY subtransaction flags ISOLATION_LEVEL_SUBTRANSACTION_UNSUPPORTED
    Given the MSSQL stored procedure:
      """sql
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
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ISOLATION_LEVEL_SUBTRANSACTION_UNSUPPORTED

  @level3 @isolation @incompatible
  Scenario: TXCTX-058 - Isolation level after DML flags ISOLATION_LEVEL_AFTER_DML_UNSUPPORTED
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_iso_after_dml AS
      BEGIN
          UPDATE _tx_ctx_suite.accounts SET balance = balance + 1 WHERE accountid = 1;
          SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
      END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ISOLATION_LEVEL_AFTER_DML_UNSUPPORTED

  @level4 @legacy_error @try_catch @live_pg
  Scenario: TXCTX-059 - Legacy @@ERROR non-zero guard converts to EXCEPTION block and rolls back live
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then duplicate PK triggers EXCEPTION handler and undoes earlier UPDATE without BOOLEAN flag or COMMIT/ROLLBACK

  @level4 @legacy_error @try_catch
  Scenario: TXCTX-060 - Legacy @@ERROR equals 0 branch converts to EXCEPTION block without COMMIT/ROLLBACK
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then conversion emits BEGIN...EXCEPTION block cleanly

  @level3 @legacy_error @incompatible
  Scenario: TXCTX-061 - Legacy @@ERROR comparison against specific integer code is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_err_code AS
      BEGIN
          INSERT INTO _tx_ctx_suite.accounts (accountid, balance)
          VALUES (99, 10.00);
          IF @@ERROR = 2627 ROLLBACK TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ERROR_STATUS_UNSUPPORTED

  @level3 @legacy_error @incompatible
  Scenario: TXCTX-062 - Legacy @@ERROR in SELECT projection is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_err_select AS
      BEGIN
          SELECT @@ERROR AS ErrorCode;
      END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ERROR_STATUS_UNSUPPORTED

  @level3 @legacy_error @incompatible
  Scenario: TXCTX-063 - Legacy @@ERROR guard with no preceding statement is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_err_first AS
      BEGIN
          IF @@ERROR <> 0 RETURN;
      END;
      """
    When migrated from mssql to postgres
    Then conversion fails safely with ERROR_STATUS_UNSUPPORTED

  @level3 @insert_exec @live_pg
  Scenario: TXCTX-064 - Callee procedure returning active accounts for INSERT EXEC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_get_active_accounts AS
      BEGIN
          SELECT accountid, balance
          FROM _tx_ctx_suite.accounts
          WHERE balance >= 150.00
          ORDER BY accountid;
      END;
      """
    When migrated from mssql to postgres
    Then procedure opens refcursor for caller or INSERT EXEC FETCH loop

  @level3 @insert_exec @live_pg
  Scenario: TXCTX-065 - Parameterized callee procedure returning filtered accounts for INSERT EXEC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_get_min_accounts
          @MinBalance DECIMAL(12, 2)
      AS
      BEGIN
          SELECT accountid, balance
          FROM _tx_ctx_suite.accounts
          WHERE balance >= @MinBalance
          ORDER BY accountid;
      END;
      """
    When migrated from mssql to postgres
    Then procedure binds @MinBalance and opens refcursor

  @level4 @insert_exec @live_pg
  Scenario: TXCTX-066 - Parameterless INSERT EXEC converts to CALL and cursor FETCH loop
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_ins_exec_169 AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          EXEC _tx_ctx_suite.sp_get_active_accounts;
      END;
      """
    When migrated from mssql to postgres
    Then live execution inserts fetched cursor rows into archive_accounts

  @level4 @insert_exec @parameterized @live_pg
  Scenario: TXCTX-067 - Named-parameter INSERT EXEC passes p_minbalance into CALL and FETCH loop
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_ins_exec_170
          @MinBal DECIMAL(12, 2)
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          EXEC _tx_ctx_suite.sp_get_min_accounts @MinBalance = @MinBal;
      END;
      """
    When migrated from mssql to postgres
    Then live execution passes named parameter and inserts filtered cursor rows

  @level4 @tvp @live_pg
  Scenario: TXCTX-068 - READONLY TVP parameter preserves source columns and deduplicates CREATE TYPE
    Given the MSSQL stored procedure:
      """sql
      CREATE TYPE _tx_ctx_suite.AccountInputType AS TABLE (
          accountid INT,
          balance DECIMAL(12, 2)
      );
      CREATE PROCEDURE _tx_ctx_suite.sp_tvp_insert
          @Items _tx_ctx_suite.AccountInputType READONLY,
          @Extra _tx_ctx_suite.AccountInputType READONLY
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          SELECT accountid, balance FROM @Items;
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          SELECT e.accountid, e.balance FROM @Extra AS e;
      END;
      """
    When migrated from mssql to postgres
    Then composite type deploys idempotently and handles NULL, empty, and multi-row TVP arrays live

  @level4 @tvp @live_pg
  Scenario: TXCTX-069 - READONLY TVP parameter with explicit UNNEST alias and WHERE predicate
    Given the MSSQL stored procedure:
      """sql
      CREATE TYPE _tx_ctx_suite.AccountInputType AS TABLE (
          accountid INT,
          balance DECIMAL(12, 2)
      );
      CREATE PROCEDURE _tx_ctx_suite.sp_tvp_insert_filtered
          @MinBalance DECIMAL(12, 2),
          @Items _tx_ctx_suite.AccountInputType READONLY
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          SELECT i.accountid, i.balance
          FROM @Items AS i
          WHERE i.balance >= @MinBalance;
      END;
      """
    When migrated from mssql to postgres
    Then live execution filters rows from UNNEST(p_items) accurately

  @level4 @tvp @live_pg
  Scenario: TXCTX-070 - READONLY TVP with mismatched column types preserves original TVP definition
    Given the MSSQL stored procedure:
      """sql
      CREATE TYPE _tx_ctx_suite.MismatchInputType AS TABLE (
          accountid VARCHAR(20),
          balance VARCHAR(20)
      );
      CREATE PROCEDURE _tx_ctx_suite.sp_tvp_mismatch
          @Items _tx_ctx_suite.MismatchInputType READONLY
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          SELECT accountid, balance FROM @Items;
      END;
      """
    When migrated from mssql to postgres
    Then composite type retains VARCHAR(20) fields and rejects invalid runtime coercion

  @level4 @tvp
  Scenario: TXCTX-071 - Unqualified READONLY TVP resolves DB-seeded TABLE_VALUED metadata
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_172_unqual @Items TagInputType READONLY AS
      BEGIN
          INSERT INTO dbo.Tags (TagID, TagName)
          SELECT TagID, TagName FROM @Items;
      END;
      """
    When migrated from mssql to postgres
    Then composite type taginputtype and UNNEST expansion are emitted cleanly

  @level3 @tvp @incompatible
  Scenario: TXCTX-072 - Missing TVP table type metadata emits TVP_TYPE_METADATA_NOT_FOUND
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_tvp_missing
          @Items _tx_ctx_suite.MissingTableType READONLY
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid, balance)
          SELECT accountid, balance FROM @Items;
      END;
      """
    When migrated from mssql to postgres
    Then conversion blocks generation with TVP_TYPE_METADATA_NOT_FOUND

  @level3 @tvp @incompatible
  Scenario: TXCTX-073 - TVP column with unmapped SQL type emits TYPE_MAPPING_NOT_FOUND
    Given the MSSQL stored procedure:
      """sql
      CREATE TYPE _tx_ctx_suite.BadColInputType AS TABLE (
          accountid CUSTOM_UNKNOWN_SQL_TYPE
      );
      CREATE PROCEDURE _tx_ctx_suite.sp_tvp_badcol
          @Items _tx_ctx_suite.BadColInputType READONLY
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.archive_accounts (accountid)
          SELECT accountid FROM @Items;
      END;
      """
    When migrated from mssql to postgres
    Then conversion reports TYPE_MAPPING_NOT_FOUND without TEXT fallback

  @level4 @xml @live_pg
  Scenario: TXCTX-074 - XML .nodes() and .value() shredding converts to XMLTABLE and executes live
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xml_nodes_insert
          @Payload XML
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT
              x.n.value('@id', 'INT'),
              x.n.value('.', 'VARCHAR(50)')
          FROM @Payload.nodes('/tags/tag') AS x(n);
      END;
      """
    When migrated from mssql to postgres
    Then live execution unescapes XML entities and handles NULL XML cleanly

  @level4 @xml @joins @live_pg
  Scenario: TXCTX-075 - XML CROSS APPLY and OUTER APPLY column shredding convert to LATERAL XMLTABLE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xml_apply_shred
      AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_doc_tags (docid, tagid, tagname, tagid_copy)
          SELECT
              d.docid,
              x.n.value('@id', 'INT'),
              x.n.value('(name)[1]', 'NVARCHAR(100)'),
              x.n.value('@id', 'INT')
          FROM _tx_ctx_suite.xml_docs AS d
          CROSS APPLY d.docxml.nodes('/tags/tag') AS x(n);

          INSERT INTO _tx_ctx_suite.xml_doc_outer (docid, tagid, tagname)
          SELECT
              d.docid,
              x.n.value('@id', 'INT'),
              x.n.value('.', 'VARCHAR(50)')
          FROM _tx_ctx_suite.xml_docs AS d
          OUTER APPLY d.docxml.nodes('/tags/tag') AS x(n);
      END;
      """
    When migrated from mssql to postgres
    Then live execution handles CROSS JOIN LATERAL, LEFT JOIN LATERAL, and duplicate path deduplication

  @level3 @xml @live_pg
  Scenario: TXCTX-076 - Scalar XML .value() assignments convert via XMLTABLE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xml_scalar_value
          @Payload XML,
          @OutID INT OUT,
          @OutName VARCHAR(50) OUT
      AS
      BEGIN
          SET @OutID = @Payload.value('(/tags/tag/@id)[1]', 'INT');
          SET @OutName = @Payload.value('(/tags/tag)[1]', 'VARCHAR(50)');
      END;
      """
    When migrated from mssql to postgres
    Then live execution extracts scalar OUT parameters cleanly

  @level3 @xml @incompatible
  Scenario: TXCTX-077 - XML XPath using T-SQL sql:variable extension fails safely
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xml_bad_xquery @Payload XML, @MinID INT AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT x.n.value('@id', 'INT'), x.n.value('.', 'VARCHAR(50)')
          FROM @Payload.nodes('/tags/tag[@id > sql:variable("@MinID")]') AS x(n);
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits FUNCTION_SEMANTIC_TRANSLATION_FAILED

  @level3 @xml @incompatible
  Scenario: TXCTX-078 - XML .value() with unmapped SQL target type fails safely
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_xml_bad_type @Payload XML AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT x.n.value('@id', 'NO_SUCH_TYPE'), x.n.value('.', 'VARCHAR(50)')
          FROM @Payload.nodes('/tags/tag') AS x(n);
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits FUNCTION_SEMANTIC_TRANSLATION_FAILED

  @level4 @json @live_pg
  Scenario: TXCTX-079 - OPENJSON WITH schema shreds JSON array and single object live
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_openjson_with_insert @JsonDoc NVARCHAR(MAX) AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT TagID, TagName
          FROM OPENJSON(@JsonDoc)
          WITH (TagID INT '$.id', TagName VARCHAR(50) '$.name');
      END;
      """
    When migrated from mssql to postgres
    Then live execution inserts parsed JSON array rows and single object row cleanly

  @level4 @xml @openxml @live_pg
  Scenario: TXCTX-080 - sp_xml_preparedocument OPENXML WITH flags=1 shreds XML live via XMLTABLE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_openxml_attr_insert @XmlText NVARCHAR(MAX) AS
      BEGIN
          DECLARE @DocHandle INT;
          EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText;
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT TagID, TagName
          FROM OPENXML(@DocHandle, '/tags/tag', 1)
          WITH (TagID INT '@id', TagName VARCHAR(50) '@name');
          EXEC sp_xml_removedocument @DocHandle;
      END;
      """
    When migrated from mssql to postgres
    Then live execution omits handle calls and shreds attributes via XMLTABLE

  @level4 @xml @openxml @live_pg
  Scenario: TXCTX-081 - OPENXML flags=2 without explicit ColPattern defaults to element XPath
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_openxml_elem_insert @XmlText NVARCHAR(MAX) AS
      BEGIN
          DECLARE @DocHandle INT;
          EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText;
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT t.id, t.label
          FROM OPENXML(@DocHandle, '/tags/tag', 2)
          WITH (id INT, label VARCHAR(50)) AS t;
          EXEC sp_xml_removedocument @DocHandle;
      END;
      """
    When migrated from mssql to postgres
    Then live execution shreds element nodes and preserves explicit table alias t

  @level3 @xml @openxml @incompatible
  Scenario: TXCTX-082 - OPENXML referencing unbound handle fails safely
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_openxml_unbound @Handle INT AS
      BEGIN
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT TagID, TagName
          FROM OPENXML(@Handle, '/tags/tag', 1)
          WITH (TagID INT '@id', TagName VARCHAR(50) '@name');
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits FUNCTION_SEMANTIC_TRANSLATION_FAILED

  @level3 @xml @openxml @incompatible
  Scenario: TXCTX-083 - OPENXML with unmapped SQL column type fails safely
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _tx_ctx_suite.sp_openxml_bad_type @XmlText NVARCHAR(MAX) AS
      BEGIN
          DECLARE @DocHandle INT;
          EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText;
          INSERT INTO _tx_ctx_suite.xml_tags (tagid, tagname)
          SELECT TagID, TagName
          FROM OPENXML(@DocHandle, '/tags/tag', 1)
          WITH (TagID CUSTOM_UNKNOWN_SQL_TYPE '@id', TagName VARCHAR(50) '@name');
          EXEC sp_xml_removedocument @DocHandle;
      END;
      """
    When migrated from mssql to postgres
    Then conversion emits FUNCTION_SEMANTIC_TRANSLATION_FAILED
