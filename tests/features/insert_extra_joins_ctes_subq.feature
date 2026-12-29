@joins @cte @subqueries
Feature: Extra MSSQL INSERT Scenarios - Joins, CTEs, Aggregates, Windows, Set Ops, and Subqueries

  @level2 @joins @insert_select
  Scenario: INS-211 - INSERT SELECT with INNER JOIN Employees and Departments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_211 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1 ORDER BY e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @null_handling @insert_select
  Scenario: INS-212 - INSERT SELECT with LEFT OUTER JOIN preserving unmatched employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_212 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, COALESCE(e.Name, 'Unknown'), COALESCE(d.DepartmentName, 'Unassigned'), e.Salary FROM dbo.Employees e LEFT JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID ORDER BY e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-213 - INSERT SELECT with RIGHT JOIN matching active departments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_213 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT d.DepartmentID, d.DepartmentName FROM dbo.Employees e RIGHT JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE e.EmployeeID IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-214 - INSERT SELECT with 3-way JOIN across Orders Customers and Employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_214 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT o.OrderID + 1000, o.OrderID, c.CustomerName + ' handled by ' + e.Name FROM dbo.Orders o INNER JOIN dbo.Customers c ON o.CustomerID = c.CustomerID INNER JOIN dbo.Employees e ON o.EmployeeID = e.EmployeeID ORDER BY o.OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @insert_select
  Scenario: INS-215 - INSERT SELECT with CROSS JOIN producing target combinations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_215 AS BEGIN INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) SELECT (w.WarehouseID * 100) + m.MarketID, w.City, m.City FROM dbo.Warehouses w CROSS JOIN dbo.TargetMarkets m; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-216 - INSERT SELECT with Self JOIN mapping employee to manager
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_216 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT e.EmployeeID, e.Role, m.Name FROM dbo.Employees e INNER JOIN dbo.Employees m ON e.ManagerID = m.EmployeeID WHERE e.Name IS NOT NULL ORDER BY e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @insert_select
  Scenario: INS-217 - INSERT SELECT with JOIN and compound AND OR filters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_217 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE (e.Salary >= 75000 OR e.Bonus >= 1500) AND d.Location = 'New York'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-218 - INSERT SELECT with JOIN and inequality predicate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_218 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN dbo.Employees m ON e.ManagerID = m.EmployeeID WHERE e.Salary > m.Salary * 0.7; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte @insert_select
  Scenario: INS-219 - INSERT SELECT with simple CTE filtering high earners
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_219 AS BEGIN WITH HighEarners AS (SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary >= 75000) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM HighEarners ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @aggregation @insert_select
  Scenario: INS-220 - INSERT SELECT with Chained CTEs aggregating and filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_220 AS BEGIN WITH DeptTotals AS (SELECT DepartmentID, SUM(Salary) AS TotalPay FROM dbo.Employees GROUP BY DepartmentID), LargeDepts AS (SELECT DepartmentID, TotalPay FROM DeptTotals WHERE TotalPay > 80000) INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, TotalPay FROM LargeDepts ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @joins @insert_select
  Scenario: INS-221 - INSERT SELECT with CTE joined against lookup table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_221 AS BEGIN WITH ActiveStaff AS (SELECT EmployeeID, Name, DepartmentID, Salary FROM dbo.Employees WHERE Status = 'Active' AND Name IS NOT NULL) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT a.EmployeeID, a.Name, d.DepartmentName, a.Salary FROM ActiveStaff a INNER JOIN dbo.Departments d ON a.DepartmentID = d.DepartmentID WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @insert_select
  Scenario: INS-222 - INSERT SELECT with Recursive CTE sequence generator
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_222 AS BEGIN WITH NumSeq AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM NumSeq WHERE n < 5) INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT n, 'Step_' + CAST(n AS VARCHAR(10)) FROM NumSeq; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @joins @insert_select
  Scenario: INS-223 - INSERT SELECT with Recursive CTE organizational hierarchy
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_223 AS BEGIN WITH EmpTree AS (SELECT EmployeeID, Name, 1 AS Lvl FROM dbo.Employees WHERE ManagerID IS NULL UNION ALL SELECT e.EmployeeID, e.Name, t.Lvl + 1 FROM dbo.Employees e INNER JOIN EmpTree t ON e.ManagerID = t.EmployeeID) INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT EmployeeID + (Lvl * 100), COALESCE(Name, 'Anon') FROM EmpTree; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation @insert_select
  Scenario: INS-224 - INSERT SELECT with GROUP BY department salary sums
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_224 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation @insert_select
  Scenario: INS-225 - INSERT SELECT with GROUP BY and HAVING SUM threshold
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_225 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees WHERE Status = 'Active' GROUP BY DepartmentID HAVING SUM(Salary) >= 80000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation @insert_select
  Scenario: INS-226 - INSERT SELECT with GROUP BY MIN MAX and AVG metrics
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_226 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT DepartmentID + 8000, DepartmentID, 1, COUNT(*), ROUND(AVG(Salary), 2) FROM dbo.Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @insert_select
  Scenario: INS-227 - INSERT SELECT with COUNT DISTINCT cities per country
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_227 AS BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT COUNT(DISTINCT City) * 10 + 1, Country FROM dbo.Customers GROUP BY Country; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-228 - INSERT SELECT with ROW_NUMBER window ranking
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_228 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, Salary, 'BAND', ROW_NUMBER() OVER (PARTITION BY Department ORDER BY Salary DESC, EmployeeID ASC) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-229 - INSERT SELECT with RANK and DENSE_RANK ordering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_229 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, Salary, 'RANK_' + CAST(RANK() OVER (ORDER BY Salary DESC) AS VARCHAR(10)), DENSE_RANK() OVER (ORDER BY Salary DESC) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @insert_select
  Scenario: INS-230 - INSERT SELECT with SUM OVER PARTITION running total
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_230 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, SUM(Salary) OVER (PARTITION BY DepartmentID) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window_fn @cte @insert_select
  Scenario: INS-231 - INSERT SELECT with window AVG compared in CTE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_231 AS BEGIN WITH Banded AS (SELECT EmployeeID, Name, Department, Salary, AVG(Salary) OVER (PARTITION BY DepartmentID) AS DeptAvg FROM dbo.Employees) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM Banded WHERE Salary >= DeptAvg AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window_fn @cte @insert_select
  Scenario: INS-232 - INSERT SELECT with LAG comparing consecutive salaries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_232 AS BEGIN WITH SalSeq AS (SELECT EmployeeID, Name, Department, Salary, COALESCE(LAG(Salary) OVER (ORDER BY EmployeeID), 0) AS PrevSalary FROM dbo.Employees) INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary - PrevSalary FROM SalSeq WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-233 - INSERT SELECT with correlated EXISTS subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_233 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE EXISTS (SELECT 1 FROM dbo.Orders o WHERE o.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-234 - INSERT SELECT with NOT EXISTS excluding employees without orders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_234 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, COALESCE(e.Name, 'Unknown'), e.Department, e.Salary FROM dbo.Employees e WHERE NOT EXISTS (SELECT 1 FROM dbo.DisciplinaryActions da WHERE da.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries @insert_select
  Scenario: INS-235 - INSERT SELECT with IN subquery filtering NY departments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_235 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID IN (SELECT DepartmentID FROM dbo.Departments WHERE Location = 'New York') AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-236 - INSERT SELECT with NOT IN subquery excluding blacklisted customers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_236 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT CustomerID, CustomerName FROM dbo.Customers WHERE CustomerID NOT IN (SELECT CustomerID FROM dbo.Blacklist WHERE CustomerID IS NOT NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-237 - INSERT SELECT with scalar subquery computing mean threshold
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_237 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > (SELECT AVG(Salary) FROM dbo.Employees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @joins @insert_select
  Scenario: INS-238 - INSERT SELECT joining derived table summary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_238 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT d.DepartmentID, agg.SumSal FROM dbo.Departments d INNER JOIN (SELECT DepartmentID, SUM(Salary) AS SumSal FROM dbo.Employees GROUP BY DepartmentID) agg ON d.DepartmentID = agg.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-239 - INSERT SELECT with quantified ANY salary comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_239 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > ANY (SELECT Salary FROM dbo.Employees WHERE DepartmentID = 20) AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @insert_select
  Scenario: INS-240 - INSERT SELECT with quantified ALL salary comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_240 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary > ALL (SELECT Salary FROM dbo.Employees WHERE DepartmentID = 30) AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-241 - INSERT SELECT combining full-time and part-time via UNION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_241 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-242 - INSERT SELECT combining full-time and part-time via UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_242 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION ALL SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select
  Scenario: INS-243 - INSERT SELECT finding overlapping cities via INTERSECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_243 AS BEGIN INSERT INTO dbo.InactiveStores (StoreID, City) SELECT WarehouseID, City FROM dbo.Warehouses INTERSECT SELECT OfficeID, City FROM dbo.RegionalOffices; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select
  Scenario: INS-244 - INSERT SELECT excluding blacklisted cities via EXCEPT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_244 AS BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) SELECT ROW_NUMBER() OVER (ORDER BY City), City FROM (SELECT City FROM dbo.Warehouses EXCEPT SELECT City FROM dbo.BlacklistedCities) clean; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-245 - INSERT SELECT with DISTINCT and TOP N ordered selection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_245 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT TOP 3 CustomerID, City FROM dbo.Customers ORDER BY CustomerID ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
