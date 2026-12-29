@tsql_specific
Feature: Extra MSSQL INSERT Scenarios - Control Flow, Temp Objects, Transactions, Identity, and Combined DML

  @level2 @parameterized
  Scenario: INS-281 - Parameterized INSERT with default parameter value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_281 @TagID INT, @TagName VARCHAR(50) = 'DefaultTag' AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 910, "TagName": "ExplicitTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @insert_select
  Scenario: INS-282 - Parameterized INSERT SELECT filtering by department ID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_282 @DeptID INT, @MinSalary DECIMAL(10,2) AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptID AND Salary >= @MinSalary AND Name IS NOT NULL; END;
      """
    And runtime parameters {"DeptID": 10, "MinSalary": 60000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @parameterized @conditional
  Scenario: INS-283 - Parameterized INSERT returning row count via OUTPUT scalar parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_283 @DeptID INT, @InsertedCount INT OUTPUT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptID AND Name IS NOT NULL; SET @InsertedCount = (SELECT COUNT(*) FROM dbo.ArchiveEmployees); END;
      """
    And runtime parameters {"DeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @parameterized
  Scenario: INS-284 - Parameterized INSERT SELECT with OFFSET FETCH pagination
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_284 @Skip INT, @Take INT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL ORDER BY EmployeeID OFFSET @Skip ROWS FETCH NEXT @Take ROWS ONLY; END;
      """
    And runtime parameters {"Skip": 1, "Take": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-285 - Local variable arithmetic computed before INSERT VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_285 @BaseQty INT, @UnitPrice DECIMAL(10,2) AS BEGIN DECLARE @LineTotal DECIMAL(12,2); SET @LineTotal = @BaseQty * @UnitPrice; INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (9901, 101, 1, @BaseQty, @LineTotal); END;
      """
    And runtime parameters {"BaseQty": 3, "UnitPrice": 50.00}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @aggregation
  Scenario: INS-286 - Variable assignment from aggregate SELECT followed by audit INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_286 @DeptID INT AS BEGIN DECLARE @TotalPay DECIMAL(12,2); SELECT @TotalPay = SUM(Salary) FROM dbo.Employees WHERE DepartmentID = @DeptID; INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) VALUES (@DeptID, COALESCE(@TotalPay, 0)); END;
      """
    And runtime parameters {"DeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @constraints
  Scenario: INS-287 - IF NOT EXISTS idempotent duplicate guard before INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_287 @TagID INT, @TagName VARCHAR(50) AS BEGIN IF NOT EXISTS (SELECT 1 FROM dbo.Tags WHERE TagID = @TagID) INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 920, "TagName": "UniqueGuard"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-288 - IF ELSE conditional branching between two target tables
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_288 @IsCategory BIT, @ItemID INT, @ItemLabel VARCHAR(50) AS BEGIN IF @IsCategory = 1 INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (@ItemID, @ItemLabel, 1); ELSE INSERT INTO dbo.Tags (TagID, TagName) VALUES (@ItemID, @ItemLabel); END;
      """
    And runtime parameters {"IsCategory": 0, "ItemID": 921, "ItemLabel": "ElseBranchTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-289 - Nested IF branching classifying salary into Snapshot
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_289 @Salary DECIMAL(10,2) AS BEGIN DECLARE @Band VARCHAR(20); IF @Salary >= 80000 SET @Band = 'HIGH'; ELSE IF @Salary >= 50000 SET @Band = 'MID'; ELSE SET @Band = 'LOW'; INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) VALUES (900, 'Candidate', 'General', @Salary, @Band, 1); END;
      """
    And runtime parameters {"Salary": 65000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-290 - WHILE loop batch counter generating sequential EventSteps
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_290 @MaxSteps INT AS BEGIN DECLARE @idx INT = 1; WHILE @idx <= @MaxSteps BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (700 + @idx, 'Loop_' + CAST(@idx AS VARCHAR(10))); SET @idx = @idx + 1; END; END;
      """
    And runtime parameters {"MaxSteps": 4}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @conditional
  Scenario: INS-291 - WHILE loop with CONTINUE skipping even step indices
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_291 AS BEGIN DECLARE @i INT = 0; WHILE @i < 4 BEGIN SET @i = @i + 1; IF @i % 2 = 0 CONTINUE; INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (800 + @i, 'OddStep_' + CAST(@i AS VARCHAR(5))); END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects
  Scenario: INS-292 - Local temp table staging followed by filtered ArchiveEmployees INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_292 AS BEGIN CREATE TABLE #TempPool (EmployeeID INT, Name VARCHAR(100), Department VARCHAR(50), Salary DECIMAL(10,2)); INSERT INTO #TempPool (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM #TempPool WHERE Salary >= 70000 ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @temp_objects @dml_select
  Scenario: INS-293 - Local temp table staged inserted updated then queried via cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_293 AS BEGIN CREATE TABLE #AdjPayroll (DepartmentID INT, TotalSalary DECIMAL(12,2)); INSERT INTO #AdjPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID; UPDATE #AdjPayroll SET TotalSalary = TotalSalary * 1.10; INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, TotalSalary FROM #AdjPayroll ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects
  Scenario: INS-294 - Global temp table batch population and transfer
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_294 AS BEGIN CREATE TABLE ##GlobalCategories (CategoryID INT, CategoryName VARCHAR(50), IsActive BIT); INSERT INTO ##GlobalCategories (CategoryID, CategoryName, IsActive) VALUES (501, 'Cloud', 1), (502, 'Edge', 1); INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT CategoryID, CategoryName, IsActive FROM ##GlobalCategories; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects
  Scenario: INS-295 - Table variable aggregation feeding DeptPayroll INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_295 AS BEGIN DECLARE @PayVar TABLE (DepartmentID INT, Salary DECIMAL(10,2)); INSERT INTO @PayVar (DepartmentID, Salary) SELECT DepartmentID, Salary FROM dbo.Employees WHERE Status = 'Active'; INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM @PayVar GROUP BY DepartmentID ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @joins
  Scenario: INS-296 - Table variable joined with base table during INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_296 AS BEGIN DECLARE @TargetDepts TABLE (DepartmentID INT); INSERT INTO @TargetDepts (DepartmentID) VALUES (10), (30); INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN @TargetDepts t ON e.DepartmentID = t.DepartmentID WHERE e.Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @constraints
  Scenario: INS-297 - TRY CATCH capturing ERROR_NUMBER into audit table on PK conflict
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_297 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (@TagID, @TagName, 1); END TRY BEGIN CATCH DECLARE @Code INT = ERROR_NUMBER(); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@Code, 'ERROR', ERROR_MESSAGE()); END CATCH; END;
      """
    And runtime parameters {"TagID": 930, "TagName": "TryCatchCode"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions
  Scenario: INS-298 - Explicit transaction COMMIT with TRY CATCH TRANCOUNT rollback
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_298 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@TagID, 'ERROR', 'Tx rolled back'); END CATCH; END;
      """
    And runtime parameters {"TagID": 931, "TagName": "TxCommitGuard"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions
  Scenario: INS-299 - TRY CATCH audit logging followed by THROW rethrow
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_299 @BatchID INT AS BEGIN BEGIN TRY INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchID, 'sys', 'North'); END TRY BEGIN CATCH INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchID, 'FATAL', 'Batch error'); THROW; END CATCH; END;
      """
    And runtime parameters {"BatchID": 932}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions
  Scenario: INS-300 - SAVE TRANSACTION savepoint partial rollback around multi-step INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_300 AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (933, 'CommittedTag'); SAVE TRANSACTION before_bad; INSERT INTO dbo.Tags (TagID, TagName) VALUES (934, 'UndoneTag'); ROLLBACK TRANSACTION before_bad; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @multi_row
  Scenario: INS-301 - SET NOCOUNT ON with multi-row Categories INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_301 AS BEGIN SET NOCOUNT ON; INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (601, 'Retail', 1), (602, 'Wholesale', 1), (603, 'Direct', 0); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions
  Scenario: INS-302 - SET TRANSACTION ISOLATION LEVEL REPEATABLE READ around INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_302 @TagID INT, @TagName VARCHAR(50) AS BEGIN SET TRANSACTION ISOLATION LEVEL REPEATABLE READ; BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); COMMIT TRANSACTION; END;
      """
    And runtime parameters {"TagID": 935, "TagName": "RepeatableTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select
  Scenario: INS-303 - SET ROWCOUNT 2 capping INSERT SELECT volume
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_303 AS BEGIN SET ROWCOUNT 2; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL ORDER BY EmployeeID; SET ROWCOUNT 0; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge_case
  Scenario: INS-304 - INSERT into bracketed SQL keyword columns User Group Order
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_304 @UserName VARCHAR(50), @GrpName VARCHAR(50), @OrdNo INT AS BEGIN INSERT INTO dbo.SystemAccessLog ([User], [Group], [Order]) VALUES (@UserName, @GrpName, @OrdNo); END;
      """
    And runtime parameters {"UserName": "bob", "GrpName": "admins", "OrdNo": 5}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge_case
  Scenario: INS-305 - INSERT into hyphenated delimited identifier table and spaced columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_305 @FirstName VARCHAR(50), @Sal DECIMAL(10,2) AS BEGIN INSERT INTO dbo.[Staff-List] ([First Name], [Salary $]) VALUES (@FirstName, @Sal); END;
      """
    And runtime parameters {"FirstName": "Claire", "Sal": 72000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @constraints
  Scenario: INS-306 - INSERT using explicit DEFAULT keyword mixed with literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_306 @TicketID INT, @Title VARCHAR(100) AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam, Notes) VALUES (@TicketID, @Title, DEFAULT, DEFAULT, 'Auto-triaged'); END;
      """
    And runtime parameters {"TicketID": 401, "Title": "Disk Alert"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity
  Scenario: INS-307 - SCOPE_IDENTITY capture into child ChildItems INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_307 @OrderCode VARCHAR(30), @Sku VARCHAR(30) AS BEGIN DECLARE @ParentID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @ParentID = SCOPE_IDENTITY(); INSERT INTO dbo.ChildItems (ParentID, Sku, Qty) VALUES (@ParentID, @Sku, 5); END;
      """
    And runtime parameters {"OrderCode": "PAR-900", "Sku": "SKU-A1"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @sequences
  Scenario: INS-308 - Sequence NEXT VALUE FOR directly in INSERT VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_308 @TagName VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (NEXT VALUE FOR dbo.SeqTagID, @TagName); END;
      """
    And runtime parameters {"TagName": "SeqValTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @sequences @insert_select
  Scenario: INS-309 - Sequence NEXT VALUE FOR OVER ORDER BY inside INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_309 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT NEXT VALUE FOR dbo.SeqTagID OVER (ORDER BY DepartmentID), DepartmentName FROM dbo.Departments; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause
  Scenario: INS-310 - INSERT OUTPUT INSERTED returning virtual rows without INTO
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_310 @TagID INT, @TagName VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) OUTPUT INSERTED.TagID, INSERTED.TagName VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 940, "TagName": "OutputProj"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select
  Scenario: INS-311 - Multi-statement INSERT followed by UPDATE and verification SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_311 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL; UPDATE dbo.ArchiveEmployees SET Salary = Salary + 1000 WHERE Department = 'Engineering'; SELECT EmployeeID, Name, Salary FROM dbo.ArchiveEmployees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select
  Scenario: INS-312 - Multi-statement INSERT followed by DELETE and ordered SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_312 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL; DELETE FROM dbo.ArchiveEmployees WHERE Salary < 50000; SELECT EmployeeID, Name, Salary FROM dbo.ArchiveEmployees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @dml_select @constraints
  Scenario: INS-313 - INSERT SELECT excluding existing ArchiveEmployees then returning all rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_313 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE e.Name IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dbo.ArchiveEmployees a WHERE a.EmployeeID = e.EmployeeID); SELECT EmployeeID, Salary FROM dbo.ArchiveEmployees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @datatypes
  Scenario: INS-314 - INSERT with N-prefixed national Unicode string literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_314 AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) VALUES (950, N'ja-JP', N'Order Confirmed'), (951, N'fr-FR', N'Commande Confirmee'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @parameterized
  Scenario: INS-315 - Parameterized INSERT SELECT with computed bonus and verification cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_315 @BonusPct DECIMAL(5,2) AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary * (1 + @BonusPct) FROM dbo.Employees WHERE Status = 'Active' AND Name IS NOT NULL; SELECT EmployeeID, Name, Salary FROM dbo.ArchiveEmployees ORDER BY EmployeeID; END;
      """
    And runtime parameters {"BonusPct": 0.15}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
