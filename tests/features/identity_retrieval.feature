@identity @tsql_specific
Feature: MSSQL Identity Retrieval Scenarios (SCOPE_IDENTITY, @@IDENTITY, and IDENT_CURRENT)
  BDD-organized feature scenarios for identity retrieval conversion and live PostgreSQL execution.

  @level2 @scope_identity @insert
  Scenario: IDENT-001 - SCOPE_IDENTITY prefers INSERT RETURNING INTO
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then the converted procedure uses INSERT RETURNING INTO without LASTVAL

  @level3 @scope_identity @fallback
  Scenario: IDENT-002 - SCOPE_IDENTITY falls back gracefully for unmapped table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_scope_unmapped
          @Code VARCHAR(30),
          @NewID INT OUTPUT
      AS
      BEGIN
          INSERT INTO _ident_suite.CustomOrders (Code) VALUES (@Code);
          SET @NewID = SCOPE_IDENTITY();
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure uses guarded LASTVAL fallback and emits semantic difference warning

  @level3 @at_at_identity @triggers
  Scenario: IDENT-003 - SP_INS_098 preserves trigger-aware @@IDENTITY semantics
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then the converted procedure preserves session-wide trigger identity lookup and warns

  @level3 @ident_current
  Scenario: IDENT-004 - SP_INS_099 uses dynamic pg_sequences catalog lookup
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then the converted procedure queries pg_catalog.pg_sequences dynamically

  @level3 @ident_current @uninitialized
  Scenario: IDENT-005 - Inline IDENT_CURRENT returns NULL for uninitialized sequence
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_sel_custom_ident
      AS
      BEGIN
          SELECT IDENT_CURRENT('_ident_suite.CustomOrders') AS CurrentCustomID;
      END;
      """
    When migrated from mssql to postgres
    Then live execution returns NULL before insert and sequence value after insert

  @level2 @ident_current @null_handling
  Scenario: IDENT-006 - IDENT_CURRENT(NULL) returns NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_sel_ident_null
          @OutVal INT OUTPUT
      AS
      BEGIN
          SET @OutVal = IDENT_CURRENT(NULL);
      END;
      """
    When migrated from mssql to postgres
    Then live execution returns NULL cleanly

  @level2 @ident_current
  Scenario: IDENT-007 - IDENT_CURRENT on table without identity column returns NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_sel_plain_ident
          @OutVal INT OUTPUT
      AS
      BEGIN
          SET @OutVal = IDENT_CURRENT('_ident_suite.plain_no_ident');
      END;
      """
    When migrated from mssql to postgres
    Then live execution ignores standalone non-identity sequences and returns NULL

  @level4 @at_at_identity @triggers @live_pg
  Scenario: IDENT-008 - Live @@IDENTITY captures trigger-generated identity value
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution captures trigger identity separately from SCOPE_IDENTITY

  @level3 @scope_identity @triggers @live_pg
  Scenario: IDENT-009 - Live SCOPE_IDENTITY ignores downstream trigger identity
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_scope_live
          @OrderCode VARCHAR(30),
          @ScopedID INT OUTPUT
      AS
      BEGIN
          INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode);
          SET @ScopedID = SCOPE_IDENTITY();
      END;
      """
    When migrated from mssql to postgres
    Then live execution returns the ParentOrders identity even when trigger inserts elsewhere

  @level3 @at_at_identity @live_pg
  Scenario: IDENT-010 - Live @@IDENTITY returns NULL for table with standalone non-identity sequence
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_plain_at_identity
          @PlainID INT,
          @OutIdent INT OUTPUT
      AS
      BEGIN
          INSERT INTO _ident_suite.plain_no_ident (PlainID) VALUES (@PlainID);
          SET @OutIdent = @@IDENTITY;
      END;
      """
    When migrated from mssql to postgres
    Then live execution returns NULL rather than standalone sequence value

  @level3 @at_at_identity @live_pg
  Scenario: IDENT-011 - Live @@IDENTITY prefers IDENTITY column over standalone sequence column
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_multi_col_at_identity
          @Note VARCHAR(50),
          @OutIdent INT OUTPUT
      AS
      BEGIN
          INSERT INTO _ident_suite.multi_seq_items (Note) VALUES (@Note);
          SET @OutIdent = @@IDENTITY;
      END;
      """
    When migrated from mssql to postgres
    Then live execution returns the generated IDENTITY column value

  @level2 @at_at_identity @live_pg
  Scenario: IDENT-012 - Live @@IDENTITY returns NULL in uninitialized fresh session
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE _ident_suite.sp_uninit_at_identity
          @OutIdent INT OUTPUT
      AS
      BEGIN
          SET @OutIdent = @@IDENTITY;
      END;
      """
    When migrated from mssql to postgres
    Then live execution on a fresh connection returns NULL cleanly

  @level4 @ident_current @live_pg
  Scenario: IDENT-013 - Live IDENT_CURRENT observes cross-session concurrent inserts
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution reflects concurrent session inserts via table-wide sequence lookup

  @level4 @ident_current @scope_identity @live_pg
  Scenario: IDENT-014 - Multiple identity sequences and cross-table IDENT_CURRENT in one procedure
    Given the MSSQL stored procedure:
      """sql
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
    When migrated from mssql to postgres
    Then live execution preserves distinct SCOPE_IDENTITY values and cross-session IDENT_CURRENT values
