@insert_select
Feature: Extra MSSQL INSERT Scenarios - CTEs, Joins, Windows, Aggregates, Set Ops, Functions, and Edge Cases
  95 BDD scenarios (INS-406 to INS-500) bringing total INSERT scenarios to 500 across diverse SQL patterns.

  @level2 @joins @insert_select
  Scenario: INS-406 - INSERT SELECT INNER JOIN Orders and Customers filtering paid orders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_406 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT o.OrderID + 5100, o.OrderID, c.CustomerName + ':' + o.Status FROM dbo.Orders o INNER JOIN dbo.Customers c ON o.CustomerID = c.CustomerID WHERE o.TotalAmount >= 100 ORDER BY o.OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @null_handling @insert_select
  Scenario: INS-407 - INSERT SELECT LEFT JOIN Customers and Orders counting order activity
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_407 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT c.CustomerID + 5200, COALESCE(c.Region, 'NA'), c.CustomerName + ' orders=' + CAST(COUNT(o.OrderID) AS VARCHAR(10)) FROM dbo.Customers c LEFT JOIN dbo.Orders o ON c.CustomerID = o.CustomerID GROUP BY c.CustomerID, c.Region, c.CustomerName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-408 - INSERT SELECT RIGHT JOIN capturing departments without employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_408 AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT d.DepartmentID + 500, d.DepartmentName, d.IsActive FROM dbo.Employees e RIGHT JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE e.EmployeeID IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-409 - INSERT SELECT FULL OUTER JOIN matching TableA and TableB keys
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_409 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT COALESCE(a.ID, b.ID + 1000), COALESCE(a.PrimaryRef, b.RefID) FROM dbo.TableA a FULL OUTER JOIN dbo.TableB b ON a.ID = b.ID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @insert_select
  Scenario: INS-410 - INSERT SELECT CROSS JOIN Regions and Categories matrix
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_410 AS BEGIN INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) SELECT (w.WarehouseID * 1000) + d.DepartmentID, d.DepartmentName, w.City FROM dbo.Warehouses w CROSS JOIN dbo.Departments d WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-411 - INSERT SELECT 4-way JOIN across OrderItems Orders Products and Customers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_411 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT oi.OrderItemID, o.OrderID, CONCAT(c.CustomerName, '|', p.ProductName, '|', CAST(oi.Quantity AS VARCHAR(10))) FROM dbo.OrderItems oi INNER JOIN dbo.Orders o ON oi.OrderID = o.OrderID INNER JOIN dbo.Products p ON oi.ProductID = p.ProductID INNER JOIN dbo.Customers c ON o.CustomerID = c.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-412 - INSERT SELECT self-join comparing employee salary against manager
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_412 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN dbo.Employees m ON e.ManagerID = m.EmployeeID WHERE e.Salary >= m.Salary * 0.8 AND e.Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @joins @tsql_specific @insert_select
  Scenario: INS-413 - INSERT SELECT using CROSS APPLY finding highest customer order
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_413 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT c.CustomerID + 6100, topOrd.OrderID, CONCAT(c.CustomerName, ':', CAST(topOrd.TotalAmount AS VARCHAR(20))) FROM dbo.Customers c CROSS APPLY (SELECT TOP 1 o.OrderID, o.TotalAmount FROM dbo.Orders o WHERE o.CustomerID = c.CustomerID ORDER BY o.TotalAmount DESC) topOrd; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @joins @tsql_specific @insert_select
  Scenario: INS-414 - INSERT SELECT using OUTER APPLY keeping customers without orders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_414 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT c.CustomerID + 6200, COALESCE(latest.OrderID, 0), c.CustomerName FROM dbo.Customers c OUTER APPLY (SELECT TOP 1 o.OrderID FROM dbo.Orders o WHERE o.CustomerID = c.CustomerID ORDER BY o.OrderDate DESC) latest; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte @insert_select
  Scenario: INS-415 - INSERT SELECT with single CTE filtering active high-price products
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_415 AS BEGIN WITH PremiumProducts AS (SELECT ProductID, ProductName, Price FROM dbo.Products WHERE Price >= 50) INSERT INTO dbo.Tags (TagID, TagName) SELECT ProductID, ProductName FROM PremiumProducts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @insert_select
  Scenario: INS-416 - INSERT SELECT with chained two CTEs computing department ratios
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_416 AS BEGIN WITH DeptStats AS (SELECT DepartmentID, AVG(Salary) AS AvgSal FROM dbo.Employees GROUP BY DepartmentID), AboveAvg AS (SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN DeptStats d ON e.DepartmentID = d.DepartmentID WHERE e.Salary > d.AvgSal AND e.Name IS NOT NULL) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM AboveAvg; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @insert_select
  Scenario: INS-417 - INSERT SELECT with recursive CTE generating EventSteps sequence
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_417 @MaxDepth INT AS BEGIN WITH SeqCTE AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM SeqCTE WHERE n < @MaxDepth) INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT 1000 + n, CONCAT('Rec_', n) FROM SeqCTE; END;
      """
    And runtime parameters {"MaxDepth": 5}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @insert_select
  Scenario: INS-418 - INSERT SELECT recursive CTE with MAXRECURSION hint
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_418 AS BEGIN WITH NumGen AS (SELECT 1 AS idx UNION ALL SELECT n.idx + 1 FROM NumGen n WHERE n.idx < 4) INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT 1100 + idx, CONCAT('MaxRec_', idx) FROM NumGen OPTION (MAXRECURSION 10); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @insert_select
  Scenario: INS-419 - INSERT SELECT recursive BillOfMaterials traversal into AuditEntries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_419 @RootPart INT AS BEGIN WITH BomTree AS (SELECT PartID, SubPartID, Quantity FROM dbo.BillOfMaterials WHERE PartID = @RootPart UNION ALL SELECT b.PartID, b.SubPartID, b.Quantity FROM dbo.BillOfMaterials b INNER JOIN BomTree bt ON b.PartID = bt.SubPartID) INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT SubPartID, 'BOM_NODE', Quantity FROM BomTree; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @insert_select
  Scenario: INS-420 - INSERT SELECT with three CTEs joining Orders Sales and Customers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_420 AS BEGIN WITH ActiveCust AS (SELECT CustomerID, CustomerName FROM dbo.Customers WHERE TotalSpent > 0), PaidOrders AS (SELECT OrderID, CustomerID, TotalAmount FROM dbo.Orders WHERE TotalAmount > 50), SalesLines AS (SELECT OrderID, SUM(Amount) AS LineTotal FROM dbo.Sales GROUP BY OrderID) INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT p.OrderID + 7000, p.OrderID, CONCAT(c.CustomerName, '=', CAST(COALESCE(s.LineTotal, p.TotalAmount) AS VARCHAR(20))) FROM PaidOrders p INNER JOIN ActiveCust c ON p.CustomerID = c.CustomerID LEFT JOIN SalesLines s ON p.OrderID = s.OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-421 - INSERT SELECT with ROW_NUMBER partitioning by DepartmentID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_421 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, Salary, 'RN', ROW_NUMBER() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC, EmployeeID ASC) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-422 - INSERT SELECT with RANK and DENSE_RANK in CTE filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_422 AS BEGIN WITH Ranked AS (SELECT EmployeeID, Name, Department, Salary, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS Drk FROM dbo.Employees WHERE Name IS NOT NULL) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary, 'TOP_DRK', Drk FROM Ranked WHERE Drk <= 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-423 - INSERT SELECT with NTILE quartile bucketing
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_423 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, Salary, 'QUARTILE', NTILE(4) OVER (ORDER BY Salary DESC) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-424 - INSERT SELECT with LAG comparing consecutive salary delta
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_424 AS BEGIN WITH PrevSal AS (SELECT EmployeeID, Name, Department, Salary, LAG(Salary, 1, 0) OVER (PARTITION BY DepartmentID ORDER BY EmployeeID) AS PriorSalary FROM dbo.Employees WHERE Name IS NOT NULL) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary - PriorSalary, 'LAG_DELTA', 1 FROM PrevSal; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-425 - INSERT SELECT with LEAD peeking next order amount
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_425 AS BEGIN WITH NextOrd AS (SELECT OrderID, COALESCE(LEAD(TotalAmount) OVER (PARTITION BY CustomerID ORDER BY OrderDate), 0) AS NextAmt FROM dbo.Orders) INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID + 7100, OrderID, CONCAT('Next:', CAST(NextAmt AS VARCHAR(20))) FROM NextOrd; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-426 - INSERT SELECT with FIRST_VALUE and LAST_VALUE frame bounds
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_426 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT EmployeeID + 7200, Department, CONCAT(FIRST_VALUE(Name) OVER (PARTITION BY DepartmentID ORDER BY Salary DESC), '->', LAST_VALUE(Name) OVER (PARTITION BY DepartmentID ORDER BY Salary DESC ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-427 - INSERT SELECT with running SUM OVER ROWS UNBOUNDED PRECEDING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_427 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, SUM(Salary) OVER (PARTITION BY DepartmentID ORDER BY EmployeeID ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW), 'RUN_SUM', 1 FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-428 - INSERT SELECT with window AVG MIN MAX across Sales categories
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_428 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT SaleID, Category, CONCAT('Min=', CAST(MIN(Amount) OVER (PARTITION BY Category) AS VARCHAR(20)), ';Max=', CAST(MAX(Amount) OVER (PARTITION BY Category) AS VARCHAR(20))) FROM dbo.Sales; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation @insert_select
  Scenario: INS-429 - INSERT SELECT GROUP BY with HAVING minimum payroll sum
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_429 @MinTotal DECIMAL(12,2) AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees WHERE DepartmentID IS NOT NULL GROUP BY DepartmentID HAVING SUM(Salary) >= @MinTotal; END;
      """
    And runtime parameters {"MinTotal": 50000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @insert_select
  Scenario: INS-430 - INSERT SELECT GROUP BY using COUNT(DISTINCT CustomerID)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_430 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT EmployeeID + 7300, 'UNIQUE_CUST', COUNT(DISTINCT CustomerID) FROM dbo.Orders WHERE EmployeeID IS NOT NULL GROUP BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @string_fn @insert_select
  Scenario: INS-431 - INSERT SELECT using STRING_AGG ordering employee names per department
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_431 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT DepartmentID + 7400, 'DEPT_ROSTER', STRING_AGG(Name, ', ') WITHIN GROUP (ORDER BY EmployeeID ASC) FROM dbo.Employees WHERE DepartmentID IS NOT NULL AND Name IS NOT NULL GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation @tsql_specific @insert_select
  Scenario: INS-432 - INSERT SELECT with GROUP BY ROLLUP subtotals into DeptPayroll
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_432 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT COALESCE(DepartmentID, 0), SUM(Salary) FROM dbo.Employees GROUP BY ROLLUP (DepartmentID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation @tsql_specific @insert_select
  Scenario: INS-433 - INSERT SELECT with GROUP BY CUBE combinations into AuditEntries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_433 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT ROW_NUMBER() OVER (ORDER BY COALESCE(Region, 'ALL'), COALESCE(Category, 'ALL')), CONCAT(COALESCE(Region, 'ALL'), ':', COALESCE(Category, 'ALL')), COUNT(*) FROM dbo.Sales GROUP BY CUBE (Region, Category); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation @tsql_specific @insert_select
  Scenario: INS-434 - INSERT SELECT with GROUPING SETS and GROUPING indicator
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_434 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT COALESCE(DepartmentID, 999), CASE WHEN GROUPING(DepartmentID) = 1 THEN 'GRAND' ELSE 'DEPT' END, CAST(SUM(Salary) AS VARCHAR(30)) FROM dbo.Employees GROUP BY GROUPING SETS ((DepartmentID), ()); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @set_ops @insert_select
  Scenario: INS-435 - INSERT SELECT combining FullTime and PartTime employees via UNION deduplication
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_435 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @set_ops @insert_select
  Scenario: INS-436 - INSERT SELECT preserving duplicates via UNION ALL with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_436 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT DepartmentID, DepartmentName FROM dbo.Departments UNION ALL SELECT CategoryID + 100, CategoryName FROM dbo.Categories ORDER BY 1 ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @set_ops @insert_select
  Scenario: INS-437 - INSERT SELECT using INTERSECT to find shared cities across Warehouses and TargetMarkets
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_437 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT ROW_NUMBER() OVER (ORDER BY City), City FROM (SELECT City FROM dbo.Warehouses INTERSECT SELECT City FROM dbo.TargetMarkets) AS SharedCities; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @set_ops @insert_select
  Scenario: INS-438 - INSERT SELECT using EXCEPT to exclude blacklisted cities
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_438 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT ROW_NUMBER() OVER (ORDER BY City), City FROM (SELECT City FROM dbo.TargetMarkets EXCEPT SELECT City FROM dbo.BlacklistedCities) AS AllowedCities; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-439 - INSERT SELECT with correlated EXISTS filter across Orders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_439 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE e.Name IS NOT NULL AND EXISTS (SELECT 1 FROM dbo.Orders o WHERE o.EmployeeID = e.EmployeeID AND o.TotalAmount >= 100); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-440 - INSERT SELECT with NOT EXISTS anti-join excluding archived employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_440 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE e.Name IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dbo.ArchiveEmployees a WHERE a.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-441 - INSERT SELECT filtering with scalar subquery MAX comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_441 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary >= (SELECT AVG(Salary) FROM dbo.Employees) AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-442 - INSERT SELECT filtering with IN subquery on active Departments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_442 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID IN (SELECT DepartmentID FROM dbo.Departments WHERE IsActive = 1) AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-443 - INSERT SELECT filtering with NOT IN excluding Defaulters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_443 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT CustomerID, CustomerName FROM dbo.Customers WHERE CustomerID NOT IN (SELECT CustomerID FROM dbo.Defaulters WHERE CustomerID IS NOT NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-444 - INSERT SELECT filtering with ALL comparison across department salaries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_444 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > ALL (SELECT Salary FROM dbo.Employees WHERE DepartmentID = 30 AND Salary IS NOT NULL) AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-445 - INSERT SELECT filtering with ANY comparison across Sales amounts
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_445 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID + 7500, OrderID, OrderNumber FROM dbo.Orders WHERE TotalAmount > ANY (SELECT Amount FROM dbo.Sales WHERE Amount IS NOT NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @insert_select
  Scenario: INS-446 - INSERT SELECT with TOP (N) ordering by Salary DESC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_446 @LimitN INT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP (@LimitN) EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL ORDER BY Salary DESC, EmployeeID ASC; END;
      """
    And runtime parameters {"LimitN": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @pagination @tsql_specific @insert_select
  Scenario: INS-447 - INSERT SELECT with TOP 3 WITH TIES ordered by Salary DESC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_447 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP 3 WITH TIES EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Name IS NOT NULL ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @insert_select
  Scenario: INS-448 - INSERT SELECT with parameterized OFFSET FETCH pagination
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_448 @OffsetRows INT, @FetchRows INT AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT EmployeeID, Name FROM dbo.Employees WHERE Name IS NOT NULL ORDER BY EmployeeID ASC OFFSET @OffsetRows ROWS FETCH NEXT @FetchRows ROWS ONLY; END;
      """
    And runtime parameters {"OffsetRows": 1, "FetchRows": 2}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @projection @insert_select
  Scenario: INS-449 - INSERT SELECT with DISTINCT department and location pairs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_449 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT DISTINCT DepartmentID, DepartmentName FROM dbo.Departments WHERE IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @filtering @insert_select
  Scenario: INS-450 - INSERT SELECT with BETWEEN LIKE and IN predicates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_450 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary BETWEEN 40000 AND 120000 AND Name LIKE 'A%' AND DepartmentID IN (10, 20, 30); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-451 - INSERT VALUES using UPPER LOWER TRIM and SUBSTRING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_451 @TagKey INT, @RawText VARCHAR(50) AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (@TagKey, UPPER(TRIM(@RawText)), CONCAT(LOWER(TRIM(@RawText)), ':', SUBSTRING(TRIM(@RawText), 1, 3))); END;
      """
    And runtime parameters {"TagKey": 451, "RawText": "  Alpha  "}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-452 - INSERT SELECT using LEFT RIGHT and SUBSTRING slicing
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_452 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT CustomerID + 4520, LEFT(UPPER(CustomerName), 4), CONCAT(SUBSTRING(CustomerName, 1, 5), '_', RIGHT(Country, 2)) FROM dbo.Customers WHERE CustomerName IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-453 - INSERT SELECT using LTRIM RTRIM and REPLACE sanitization
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_453 AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) SELECT SupplierID + 4530, 'en-US', REPLACE(LTRIM(RTRIM(SupplierName)), ' ', '_') FROM dbo.Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-454 - INSERT SELECT using 2-arg and 3-arg CHARINDEX search
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_454 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT EmployeeID, 'INFO', CONCAT('at=', CAST(CHARINDEX('@', Email) AS VARCHAR(10)), ',dot=', CAST(CHARINDEX('.', Email, 1) AS VARCHAR(10))) FROM dbo.Employees WHERE Email IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-455 - INSERT SELECT using PATINDEX pattern matching on Email
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_455 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT EmployeeID + 4550, Name, PATINDEX('%@%', Email) FROM dbo.Employees WHERE Email IS NOT NULL AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-456 - INSERT VALUES using STUFF and REPLICATE padding
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_456 @EntryKey INT, @CodeStr VARCHAR(20) AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details) VALUES (@EntryKey, STUFF(@CodeStr, 1, 2, 'XX'), CONCAT(REPLICATE('*', 4), @CodeStr)); END;
      """
    And runtime parameters {"EntryKey": 456, "CodeStr": "ABCD"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-457 - INSERT SELECT using CONCAT_WS delimited assembly
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_457 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT CustomerID + 4570, 'WS', CONCAT_WS(' | ', CustomerName, City, Country) FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-458 - INSERT VALUES using LEN CHARINDEX LEFT and LOWER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_458 @RowKey INT, @SampleStr VARCHAR(30) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, IntCol, SmallCol, Notes) VALUES (@RowKey, LEN(@SampleStr), CHARINDEX('p', @SampleStr), CONCAT(LEFT(@SampleStr, 2), ':', LOWER(@SampleStr))); END;
      """
    And runtime parameters {"RowKey": 458, "SampleStr": "Alpha"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: INS-459 - INSERT VALUES using GETDATE GETUTCDATE SYSDATETIME and SYSUTCDATETIME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_459 @RowKey INT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DtCol, Dt2Col, Notes) VALUES (@RowKey, GETDATE(), SYSDATETIME(), CONCAT(CAST(GETUTCDATE() AS VARCHAR(30)), '|', CAST(SYSUTCDATETIME() AS VARCHAR(30)))); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime_fn @tsql_specific
  Scenario: INS-460 - INSERT VALUES using DATEADD MONTH DAY and EOMONTH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_460 @InvKey INT, @StartDt DATE AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvKey, 1, 500.00, 0.05, 0, DATEADD(MONTH, 1, @StartDt), CAST(EOMONTH(@StartDt) AS VARCHAR(20))); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime_fn @tsql_specific
  Scenario: INS-461 - INSERT SELECT using DATEDIFF YEAR MONTH DAY on Employees HireDate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_461 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT EmployeeID + 4610, CONCAT('Y', CAST(YEAR(HireDate) AS VARCHAR(4)), '-M', CAST(MONTH(HireDate) AS VARCHAR(2))), DATEDIFF(DAY, HireDate, '2025-01-01') FROM dbo.Employees WHERE HireDate IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime_fn @tsql_specific
  Scenario: INS-462 - INSERT VALUES using DATEPART DATENAME DATEFROMPARTS and TIMEFROMPARTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_462 @RowKey INT, @Yr INT, @Mo INT, @Dy INT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DateCol, TimeCol, Notes) VALUES (@RowKey, DATEFROMPARTS(@Yr, @Mo, @Dy), TIMEFROMPARTS(14, 30, 15, 0, 0), CONCAT(DATENAME(MONTH, DATEFROMPARTS(@Yr, @Mo, @Dy)), '-', CAST(DATEPART(QUARTER, DATEFROMPARTS(@Yr, @Mo, @Dy)) AS VARCHAR(4)))); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datetime_fn @tsql_specific
  Scenario: INS-463 - INSERT VALUES using FORMAT date and currency patterns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_463 @RowKey INT, @Dt DATE, @Amt DECIMAL(12,2) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, VarcharCol, Notes) VALUES (@RowKey, FORMAT(@Dt, 'yyyy-MM-dd'), FORMAT(@Amt, 'N2')); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-464 - INSERT VALUES using ROUND CEILING FLOOR ABS SIGN POWER SQRT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_464 @RowKey INT, @Val DECIMAL(10,4) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, NumCol, FloatCol, IntCol) VALUES (@RowKey, ROUND(@Val, 2), CEILING(@Val) + FLOOR(@Val), POWER(ABS(@Val), 2) + SQRT(ABS(@Val)), SIGN(@Val)); END;
      """
    And runtime parameters {"RowKey": 464, "Val": 9.25}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @math_fn
  Scenario: INS-465 - INSERT SELECT using arithmetic tax margin and modulo calculations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_465 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) SELECT OrderID + 4650, CustomerID, ROUND(TotalAmount * 1.10, 2), 0.10, CASE WHEN OrderID % 2 = 0 THEN 1 ELSE 0 END, OrderDate, CONCAT('MOD-', CAST(OrderID % 5 AS VARCHAR(5))) FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @tsql_specific
  Scenario: INS-466 - INSERT SELECT using nested IIF and CHOOSE expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_466 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Unknown'), Department, Salary, IIF(Salary >= 80000, 'TIER1', IIF(Salary >= 50000, 'TIER2', 'TIER3')), 1 FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @tsql_specific
  Scenario: INS-467 - INSERT VALUES using CHOOSE selector mapping integer code
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_467 @StepKey INT, @PriorityCode INT AS BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (@StepKey, COALESCE(CHOOSE(@PriorityCode, 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL'), 'UNKNOWN')); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: INS-468 - INSERT SELECT using simple and searched CASE expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_468 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID + 4680, OrderID, CASE Status WHEN 'COMPLETED' THEN 'FINAL' WHEN 'CANCELLED' THEN 'VOID' ELSE CASE WHEN TotalAmount >= 500 THEN 'VIP_OPEN' ELSE 'STD_OPEN' END END FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @tsql_specific
  Scenario: INS-469 - INSERT SELECT validating numeric and date strings with TRY_CAST and TRY_CONVERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_469 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT RowID + 4690, COALESCE(Notes, 'NONE'), CASE WHEN TRY_CAST(VarcharCol AS INT) IS NOT NULL AND TRY_CONVERT(DATE, Notes) IS NOT NULL THEN 1 ELSE 0 END FROM dbo.DataTypeSandbox; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-470 - INSERT SELECT handling NULL bonus commission via COALESCE and NULLIF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_470 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT COALESCE(DepartmentID, 0), SUM(Salary + COALESCE(Bonus, 0) + COALESCE(NULLIF(Commission, 0), 0)) FROM dbo.Employees GROUP BY COALESCE(DepartmentID, 0); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-471 - INSERT SELECT filtering IS NULL vs IS NOT NULL employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_471 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT EmployeeID + 4710, 'MGR_CHECK', CASE WHEN ManagerID IS NULL THEN 'TOP_LEVEL' ELSE 'REPORTS_TO_' + CAST(ManagerID AS VARCHAR(10)) END FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_basic @projection
  Scenario: INS-472 - INSERT with quoted identifiers containing spaces in columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_472 @First VARCHAR(40), @SalAmt DECIMAL(12,2) AS BEGIN INSERT INTO dbo.[Staff-List] ([First Name], [Salary $]) VALUES (@First, @SalAmt); END;
      """
    And runtime parameters {"First": "Taylor", "SalAmt": 72000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_basic
  Scenario: INS-473 - INSERT into SystemTable with reserved keyword column names
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_473 @OrdVal INT, @UserStr VARCHAR(30), @GrpStr VARCHAR(30) AS BEGIN INSERT INTO dbo.SystemTable ([Order], [User], [Group]) VALUES (@OrdVal, @UserStr, @GrpStr); END;
      """
    And runtime parameters {"OrdVal": 10, "UserStr": "sys_admin", "GrpStr": "ops"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge
  Scenario: INS-474 - INSERT with nested BEGIN END blocks and multi-row VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_474 AS BEGIN BEGIN BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (4741, 'DeepA'), (4742, 'DeepB'); END; END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_basic
  Scenario: INS-475 - INSERT into FeatureFlags with default parameter value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_475 @FlagName VARCHAR(50), @EnabledFlag BIT = 1, @DescText VARCHAR(100) = 'Default flag' AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) VALUES (@FlagName, @EnabledFlag, @DescText); END;
      """
    And runtime parameters {"FlagName": "NEW_UI", "EnabledFlag": 1, "DescText": "Enable UI"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_basic @datatypes
  Scenario: INS-476 - INSERT Unicode N-prefixed multilingual strings into LocalizedLabels
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_476 @LblKey INT AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) VALUES (@LblKey, N'fr-FR', N'Confirmation de commande'), (@LblKey + 1, N'de-DE', N'Bestellbestätigung'); END;
      """
    And runtime parameters {"LblKey": 4760}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge
  Scenario: INS-477 - INSERT using embedded single-quote escaping in string literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_477 @CommentKey INT AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (@CommentKey, 'O''CONNOR', 'It''s verified ''OK'''); END;
      """
    And runtime parameters {"CommentKey": 477}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @subqueries
  Scenario: INS-478 - INSERT SELECT using VALUES derived table in FROM clause
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_478 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT v.CodeVal, v.LabelVal FROM (VALUES (4781, 'ValSrcA'), (4782, 'ValSrcB')) AS v(CodeVal, LabelVal); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @insert_select
  Scenario: INS-479 - INSERT SELECT computing weighted averages with NULLIF zero-divide protection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_479 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, ROUND(Salary / NULLIF(BudgetedHours, 0), 2), 'HOURLY_RATE', 1 FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-480 - INSERT SELECT joining Grades and Metrics derived thresholds
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_480 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT g.GradeID, CASE WHEN g.Score >= 90 THEN 'A' WHEN g.Score >= 75 THEN 'B' ELSE 'C' END, g.Score FROM dbo.Grades g WHERE g.Score > (SELECT COALESCE(AVG(BaseVal), 0) FROM dbo.Metrics); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @insert_select
  Scenario: INS-481 - Conditional IF ELSE routing INSERT between ImportLogs and AuditEntries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_481 @AuditMode BIT, @RefKey INT, @MsgStr VARCHAR(100) AS BEGIN IF @AuditMode = 1 INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (@RefKey, @MsgStr); ELSE INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@RefKey, 'INFO', @MsgStr); END;
      """
    And runtime parameters {"AuditMode": 1, "RefKey": 481, "MsgStr": "RoutedAudit"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-482 - Multi-branch CASE variable classification before EmployeeSnapshots INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_482 @EmpKey INT, @EmpName VARCHAR(100), @SalAmt DECIMAL(12,2) AS BEGIN DECLARE @BandCode VARCHAR(20); SET @BandCode = CASE WHEN @SalAmt >= 100000 THEN 'EXEC' WHEN @SalAmt >= 60000 THEN 'SENIOR' ELSE 'STANDARD' END; INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) VALUES (@EmpKey, @EmpName, 'Ops', @SalAmt, @BandCode, 1); END;
      """
    And runtime parameters {"EmpKey": 482, "EmpName": "Dana", "SalAmt": 85000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-483 - INSERT VALUES extracting schema and object name via CHARINDEX and SUBSTRING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_483 @KeyID INT, @ObjName VARCHAR(128) AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (@KeyID, LEFT(@ObjName, CHARINDEX('.', @ObjName) - 1), SUBSTRING(@ObjName, CHARINDEX('.', @ObjName) + 1, LEN(@ObjName))); END;
      """
    And runtime parameters {"KeyID": 483, "ObjName": "dbo.Employees"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime_fn
  Scenario: INS-484 - INSERT SELECT converting Dates with CAST and CONVERT styles
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_484 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT OrderID, 'DATE_FMT', CONVERT(VARCHAR(10), OrderDate, 120) FROM dbo.Orders WHERE OrderDate IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-485 - INSERT VALUES storing CAST to TEXT/VARCHAR(MAX) and DECIMAL precision
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_485 @RowKey INT, @PayloadText VARCHAR(MAX), @RateVal DECIMAL(10,4) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, VarcharCol, DecCol, Notes) VALUES (@RowKey, LEFT(@PayloadText, 50), CAST(@RateVal AS DECIMAL(10,2)), @PayloadText); END;
      """
    And runtime parameters {"RowKey": 485, "PayloadText": "Long text buffer", "RateVal": 12.3456}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-486 - INSERT SELECT filtering duplicate cities across InactiveStores and RegionalOffices
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_486 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT r.OfficeID + 4860, r.City FROM dbo.RegionalOffices r WHERE NOT EXISTS (SELECT 1 FROM dbo.InactiveStores i WHERE i.City = r.City); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @insert_select
  Scenario: INS-487 - INSERT SELECT computing Sales aggregates per Region and SaleDate year prefix
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_487 AS BEGIN INSERT INTO dbo.RegionTargets (RegionCode, FiscalYear, TargetAmount) SELECT COALESCE(Region, 'ALL'), CAST(SUBSTRING(SaleDate, 1, 4) AS INT), SUM(Quantity * UnitPrice * (1 - COALESCE(Discount, 0))) FROM dbo.Sales WHERE SaleDate IS NOT NULL GROUP BY COALESCE(Region, 'ALL'), CAST(SUBSTRING(SaleDate, 1, 4) AS INT); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-488 - INSERT SELECT with PERCENT_RANK and CUME_DIST analytics
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_488 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, FloatCol, RealCol, Notes) SELECT EmployeeID + 4880, PERCENT_RANK() OVER (ORDER BY Salary), CUME_DIST() OVER (ORDER BY Salary), Department FROM dbo.Employees WHERE Salary IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-489 - INSERT SELECT using derived table JOIN for Customer review ratings
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_489 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT r.ReviewID + 4890, 'RATING', CONCAT('Score=', CAST(r.Rating AS VARCHAR(5)), '/', CAST(avgTbl.AvgRating AS VARCHAR(10))) FROM dbo.Reviews r CROSS JOIN (SELECT AVG(Rating) AS AvgRating FROM dbo.Reviews) avgTbl; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @insert_select
  Scenario: INS-490 - INSERT SELECT CTE deduplicating Customers keeping top TotalSpent per Region
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_490 AS BEGIN WITH TopRegionCust AS (SELECT CustomerID, CustomerName, Region, ROW_NUMBER() OVER (PARTITION BY Region ORDER BY TotalSpent DESC, CustomerID ASC) AS Rn FROM dbo.Customers) INSERT INTO dbo.Tags (TagID, TagName) SELECT CustomerID, CustomerName FROM TopRegionCust WHERE Rn = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @output_clause
  Scenario: INS-491 - MERGE statement updating or inserting Tags from staging CTE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_491 @TagKey INT, @TagLabel VARCHAR(50) AS BEGIN MERGE INTO dbo.Tags AS tgt USING (SELECT @TagKey AS TagID, @TagLabel AS TagName) AS src ON tgt.TagID = src.TagID WHEN MATCHED THEN UPDATE SET tgt.TagName = src.TagName WHEN NOT MATCHED THEN INSERT (TagID, TagName) VALUES (src.TagID, src.TagName); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @insert_select
  Scenario: INS-492 - Multi-statement procedure copying Invoices and flagging audit inside transaction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_492 @CustKey INT AS BEGIN SET NOCOUNT ON; BEGIN TRANSACTION; INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) SELECT InvoiceID + 4920, CustomerID, 100.00, 0.05, 0, '2025-06-01', 'COPY' FROM dbo.Invoices WHERE CustomerID = @CustKey; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@CustKey, 'INFO', 'Invoices copied'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_table
  Scenario: INS-493 - Local temp table with IDENTITY column feeding ImportLogs INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_493 AS BEGIN CREATE TABLE #TmpNotes (TmpID INT IDENTITY(1,1), Msg VARCHAR(100)); INSERT INTO #TmpNotes (Msg) VALUES ('First'), ('Second'); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT TmpID + 4930, 'TMP', Msg FROM #TmpNotes; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn
  Scenario: INS-494 - INSERT SELECT using UNICODE DIFFERENCE and SOUNDEX string functions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_494 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) SELECT EmployeeID + 4940, SOUNDEX(Name), UNICODE(Name) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @math_fn
  Scenario: INS-495 - INSERT VALUES using trigonometric SIN COS EXP and LOG calculations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_495 @RowKey INT, @AngleVal FLOAT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, FloatCol, RealCol, Notes) VALUES (@RowKey, SIN(@AngleVal) + COS(@AngleVal), EXP(1.0) + LOG(10.0), 'MathTrig'); END;
      """
    And runtime parameters {"RowKey": 495, "AngleVal": 1.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-496 - INSERT VALUES converting TINYINT SMALLINT BIGINT ranges into DataTypeSandbox
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_496 @RowKey INT, @Tiny TINYINT, @Small SMALLINT, @Big BIGINT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, TinyCol, SmallCol, BigCol) VALUES (@RowKey, @Tiny, @Small, @Big); END;
      """
    And runtime parameters {"RowKey": 496, "Tiny": 250, "Small": 32000, "Big": 9000000000}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes
  Scenario: INS-497 - INSERT VALUES storing fixed CHAR and NCHAR text with BINARY value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_497 @RowKey INT, @CharVal CHAR(10), @NcharVal NCHAR(10) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, CharCol, NcharCol, Notes) VALUES (@RowKey, @CharVal, @NcharVal, 'FixedChar'); END;
      """
    And runtime parameters {"RowKey": 497, "CharVal": "ABC", "NcharVal": "XYZ"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @null_handling @insert_select
  Scenario: INS-498 - INSERT SELECT concatenating nullable strings with + vs CONCAT semantics
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_498 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT EmployeeID + 4980, COALESCE(FirstName + ' ' + LastName, Name), CONCAT(FirstName, ' ', LastName) FROM dbo.Employees WHERE EmployeeID IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @xml @json
  Scenario: INS-499 - Mixed transaction procedure shredding XML nodes and JSON array in one atomic unit
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_499 @XmlDoc XML, @JsonDoc NVARCHAR(MAX) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) SELECT x.n.value('@id', 'INT'), x.n.value('.', 'VARCHAR(50)') FROM @XmlDoc.nodes('/tags/tag') AS x(n); INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT CatID, CatName, 1 FROM OPENJSON(@JsonDoc) WITH (CatID INT '$.id', CatName VARCHAR(50) '$.name'); COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @cte @window_fn @output_clause
  Scenario: INS-500 - Comprehensive transactional INSERT with CTE window ranking OUTPUT INTO and TRY CATCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_500 @DeptKey INT, @TopN INT AS BEGIN SET NOCOUNT ON; DECLARE @SnapBuffer TABLE (EmpID INT, PayBand VARCHAR(20)); BEGIN TRY BEGIN TRANSACTION; WITH DeptRanked AS (SELECT e.EmployeeID, COALESCE(e.Name, 'Staff') AS EmpName, d.DepartmentName, e.Salary, CASE WHEN e.Salary >= 80000 THEN 'HIGH' ELSE 'STD' END AS Band, ROW_NUMBER() OVER (PARTITION BY e.DepartmentID ORDER BY e.Salary DESC, e.EmployeeID ASC) AS Rnk FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE e.DepartmentID = @DeptKey) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) OUTPUT INSERTED.EmployeeID, INSERTED.PayBand INTO @SnapBuffer SELECT EmployeeID, EmpName, DepartmentName, Salary, Band, Rnk FROM DeptRanked WHERE Rnk <= @TopN; IF @@ROWCOUNT = 0 THROW 52500, 'No ranked rows inserted.', 1; INSERT INTO dbo.AuditEntries (EntryID, EventName) SELECT EmpID, PayBand FROM @SnapBuffer; COMMIT TRANSACTION; END TRY BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
