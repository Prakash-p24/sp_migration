Feature: MSSQL INSERT Stored Procedures - CTEs, Subqueries, and Identity/Sequences
  BDD validation of INSERT with CTEs (INS-071 to INS-082), Subqueries (INS-083 to INS-094),
  and Identity/Generated Columns (INS-095 to INS-106).

  @level3 @cte @insert_select
  Scenario: INS-071 - INSERT using a single non-recursive CTE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_071 AS BEGIN WITH ActiveStaff AS (SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Status = 'Active') INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM ActiveStaff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @insert_select
  Scenario: INS-072 - INSERT using multiple sequential CTEs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_072 AS BEGIN WITH DeptAgg AS (SELECT DepartmentID, SUM(Salary) AS TotSal FROM dbo.Employees GROUP BY DepartmentID), HighDepts AS (SELECT DepartmentID, TotSal FROM DeptAgg WHERE TotSal >= 100000) INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, TotSal FROM HighDepts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @insert_select
  Scenario: INS-073 - INSERT using recursive CTE for org hierarchy
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_073 AS BEGIN WITH OrgTree AS (SELECT EmployeeID, Name, Department, Salary, 0 AS Lvl FROM dbo.Employees WHERE ManagerID IS NULL UNION ALL SELECT e.EmployeeID, e.Name, e.Department, e.Salary, t.Lvl + 1 FROM dbo.Employees e INNER JOIN OrgTree t ON e.ManagerID = t.EmployeeID) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary, 'LVL_' + CAST(Lvl AS VARCHAR(5)), Lvl FROM OrgTree; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized @insert_select
  Scenario: INS-074 - INSERT using recursive CTE for calendar date series
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_074 @StartDate DATE, @NumDays INT AS BEGIN WITH DaySeq AS (SELECT 0 AS OffsetVal, @StartDate AS DtVal UNION ALL SELECT OffsetVal + 1, DATEADD(DAY, OffsetVal + 1, @StartDate) FROM DaySeq WHERE OffsetVal + 1 < @NumDays) INSERT INTO dbo.Tags (TagID, TagName) SELECT OffsetVal + 1, CAST(DtVal AS VARCHAR(10)) FROM DaySeq; END;
      """
    And runtime parameters {"StartDate": "2025-01-01", "NumDays": 4}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @joins @insert_select
  Scenario: INS-075 - INSERT using CTE with multi-table JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_075 AS BEGIN WITH OrderStaff AS (SELECT o.OrderID, e.EmployeeID, e.Name, d.DepartmentName, o.TotalAmount FROM dbo.Orders o INNER JOIN dbo.Employees e ON o.EmployeeID = e.EmployeeID INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID) INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID, OrderID, Name + '@' + DepartmentName FROM OrderStaff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @aggregation @insert_select
  Scenario: INS-076 - INSERT using CTE with GROUP BY and HAVING aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_076 AS BEGIN WITH QualDepts AS (SELECT DepartmentID, SUM(Salary) AS SumSal FROM dbo.Employees GROUP BY DepartmentID HAVING COUNT(*) >= 2) INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SumSal FROM QualDepts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @filtering @parameterized @insert_select
  Scenario: INS-077 - INSERT using CTE with parameterized filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_077 @TargetDeptID INT AS BEGIN WITH FilteredEmp AS (SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @TargetDeptID AND Bonus IS NOT NULL) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM FilteredEmp; END;
      """
    And runtime parameters {"TargetDeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @window @insert_select
  Scenario: INS-078 - INSERT using CTE with window ranking top-N filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_078 AS BEGIN WITH RankedEmp AS (SELECT EmployeeID, Name, Department, Salary, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS Rnk FROM dbo.Employees) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary, 'TOP2', Rnk FROM RankedEmp WHERE Rnk <= 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @set_ops @insert_select
  Scenario: INS-079 - INSERT using CTE with UNION ALL set composition
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_079 AS BEGIN WITH CombinedStaff AS (SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION ALL SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM CombinedStaff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @output_clause
  Scenario: INS-080 - INSERT using CTE combined with OUTPUT INSERTED
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_080 AS BEGIN WITH HighPaid AS (SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary >= 80000) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) OUTPUT INSERTED.EmployeeID, INSERTED.Name SELECT EmployeeID, Name, Department, Salary FROM HighPaid; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @subqueries
  Scenario: INS-081 - CTE referenced inside INSERT VALUES scalar expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_081 AS BEGIN WITH MaxStats AS (SELECT COALESCE(MAX(StepOrder), 0) + 1 AS NextStep FROM dbo.EventSteps) INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES ((SELECT NextStep FROM MaxStats), 'PostCteStep'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @joins @insert_select
  Scenario: INS-082 - INSERT using CTE with LEFT JOIN anti-join check
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_082 AS BEGIN WITH ExistingArchive AS (SELECT EmployeeID FROM dbo.ArchiveEmployees) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e LEFT JOIN ExistingArchive ea ON e.EmployeeID = ea.EmployeeID WHERE ea.EmployeeID IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: INS-083 - Scalar subquery directly inside VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_083 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) VALUES (10, (SELECT SUM(Salary) FROM dbo.Employees WHERE DepartmentID = 10)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-084 - Derived table subquery in INSERT SELECT FROM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_084 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT sub.DepartmentID, sub.TotalPay FROM (SELECT DepartmentID, SUM(Salary) AS TotalPay FROM dbo.Employees GROUP BY DepartmentID) sub WHERE sub.TotalPay > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @subqueries @insert_select
  Scenario: INS-085 - Three-level nested subqueries in INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_085 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID IN (SELECT DepartmentID FROM dbo.Departments WHERE IsActive = 1 AND DepartmentID IN (SELECT DISTINCT DepartmentID FROM dbo.Employees WHERE Salary > (SELECT AVG(Salary) FROM dbo.Employees))); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-086 - Correlated subquery computing per-row lookup in SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_086 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT d.DepartmentID, COALESCE((SELECT SUM(e.Salary) FROM dbo.Employees e WHERE e.DepartmentID = d.DepartmentID), 0) FROM dbo.Departments d; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries @insert_select
  Scenario: INS-087 - INSERT SELECT guarded by WHERE EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_087 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE EXISTS (SELECT 1 FROM dbo.Orders o WHERE o.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries @insert_select
  Scenario: INS-088 - INSERT SELECT guarded by WHERE NOT EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_088 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE NOT EXISTS (SELECT 1 FROM dbo.DisciplinaryActions da WHERE da.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries @insert_select
  Scenario: INS-089 - INSERT SELECT filtering with WHERE IN subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_089 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID IN (SELECT DepartmentID FROM dbo.Departments WHERE Location = 'New York'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @null_handling @insert_select
  Scenario: INS-090 - INSERT SELECT filtering with NULL-safe WHERE NOT IN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_090 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID NOT IN (SELECT DepartmentID FROM dbo.Departments WHERE IsActive = 0 AND DepartmentID IS NOT NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @aggregation @insert_select
  Scenario: INS-091 - INSERT SELECT comparing against scalar aggregate subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_091 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > (SELECT AVG(Salary) FROM dbo.Employees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @joins @insert_select
  Scenario: INS-092 - Subquery joining multiple tables feeding INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_092 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT sub.OrderID, sub.OrderID, sub.CustomerName + ':' + sub.Name FROM (SELECT o.OrderID, c.CustomerName, e.Name FROM dbo.Orders o INNER JOIN dbo.Customers c ON o.CustomerID = c.CustomerID INNER JOIN dbo.Employees e ON o.EmployeeID = e.EmployeeID) sub; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @tsql_specific @insert_select
  Scenario: INS-093 - Quantified ANY SOME ALL subquery in INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_093 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > SOME (SELECT Salary FROM dbo.PartTimeEmployees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @select_into
  Scenario: INS-094 - Staging SELECT INTO followed by INSERT SELECT with subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_094 AS BEGIN SELECT EmployeeID, Name, Department, Salary INTO dbo.StageHighSalary FROM dbo.Employees WHERE Salary >= 75000; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.StageHighSalary WHERE Department IN (SELECT DepartmentName FROM dbo.Departments WHERE IsActive = 1); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @identity
  Scenario: INS-095 - INSERT omitting IDENTITY column for auto-generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_095 @ItemName VARCHAR(50), @Qty INT, @UnitPrice DECIMAL(10,2) AS BEGIN INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal) VALUES (@ItemName, @Qty, @UnitPrice, @Qty * @UnitPrice); END;
      """
    And runtime parameters {"ItemName": "WidgetA", "Qty": 3, "UnitPrice": 15.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @tsql_specific
  Scenario: INS-096 - Explicit identity value via SET IDENTITY_INSERT ON and OFF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_096 AS BEGIN SET IDENTITY_INSERT dbo.IdentityItems ON; INSERT INTO dbo.IdentityItems (ItemID, ItemName, Qty, UnitPrice, TotalVal) VALUES (999, 'ManualSeed', 1, 50.00, 50.00); SET IDENTITY_INSERT dbo.IdentityItems OFF; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @parameterized
  Scenario: INS-097 - Capturing SCOPE_IDENTITY into local and OUTPUT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_097 @OrderCode VARCHAR(30), @NewID INT OUTPUT AS BEGIN DECLARE @GeneratedID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @GeneratedID = SCOPE_IDENTITY(); SET @NewID = @GeneratedID; END;
      """
    And runtime parameters {"OrderCode": "ORD-NEW-1"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @tsql_specific
  Scenario: INS-098 - Reading global @@IDENTITY after INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_098 @OrderCode VARCHAR(30) AS BEGIN DECLARE @LastIdent INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @LastIdent = @@IDENTITY; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@LastIdent, 'INFO', 'Created ParentOrder'); END;
      """
    And runtime parameters {"OrderCode": "ORD-TRG-2"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @tsql_specific
  Scenario: INS-099 - Reading IDENT_CURRENT before and after INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_099 @ItemName VARCHAR(50) AS BEGIN DECLARE @CurrentIdent INT; INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal) VALUES (@ItemName, 2, 10.00, 20.00); SET @CurrentIdent = IDENT_CURRENT('dbo.IdentityItems'); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@CurrentIdent, 'INFO', 'IDENT_CURRENT logged'); END;
      """
    And runtime parameters {"ItemName": "Bolt"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @tsql_specific
  Scenario: INS-100 - INSERT using NEXT VALUE FOR sequence in VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_100 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (NEXT VALUE FOR dbo.SeqTagID, 'SeqTag'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @identity @tsql_specific @window
  Scenario: INS-101 - Sequence NEXT VALUE FOR OVER ORDER BY in INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_101 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT NEXT VALUE FOR dbo.SeqTagID OVER (ORDER BY EmployeeID), Name FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity
  Scenario: INS-102 - INSERT omitting computed column on target table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_102 @ItemName VARCHAR(50), @Qty INT, @UnitPrice DECIMAL(10,2) AS BEGIN INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice) VALUES (@ItemName, @Qty, @UnitPrice); END;
      """
    And runtime parameters {"ItemName": "ComputedWidget", "Qty": 4, "UnitPrice": 25.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @output_clause
  Scenario: INS-103 - Identity retrieval via OUTPUT INSERTED ItemID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_103 @OrderCode VARCHAR(30) AS BEGIN INSERT INTO dbo.ParentOrders (OrderCode) OUTPUT INSERTED.ParentID, INSERTED.OrderCode VALUES (@OrderCode); END;
      """
    And runtime parameters {"OrderCode": "OUT-ID-1"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity @output_clause @temp_objects
  Scenario: INS-104 - Multi-row identity retrieval via OUTPUT INSERTED into table variable
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_104 AS BEGIN DECLARE @CreatedIDs TABLE (NewItemID INT); INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal) OUTPUT INSERTED.ItemID INTO @CreatedIDs VALUES ('ItemOne', 1, 10.00, 10.00), ('ItemTwo', 2, 20.00, 40.00); SELECT NewItemID FROM @CreatedIDs ORDER BY NewItemID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @identity
  Scenario: INS-105 - Master-detail parent-child INSERT passing SCOPE_IDENTITY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_105 @OrderCode VARCHAR(30), @Sku VARCHAR(20), @Qty INT AS BEGIN DECLARE @ParentID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @ParentID = SCOPE_IDENTITY(); INSERT INTO dbo.ChildItems (ParentID, Sku, Qty) VALUES (@ParentID, @Sku, @Qty); END;
      """
    And runtime parameters {"OrderCode": "PO-900", "Sku": "SKU-X1", "Qty": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @identity @transactions @tsql_specific
  Scenario: INS-106 - SET IDENTITY_INSERT ON safely restored in TRY CATCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_106 @ItemID INT, @ItemName VARCHAR(50) AS BEGIN BEGIN TRY SET IDENTITY_INSERT dbo.IdentityItems ON; INSERT INTO dbo.IdentityItems (ItemID, ItemName, Qty, UnitPrice, TotalVal) VALUES (@ItemID, @ItemName, 1, 5.00, 5.00); SET IDENTITY_INSERT dbo.IdentityItems OFF; END TRY BEGIN CATCH SET IDENTITY_INSERT dbo.IdentityItems OFF; THROW; END CATCH; END;
      """
    And runtime parameters {"ItemID": 1050, "ItemName": "GuardedItem"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
