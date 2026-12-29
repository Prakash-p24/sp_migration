@transactions @xml @tvp @tsql_specific
Feature: Extra MSSQL INSERT Scenarios - Transactions, Savepoints, XML, JSON, TVP, and Control Flow
  90 BDD scenarios (INS-316 to INS-405) expanding coverage across transactions, savepoints,
  TRY/CATCH, isolation levels, @@ERROR, XMLTABLE, OPENJSON, READONLY TVPs, and INSERT EXEC.

  @level3 @transactions
  Scenario: INS-316 - Transaction committing linked ImportBatches and ImportLogs INSERTs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_316 @BatchKey INT, @RegionCode VARCHAR(30) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'loader', @RegionCode); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'Batch loaded'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions
  Scenario: INS-317 - Explicit BEGIN TRAN COMMIT TRAN around Categories INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_317 @CatKey INT, @CatTitle VARCHAR(50) AS BEGIN BEGIN TRAN; INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (@CatKey, @CatTitle, 1); COMMIT TRAN; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-318 - Conditional ROLLBACK THROW when inserted invoice amount is invalid
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_318 @InvKey INT, @Amt DECIMAL(12,2) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvKey, 1, @Amt, 0.05, 0, '2025-04-01', 'INV-CHK'); IF @Amt <= 0 BEGIN ROLLBACK TRANSACTION; THROW 52001, 'Amount must be positive.', 1; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-319 - Conditional ROLLBACK with RETURN on negative quantity INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_319 @ItemKey INT, @QtyVal INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (@ItemKey, 101, 1, @QtyVal, 25.00); IF @QtyVal <= 0 BEGIN ROLLBACK TRANSACTION; RETURN; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-320 - INSERT SELECT checking @@ROWCOUNT 0 with ROLLBACK THROW
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_320 @DeptKey INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL; IF @@ROWCOUNT = 0 BEGIN ROLLBACK TRANSACTION; THROW 52002, 'No matching employees.', 1; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-321 - INSERT with RAISERROR severity 16 on duplicate TagID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_321 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN BEGIN TRANSACTION; IF EXISTS (SELECT 1 FROM dbo.Tags WHERE TagID = @TagKey) BEGIN ROLLBACK TRANSACTION; RAISERROR('Tag %d already exists', 16, 1, @TagKey); RETURN; END; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @nested
  Scenario: INS-322 - Two-level nested transaction committing Tags and EventSteps INSERTs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_322 @TagKey INT, @StepKey INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, 'OuterInsert'); BEGIN TRANSACTION; INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (@StepKey, 'InnerInsert'); COMMIT TRANSACTION; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @nested
  Scenario: INS-323 - Three-level nested transaction committing localized label hierarchy
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_323 @LblKey INT, @LocaleStr VARCHAR(10), @TextVal NVARCHAR(100) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@LblKey, @LocaleStr); BEGIN TRANSACTION; INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) VALUES (@LblKey, @LocaleStr, @TextVal); BEGIN TRANSACTION; INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (@LblKey, 'LBL_CREATED'); COMMIT TRANSACTION; COMMIT TRANSACTION; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @savepoints
  Scenario: INS-324 - SAVE TRANSACTION partial rollback preserving first Tag INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_324 @TagA INT, @TagB INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagA, 'KeptBeforeSp'); SAVE TRANSACTION sp_keep; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagB, 'RolledBack'); ROLLBACK TRANSACTION sp_keep; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @savepoints @conditional
  Scenario: INS-325 - Conditional SAVE TRANSACTION rollback controlled by BIT flag
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_325 @TagA INT, @TagB INT, @DiscardSecond BIT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagA, 'Primary'); SAVE TRANSACTION sp_opt; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagB, 'Optional'); IF @DiscardSecond = 1 BEGIN ROLLBACK TRANSACTION sp_opt; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @savepoints
  Scenario: INS-326 - Sibling multiple savepoints with repeated rollback around ImportLogs INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_326 @BatchKey INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'start'); SAVE TRANSACTION sp1; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'WARN', 'try1'); ROLLBACK TRANSACTION sp1; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'WARN', 'try2'); ROLLBACK TRANSACTION sp1; SAVE TRANSACTION sp2; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'done'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @savepoints @nested
  Scenario: INS-327 - Nested savepoints with mode-selected rollback before COMMIT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_327 @BatchKey INT, @ModeVal INT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'base'); SAVE TRANSACTION sp1; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 's1'); SAVE TRANSACTION sp2; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 's2'); IF @ModeVal = 2 ROLLBACK TRANSACTION sp2; IF @ModeVal = 1 ROLLBACK TRANSACTION sp1; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'end'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @savepoints @loops
  Scenario: INS-328 - Savepoint inside WHILE loop rolling back specific EventSteps iteration
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_328 AS BEGIN DECLARE @k INT = 1; BEGIN TRANSACTION; WHILE @k <= 4 BEGIN SAVE TRANSACTION sp_loop; INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (900 + @k, CONCAT('Step_', @k)); IF @k = 3 ROLLBACK TRANSACTION sp_loop; SET @k = @k + 1; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @xact_state
  Scenario: INS-329 - BEGIN TRY transaction INSERT with XACT_STATE rollback guard and THROW
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_329 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @trancount
  Scenario: INS-330 - BEGIN TRY multi-INSERT with @@TRANCOUNT rollback guard and THROW
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_330 @BatchKey INT, @RegionCode VARCHAR(30) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'sp_330', @RegionCode); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'Committed'); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @try_catch
  Scenario: INS-331 - BEGIN TRY INSERT recovering in CATCH with AuditEntries INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_331 @CatKey INT, @CatLabel VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (@CatKey, @CatLabel, 1); END TRY BEGIN CATCH INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (@CatKey, 'CATEGORY_ERR'); END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @diagnostics
  Scenario: INS-332 - BEGIN TRY CATCH logging ERROR_MESSAGE into CommentLogs without rethrow
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_332 @KeyID INT, @LabelText VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Tags (TagID, TagName) VALUES (@KeyID, @LabelText); END TRY BEGIN CATCH INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (@KeyID, 'CATCH', ERROR_MESSAGE()); END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @diagnostics
  Scenario: INS-333 - BEGIN TRY CATCH selecting diagnostics before XACT_STATE guard and THROW
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_333 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); IF @TagKey <= 0 THROW 52003, 'TagID must be positive.', 1; COMMIT TRANSACTION; END TRY BEGIN CATCH SELECT ERROR_NUMBER() AS ErrorNumber, ERROR_MESSAGE() AS ErrorMessage, ERROR_LINE() AS ErrorLine, XACT_STATE() AS TransactionState, @@TRANCOUNT AS TransactionCount; IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @nested
  Scenario: INS-334 - Nested two-level TRY CATCH wrapping atomic multi-table INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_334 @OrderKey INT, @NoteText VARCHAR(100) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ParentOrders (OrderCode) VALUES ('ORD-334'); BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) VALUES (@OrderKey + 9100, @OrderKey, @NoteText); COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @try_catch @nested
  Scenario: INS-335 - Three-level nested TRY CATCH with savepoint and INSERT validation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_335 @BatchKey INT, @ForceErr INT AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'l1', 'NA'); BEGIN TRY BEGIN TRANSACTION; SAVE TRANSACTION sp_l2; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'l2'); BEGIN TRY BEGIN TRANSACTION; IF @ForceErr = 1 THROW 52004, 'Forced level 3', 1; INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (@BatchKey, 'L3_OK'); COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @isolation
  Scenario: INS-336 - SET TRANSACTION ISOLATION LEVEL SERIALIZABLE before transactional INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_336 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN SET TRANSACTION ISOLATION LEVEL SERIALIZABLE; BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @isolation
  Scenario: INS-337 - SET TRANSACTION ISOLATION LEVEL SNAPSHOT before INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_337 @DeptKey INT AS BEGIN SET TRANSACTION ISOLATION LEVEL SNAPSHOT; BEGIN TRANSACTION; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @isolation
  Scenario: INS-338 - SET TRANSACTION ISOLATION LEVEL REPEATABLE READ around multi-INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_338 @BatchKey INT AS BEGIN SET TRANSACTION ISOLATION LEVEL REPEATABLE READ; BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'rr', 'EU'); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'RR'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @isolation
  Scenario: INS-339 - SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED around staging INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_339 @DeptKey INT AS BEGIN SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED; BEGIN TRANSACTION; INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees WHERE DepartmentID = @DeptKey GROUP BY DepartmentID; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @isolation
  Scenario: INS-340 - SET TRANSACTION ISOLATION LEVEL READ COMMITTED around INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_340 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN SET TRANSACTION ISOLATION LEVEL READ COMMITTED; BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @legacy_error
  Scenario: INS-341 - Legacy @@ERROR non-zero rollback guard around two dependent INSERTs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_341 @BatchKey INT, @RegionCode VARCHAR(30) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'err_guard', @RegionCode); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'Step 2'); IF @@ERROR <> 0 BEGIN ROLLBACK TRANSACTION; RETURN; END; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @legacy_error
  Scenario: INS-342 - Legacy @@ERROR equals 0 IF ELSE COMMIT ROLLBACK around INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_342 @CatKey INT, @CatLabel VARCHAR(50) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (@CatKey, @CatLabel, 1); IF @@ERROR = 0 COMMIT TRANSACTION; ELSE ROLLBACK TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions
  Scenario: INS-343 - SET XACT_ABORT ON wrapping sequential INSERT statements
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_343 @TagA INT, @TagB INT AS BEGIN SET NOCOUNT ON; SET XACT_ABORT ON; BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagA, 'AbortA'); INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagB, 'AbortB'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @output_clause @table_variable
  Scenario: INS-344 - Transaction INSERT with OUTPUT INSERTED captured into @TableVar and logged
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_344 @DeptKey INT AS BEGIN DECLARE @Inserted TABLE (EmpID INT, EmpName VARCHAR(100)); BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) OUTPUT INSERTED.EmployeeID, INSERTED.Name INTO @Inserted SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL; INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT EmpID, EmpName FROM @Inserted; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @temp_table
  Scenario: INS-345 - Transaction creating local #StageTags and flushing into dbo.Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_345 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN BEGIN TRANSACTION; CREATE TABLE #StageTags (TagID INT, TagName VARCHAR(50)); INSERT INTO #StageTags (TagID, TagName) VALUES (@TagKey, @TagLabel); INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM #StageTags; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @tsql_specific
  Scenario: INS-346 - XML nodes and value extracting DECIMAL and BIT fields into DataTypeSandbox
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_346 @Payload XML AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, FlagCol, Notes) SELECT x.n.value('@id', 'INT'), x.n.value('(amount)[1]', 'DECIMAL(12,2)'), x.n.value('(active)[1]', 'BIT'), x.n.value('(note)[1]', 'VARCHAR(100)') FROM @Payload.nodes('/rows/row') AS x(n); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @tsql_specific
  Scenario: INS-347 - XML nodes with WHERE predicate filtering attribute value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_347 @Payload XML, @MinID INT AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT x.n.value('@id', 'INT'), x.n.value('.', 'VARCHAR(50)') FROM @Payload.nodes('/tags/tag') AS x(n) WHERE x.n.value('@id', 'INT') >= @MinID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @tsql_specific
  Scenario: INS-348 - XML nodes deduplicating repeated .value() path expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_348 @Payload XML AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT x.n.value('@id', 'INT'), 'INFO', CONCAT('Tag:', CAST(x.n.value('@id', 'INT') AS VARCHAR(20))) FROM @Payload.nodes('/tags/tag') AS x(n); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @joins @tsql_specific
  Scenario: INS-349 - CROSS APPLY DataTypeSandbox XmlCol.nodes shredding rows into Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_349 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT d.RowID * 100 + x.n.value('@id', 'INT'), x.n.value('(label)[1]', 'NVARCHAR(50)') FROM dbo.DataTypeSandbox d CROSS APPLY d.XmlCol.nodes('/tags/tag') AS x(n) WHERE d.XmlCol IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @joins @tsql_specific
  Scenario: INS-350 - OUTER APPLY DataTypeSandbox XmlCol.nodes preserving unmatched parent rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_350 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT d.RowID, 'INFO', COALESCE(x.n.value('.', 'VARCHAR(50)'), 'NO_TAG') FROM dbo.DataTypeSandbox d OUTER APPLY d.XmlCol.nodes('/tags/tag') AS x(n); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @xml @tsql_specific
  Scenario: INS-351 - Scalar XML .value() expressions inside INSERT VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_351 @Payload XML AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (@Payload.value('(/tag/@id)[1]', 'INT'), @Payload.value('(/tag)[1]', 'VARCHAR(50)')); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @xml @tsql_specific
  Scenario: INS-352 - Scalar XML .value() extracted from table column inside INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_352 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT d.RowID, d.XmlCol.value('(/root/name)[1]', 'VARCHAR(50)') FROM dbo.DataTypeSandbox d WHERE d.XmlCol IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @tsql_specific
  Scenario: INS-353 - XML nodes with ORDER BY and DISTINCT into Categories
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_353 @Payload XML AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT DISTINCT x.n.value('@id', 'INT'), x.n.value('(name)[1]', 'VARCHAR(50)'), 1 FROM @Payload.nodes('/cats/cat') AS x(n) ORDER BY x.n.value('@id', 'INT'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @openxml @tsql_specific
  Scenario: INS-354 - OPENXML flags 1 attribute-centric without ColPattern
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_354 @XmlText NVARCHAR(MAX) AS BEGIN DECLARE @DocHandle INT; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENXML(@DocHandle, '/tags/tag', 1) WITH (TagID INT, TagName VARCHAR(50)); EXEC sp_xml_removedocument @DocHandle; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @openxml @tsql_specific
  Scenario: INS-355 - OPENXML flags 2 element-centric with explicit table alias
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_355 @XmlText NVARCHAR(MAX) AS BEGIN DECLARE @DocHandle INT; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText; INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT c.CategoryID, c.CategoryName, c.IsActive FROM OPENXML(@DocHandle, '/categories/category', 2) WITH (CategoryID INT, CategoryName VARCHAR(50), IsActive BIT) AS c; EXEC sp_xml_removedocument @DocHandle; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @openxml @tsql_specific
  Scenario: INS-356 - OPENXML with explicit nested XPath ColPatterns and WHERE filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_356 @XmlText NVARCHAR(MAX), @MinKey INT AS BEGIN DECLARE @DocHandle INT; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText; INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT AuditID, OrderID, ActionTaken FROM OPENXML(@DocHandle, '/events/event', 1) WITH (AuditID INT '@id', OrderID INT 'order/@id', ActionTaken VARCHAR(100) 'action/text()') WHERE OrderID >= @MinKey; EXEC sp_xml_removedocument @DocHandle; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @openxml @tsql_specific
  Scenario: INS-357 - OPENXML inside BEGIN TRY BEGIN CATCH transaction block
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_357 @XmlText NVARCHAR(MAX) AS BEGIN DECLARE @DocHandle INT; BEGIN TRY BEGIN TRANSACTION; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENXML(@DocHandle, '/tags/tag', 1) WITH (TagID INT '@id', TagName VARCHAR(50) '@name'); EXEC sp_xml_removedocument @DocHandle; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @openxml @tsql_specific
  Scenario: INS-358 - Multiple OPENXML calls sharing sequential document handle reuse
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_358 @XmlA NVARCHAR(MAX), @XmlB NVARCHAR(MAX) AS BEGIN DECLARE @DocHandle INT; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlA; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENXML(@DocHandle, '/tags/tag', 1) WITH (TagID INT '@id', TagName VARCHAR(50) '@name'); EXEC sp_xml_removedocument @DocHandle; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlB; INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT CatID, CatName, 1 FROM OPENXML(@DocHandle, '/cats/cat', 1) WITH (CatID INT '@id', CatName VARCHAR(50) '@name'); EXEC sp_xml_removedocument @DocHandle; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @tsql_specific
  Scenario: INS-359 - OPENJSON WITH schema inserting BillingInvoices rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_359 @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) SELECT InvID, CustID, Amt, 0.08, PaidFlag, '2025-05-01', RefCode FROM OPENJSON(@JsonDoc) WITH (InvID INT '$.invoiceId', CustID INT '$.customerId', Amt DECIMAL(12,2) '$.amount', PaidFlag BIT '$.isPaid', RefCode VARCHAR(40) '$.ref'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @tsql_specific
  Scenario: INS-360 - OPENJSON WITH schema filtered by WHERE predicate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_360 @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT CatID, CatName, ActiveFlag FROM OPENJSON(@JsonDoc) WITH (CatID INT '$.id', CatName VARCHAR(50) '$.name', ActiveFlag BIT '$.active') WHERE ActiveFlag = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @tsql_specific
  Scenario: INS-361 - OPENJSON WITH path targeting nested JSON array property
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_361 @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENJSON(@JsonDoc, '$.items') WITH (TagID INT '$.id', TagName VARCHAR(50) '$.label'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @tsql_specific
  Scenario: INS-362 - OPENJSON default key value columns inserting TenantSettings
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_362 @TenantKey INT, @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.TenantSettings (TenantID, SettingKey, SettingValue, IsSystem) SELECT @TenantKey, [key], value, 0 FROM OPENJSON(@JsonDoc); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @json @tsql_specific
  Scenario: INS-363 - JSON_VALUE and JSON_QUERY extraction inside INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_363 @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details) SELECT CAST(JSON_VALUE(@JsonDoc, '$.id') AS INT), JSON_VALUE(@JsonDoc, '$.event'), JSON_QUERY(@JsonDoc, '$.meta'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @json @tsql_specific
  Scenario: INS-364 - ISJSON validation guard gating OPENJSON INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_364 @JsonDoc NVARCHAR(MAX) AS BEGIN IF ISJSON(@JsonDoc) = 1 BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENJSON(@JsonDoc) WITH (TagID INT '$.id', TagName VARCHAR(50) '$.name'); END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @transactions @tsql_specific
  Scenario: INS-365 - Transaction wrapping OPENJSON WITH INSERT inside TRY CATCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_365 @JsonDoc NVARCHAR(MAX) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENJSON(@JsonDoc) WITH (TagID INT '$.id', TagName VARCHAR(50) '$.name'); COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tvp @tsql_specific
  Scenario: INS-366 - READONLY TVP parameter inserting filtered rows into Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_366 @Items dbo.TagInputType READONLY, @MinID INT AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT i.TagID, i.TagName FROM @Items AS i WHERE i.TagID >= @MinID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tvp @tsql_specific
  Scenario: INS-367 - READONLY TVP joined with existing dbo.Tags preventing duplicates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_367 @Items dbo.TagInputType READONLY AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT i.TagID, i.TagName FROM @Items AS i WHERE NOT EXISTS (SELECT 1 FROM dbo.Tags t WHERE t.TagID = i.TagID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tvp @tsql_specific
  Scenario: INS-368 - Two READONLY TVP parameters combined via UNION ALL into Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_368 @PrimaryItems dbo.TagInputType READONLY, @ExtraItems dbo.TagInputType READONLY AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT p.TagID, p.TagName FROM @PrimaryItems AS p UNION ALL SELECT e.TagID, e.TagName FROM @ExtraItems AS e; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tvp @transactions @tsql_specific
  Scenario: INS-369 - READONLY TVP INSERT inside TRY CATCH transaction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_369 @Items TagInputType READONLY AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM @Items; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tvp @tsql_specific
  Scenario: INS-370 - Inline CREATE TYPE AS TABLE READONLY TVP for Categories insert
    Given the MSSQL stored procedure:
      """sql
      CREATE TYPE dbo.CategoryInputType AS TABLE (CategoryID INT, CategoryName VARCHAR(50), IsActive BIT);
      CREATE PROCEDURE dbo.sp_ins_370 @Cats dbo.CategoryInputType READONLY AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT c.CategoryID, c.CategoryName, c.IsActive FROM @Cats AS c WHERE c.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @insert_exec @tsql_specific
  Scenario: INS-371 - INSERT EXEC parameterless procedure into ArchiveEmployees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_371 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) EXEC dbo.sp_get_active_staff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @insert_exec @tsql_specific
  Scenario: INS-372 - INSERT EXEC with positional parameters into Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_372 @DeptKey INT AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) EXEC dbo.sp_fetch_dept_tags @DeptKey; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @insert_exec @tsql_specific
  Scenario: INS-373 - INSERT EXEC with named parameters into ImportLogs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_373 @BatchKey INT, @Severity VARCHAR(20) AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) EXEC dbo.sp_fetch_batch_logs @BatchID = @BatchKey, @LogLevel = @Severity; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @insert_exec @transactions @tsql_specific
  Scenario: INS-374 - INSERT EXEC wrapped inside TRY CATCH transaction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_374 @MinSal DECIMAL(12,2) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) EXEC dbo.sp_get_high_earners @MinSalary = @MinSal; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @loops
  Scenario: INS-375 - WHILE loop with BREAK and CONTINUE inserting filtered EventSteps
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_375 @MaxN INT AS BEGIN DECLARE @idx INT = 0; WHILE @idx < @MaxN BEGIN SET @idx = @idx + 1; IF @idx = 2 CONTINUE; IF @idx > 5 BREAK; INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (800 + @idx, CONCAT('Step_', @idx)); END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-376 - Guard clause IF NULL parameter RETURN before INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_376 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN IF @TagKey IS NULL OR @TagLabel IS NULL RETURN; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel); END;
      """
    And runtime parameters {"TagKey": 930, "TagLabel": "ValidTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-377 - Compound assignment += accumulating total prior to BillingInvoices INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_377 @InvKey INT, @BaseAmt DECIMAL(12,2), @Fee DECIMAL(12,2) AS BEGIN DECLARE @Total DECIMAL(12,2) = @BaseAmt; SET @Total += @Fee; INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvKey, 1, @Total, 0.05, 0, '2025-05-05', 'COMPOUND'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @output_clause
  Scenario: INS-378 - INSERT VALUES with OUTPUT INSERTED captured into local @TableVar
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_378 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN DECLARE @Captured TABLE (TagID INT, TagName VARCHAR(50)); INSERT INTO dbo.Tags (TagID, TagName) OUTPUT INSERTED.TagID, INSERTED.TagName INTO @Captured VALUES (@TagKey, @TagLabel); INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT TagID, TagName FROM @Captured; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @temp_table
  Scenario: INS-379 - Two sequential #Temp tables staging join before ArchiveEmployees INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_379 AS BEGIN CREATE TABLE #EmpStage (EmployeeID INT, Name VARCHAR(100), DepartmentID INT, Salary DECIMAL(12,2)); CREATE TABLE #DeptStage (DepartmentID INT, DepartmentName VARCHAR(50)); INSERT INTO #EmpStage (EmployeeID, Name, DepartmentID, Salary) SELECT EmployeeID, Name, DepartmentID, Salary FROM dbo.Employees WHERE Name IS NOT NULL; INSERT INTO #DeptStage (DepartmentID, DepartmentName) SELECT DepartmentID, DepartmentName FROM dbo.Departments WHERE IsActive = 1; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary FROM #EmpStage e INNER JOIN #DeptStage d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_table
  Scenario: INS-380 - SELECT INTO #TempEmp followed by INSERT SELECT into ArchiveEmployees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_380 @MinSal DECIMAL(12,2) AS BEGIN SELECT EmployeeID, Name, Department, Salary INTO #TempEmp FROM dbo.Employees WHERE Salary >= @MinSal AND Name IS NOT NULL; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM #TempEmp; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-381 - INSERT into DataTypeSandbox with explicit BIT boolean 1 and 0 literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_381 @RowKey INT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, FlagCol, Notes) VALUES (@RowKey, 1, 'BitTrue'), (@RowKey + 1, 0, 'BitFalse'); END;
      """
    And runtime parameters {"RowKey": 810}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-382 - INSERT into DataTypeSandbox with DECIMAL NUMERIC MONEY precision
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_382 @RowKey INT, @MoneyAmt MONEY, @NumVal NUMERIC(10,3) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, MoneyCol, NumCol, DecCol) VALUES (@RowKey, @MoneyAmt, @NumVal, 1234.56); END;
      """
    And runtime parameters {"RowKey": 382, "MoneyAmt": 99.95, "NumVal": 12.345}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @uniqueidentifier
  Scenario: INS-383 - INSERT with NEWID() GUID parameter and UNIQUEIDENTIFIER literal
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_383 @RowKey INT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, GuidCol, Notes) VALUES (@RowKey, NEWID(), 'GeneratedGuid'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datatypes @crypto
  Scenario: INS-384 - INSERT with HASHBYTES SHA2_256 and SHA2_512 binary digests
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_384 @RowKey INT, @Secret VARCHAR(200) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, VarbinCol, Notes) VALUES (@RowKey, HASHBYTES('SHA2_256', @Secret), 'SHA256'), (@RowKey + 1, HASHBYTES('SHA2_512', @Secret), 'SHA512'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-385 - INSERT with TRY_CAST and TRY_CONVERT guarded input validation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_385 @RawID VARCHAR(20), @RawDate VARCHAR(30) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, IntCol, DateCol, Notes) VALUES (385, COALESCE(TRY_CAST(@RawID AS INT), 0), COALESCE(TRY_CONVERT(DATE, @RawDate), '2025-01-01'), 'TryParseSafe'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @sequences
  Scenario: INS-386 - INSERT using NEXT VALUE FOR sequence inside VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_386 @TagLabel VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (NEXT VALUE FOR dbo.SeqTagID, @TagLabel); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @sequences
  Scenario: INS-387 - INSERT SELECT using NEXT VALUE FOR OVER ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_387 @DeptKey INT AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT NEXT VALUE FOR dbo.SeqTagID OVER (ORDER BY EmployeeID ASC), Name FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity
  Scenario: INS-388 - INSERT capturing SCOPE_IDENTITY() and passing to child ImportLogs INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_388 @OrderCode VARCHAR(30) AS BEGIN DECLARE @NewParentID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @NewParentID = SCOPE_IDENTITY(); INSERT INTO dbo.ChildItems (ParentID, Sku, Qty) VALUES (@NewParentID, 'SKU-388', 2); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @identity
  Scenario: INS-389 - INSERT preserving trigger-aware @@IDENTITY into ImportLogs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_389 @OrderCode VARCHAR(30) AS BEGIN DECLARE @LastID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @LastID = @@IDENTITY; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@LastID, 'INFO', 'AtAtIdent'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @identity
  Scenario: INS-390 - INSERT logging cross-session IDENT_CURRENT for dbo.ParentOrders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_390 @OrderCode VARCHAR(30) AS BEGIN INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (IDENT_CURRENT('dbo.ParentOrders'), 'INFO', 'IdentCurrent'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity
  Scenario: INS-391 - Explicit identity column insert wrapped with SET IDENTITY_INSERT ON/OFF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_391 @ExplicitID INT, @OrderCode VARCHAR(30) AS BEGIN SET IDENTITY_INSERT dbo.ParentOrders ON; INSERT INTO dbo.ParentOrders (ParentID, OrderCode) VALUES (@ExplicitID, @OrderCode); SET IDENTITY_INSERT dbo.ParentOrders OFF; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_basic @multi_row
  Scenario: INS-392 - Multi-row VALUES constructor inserting five EventSteps
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_392 AS BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (951, 'Init'), (952, 'Load'), (953, 'Validate'), (954, 'Transform'), (955, 'Commit'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_basic @parameterized
  Scenario: INS-393 - Parameterized VALUES constructor with expressions into PricingTiers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_393 @TierCode VARCHAR(20), @BaseQty INT, @BasePrice DECIMAL(10,2) AS BEGIN INSERT INTO dbo.PricingTiers (TierCode, MinQty, UnitPrice, CreatedAt) VALUES (UPPER(@TierCode), @BaseQty * 2, ROUND(@BasePrice * 0.90, 2), '2025-05-01'); END;
      """
    And runtime parameters {"TierCode": "gold", "BaseQty": 5, "BasePrice": 100.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_basic
  Scenario: INS-394 - INSERT DEFAULT VALUES followed by second explicit row in JobTickets
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_394 @NoteText VARCHAR(100) AS BEGIN INSERT INTO dbo.JobTickets DEFAULT VALUES; INSERT INTO dbo.JobTickets (Status, Notes) VALUES ('QUEUED', @NoteText); END;
      """
    And runtime parameters {"NoteText": "QueuedBatch"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_basic @null_handling
  Scenario: INS-395 - INSERT VALUES with COALESCE NULLIF and ISNULL parameter defaults
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_395 @TicketKey INT, @TitleVal VARCHAR(100) = NULL, @TeamVal VARCHAR(50) = '' AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam, Notes) VALUES (@TicketKey, COALESCE(@TitleVal, 'Untitled'), 'MEDIUM', COALESCE(NULLIF(@TeamVal, ''), 'Triage'), ISNULL(@TitleVal, 'AutoCreated')); END;
      """
    And runtime parameters {"TicketKey": 960, "TitleVal": null, "TeamVal": ""}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @xml @tsql_specific
  Scenario: INS-396 - Nested CTE shredding XML nodes before INSERT INTO dbo.Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_396 @Payload XML AS BEGIN WITH XmlRows AS (SELECT x.n.value('@id', 'INT') AS TagID, x.n.value('.', 'VARCHAR(50)') AS TagName FROM @Payload.nodes('/tags/tag') AS x(n)) INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM XmlRows WHERE TagID > 0; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @json @tsql_specific
  Scenario: INS-397 - CTE over OPENJSON WITH schema inserting aggregated Tag counts
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_397 @JsonDoc NVARCHAR(MAX) AS BEGIN WITH Parsed AS (SELECT TagID, TagName FROM OPENJSON(@JsonDoc) WITH (TagID INT '$.id', TagName VARCHAR(50) '$.name')) INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT TagID, MAX(TagName), 1 FROM Parsed GROUP BY TagID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @table_variable
  Scenario: INS-398 - Table variable populated from SELECT and copied to Tags
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_398 AS BEGIN DECLARE @TagQueue TABLE (TagID INT, TagName VARCHAR(50)); INSERT INTO @TagQueue (TagID, TagName) SELECT DepartmentID, DepartmentName FROM dbo.Departments WHERE IsActive = 1; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM @TagQueue; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @parameterized
  Scenario: INS-399 - Transaction INSERT returning OUTPUT total rows count
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_399 @DeptKey INT, @InsertedRows INT OUTPUT AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL; SET @InsertedRows = @@ROWCOUNT; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @table_hints
  Scenario: INS-400 - INSERT SELECT with NOLOCK and UPDLOCK hints stripped cleanly
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_400 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WITH (NOLOCK) WHERE DepartmentID = 20 AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime_fn
  Scenario: INS-401 - INSERT with DATETIMEOFFSET SWITCHOFFSET and TODATETIMEOFFSET conversions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_401 @RowKey INT, @BaseDt DATETIME2 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DtOffCol, Notes) VALUES (@RowKey, SWITCHOFFSET(TODATETIMEOFFSET(@BaseDt, '+00:00'), '+05:30'), 'ISTConverted'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-402 - INSERT SELECT with STUFF FOR XML PATH STRING_AGG grouping by DepartmentID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_402 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT d.DepartmentID, 'INFO', STUFF((SELECT ', ' + e.Name FROM dbo.Employees e WHERE e.DepartmentID = d.DepartmentID AND e.Name IS NOT NULL ORDER BY e.EmployeeID FOR XML PATH(''), TYPE).value('.', 'NVARCHAR(MAX)'), 1, 2, '') FROM dbo.Departments d WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-403 - INSERT SELECT expanding CSV tag list via STRING_SPLIT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_403 @BatchKey INT, @CsvList VARCHAR(200) AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT @BatchKey, 'TAG', value FROM STRING_SPLIT(@CsvList, ','); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @temporal
  Scenario: INS-404 - INSERT INTO AuditEntries querying TemporalEmployees FOR SYSTEM_TIME AS OF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_404 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT EmployeeID, Name FROM dbo.TemporalEmployees FOR SYSTEM_TIME AS OF '2024-06-01 00:00:00'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @savepoints
  Scenario: INS-405 - Nested transaction inside TRY CATCH with savepoint and multiple tables INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_405 @BatchKey INT, @RollSecond BIT AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchKey, 'tx_405', 'APAC'); SAVE TRANSACTION BeforeLogs; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchKey, 'INFO', 'OptionalLog'); IF @RollSecond = 1 ROLLBACK TRANSACTION BeforeLogs; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
