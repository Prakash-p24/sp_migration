@transactions @xact_state @diagnostics @unit
Feature: XACT_STATE Diagnostics and Guard Handling
  Unit-level BDD scenarios for XACT_STATE() validation, diagnostic propagation, and rollback guard folding.

  @level3 @xact_state @incompatible
  Scenario: XACT-001 - XACT_STATE projection outside CATCH is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN SELECT XACT_STATE() AS State; END;
      """
    When migrated from mssql to postgres
    Then conversion reports XACT_STATE_UNSUPPORTED without fabricated values

  @level3 @xact_state @incompatible
  Scenario: XACT-002 - IF XACT_STATE equals 1 with COMMIT outside CATCH is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN IF XACT_STATE() = 1 SELECT 1; END;
      """
    When migrated from mssql to postgres
    Then conversion reports XACT_STATE_UNSUPPORTED without fabricated values

  @level3 @xact_state @incompatible
  Scenario: XACT-003 - DECLARE variable initialized from XACT_STATE outside CATCH is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN DECLARE @State INT = XACT_STATE(); SELECT @State AS State; END;
      """
    When migrated from mssql to postgres
    Then conversion reports XACT_STATE_UNSUPPORTED without fabricated values

  @level3 @xact_state @incompatible
  Scenario: XACT-004 - IF XACT_STATE equals 1 COMMIT inside CATCH is rejected
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN BEGIN TRY SELECT 1; END TRY BEGIN CATCH IF XACT_STATE() = 1 COMMIT TRANSACTION; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion reports XACT_STATE_UNSUPPORTED without fabricated values

  @level3 @xact_state @diagnostics
  Scenario: XACT-005 - CATCH-local DECLARE XACT_STATE diagnostic avoids fake numeric values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN BEGIN TRY SELECT 1; END TRY BEGIN CATCH DECLARE @State INT = XACT_STATE(); SELECT @State AS State; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion emits XACT_STATE_SEMANTIC_DIFFERENCE and avoids NULL::INTEGER or ROLLBACK

  @level3 @xact_state @diagnostics
  Scenario: XACT-006 - CATCH SELECT XACT_STATE diagnostic alongside rollback guard avoids fake values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS BEGIN BEGIN TRY SELECT 1; END TRY BEGIN CATCH SELECT XACT_STATE() AS TransactionState; IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then conversion emits XACT_STATE_SEMANTIC_DIFFERENCE and preserves exception semantics

  @level3 @xact_state @try_catch
  Scenario: XACT-007 - Pure CATCH XACT_STATE rollback guard is folded safely
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.p AS
      BEGIN
          BEGIN TRY
              SELECT 1;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0
                  ROLLBACK TRANSACTION;
              SELECT 2;
          END CATCH;
      END;
      """
    When migrated from mssql to postgres
    Then conversion omits XACT_STATE and inner ROLLBACK cleanly without warnings
