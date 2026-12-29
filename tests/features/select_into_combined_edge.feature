Feature: SELECT INTO, Combined Multi-Feature Queries, and Edge Cases

  @level2 @select_into
  Scenario: SEL-012 - SELECT INTO table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_012
      AS
      BEGIN
          SELECT EmployeeID, Name, Salary
          INTO HighSalaryEmployees
          FROM Employees
          WHERE Salary > 50000;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-106 - SELECT with OFFSET + FETCH NEXT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_106 AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID OFFSET 10 ROWS FETCH NEXT 5 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-108 - SELECT with ORDER BY + OFFSET/FETCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_108 AS BEGIN SELECT OrderID, TotalAmount FROM Orders ORDER BY OrderDate DESC OFFSET 20 ROWS FETCH NEXT 10 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-167 - SELECT with WHERE + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_167 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees WHERE Status = 'Active' GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-168 - SELECT with GROUP BY + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_168 AS BEGIN SELECT DepartmentID, AVG(Salary) AS AvgSal FROM Employees GROUP BY DepartmentID HAVING AVG(Salary) >= 60000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-169 - SELECT with GROUP BY + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_169 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID ORDER BY Cnt DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-170 - SELECT with COUNT + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_170 AS BEGIN SELECT CustomerID, COUNT(OrderID) AS OrderCount FROM Orders GROUP BY CustomerID HAVING COUNT(OrderID) >= 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-171 - SELECT with SUM + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_171 AS BEGIN SELECT DepartmentID, SUM(Salary) AS Payroll FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-172 - SELECT with AVG + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_172 AS BEGIN SELECT DepartmentID, AVG(Salary) AS MeanSalary FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-173 - SELECT with MIN/MAX + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_173 AS BEGIN SELECT DepartmentID, MIN(Salary) AS LowSalary, MAX(Salary) AS HighSalary FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-191 - Combined UNION + UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_191 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers UNION ALL SELECT City FROM InactiveStores; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-192 - Combined UNION + INTERSECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_192 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers INTERSECT SELECT City FROM TargetMarkets; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-193 - Combined UNION + EXCEPT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_193 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers EXCEPT SELECT City FROM BlacklistedCities; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-196 - SELECT with CTE + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_196 AS BEGIN WITH DeptSummary AS (SELECT DepartmentID, COUNT(*) AS EmpCount FROM Employees GROUP BY DepartmentID) SELECT d.DepartmentName, ds.EmpCount FROM Departments d INNER JOIN DeptSummary ds ON d.DepartmentID = ds.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-199 - SELECT with CTE + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_199 AS BEGIN WITH RawData AS (SELECT DepartmentID, Salary FROM Employees WHERE Status = 'Active') SELECT DepartmentID, SUM(Salary) AS TotalSal FROM RawData GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-228 - SELECT with CASE + NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_228 AS BEGIN SELECT ManagerID, CASE WHEN ManagerID IS NULL THEN 'CEO' ELSE 'Report' END AS Title FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-229 - SELECT with CASE + arithmetic
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_229 AS BEGIN SELECT Salary, CASE WHEN Salary < 50000 THEN Salary * 1.15 ELSE Salary * 1.05 END AS NewSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-236 - SELECT with nested CASE + ELSE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_236 AS BEGIN SELECT ProductID, CASE WHEN UnitsInStock = 0 THEN 'Out' ELSE CASE WHEN UnitsInStock < 10 THEN 'Reorder' ELSE 'Sufficient' END END AS InventoryState FROM Products; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-237 - SELECT INTO new table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_237 AS BEGIN SELECT EmployeeID, Name INTO TempStaff FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-238 - SELECT INTO with WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_238 AS BEGIN SELECT EmployeeID, Salary INTO HighEarners FROM Employees WHERE Salary > 80000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-239 - SELECT INTO with JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_239 AS BEGIN SELECT e.Name, d.DepartmentName INTO DeptStaff FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-240 - SELECT INTO with aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_240 AS BEGIN SELECT DepartmentID, SUM(Salary) AS TotSal INTO DeptPayroll FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-241 - SELECT INTO with aliases
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_241 AS BEGIN SELECT EmployeeID AS EmpKey, Name AS FullName INTO MappedStaff FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @select_into
  Scenario: SEL-242 - SELECT INTO temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_242 AS BEGIN SELECT EmployeeID INTO #LocalTemp FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @combined
  Scenario: SEL-244 - SELECT from table variable
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_244 AS BEGIN DECLARE @MyTable TABLE (ID INT, Name VARCHAR(50)); INSERT INTO @MyTable VALUES (1, 'Test'); SELECT * FROM @MyTable; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-254 - SELECT with aggregate + DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_254 AS BEGIN SELECT DepartmentID, COUNT(DISTINCT Status) AS DistinctStatusCount FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-270 - SELECT with DISTINCT + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_270 AS BEGIN SELECT DISTINCT DepartmentID FROM Employees ORDER BY DepartmentID DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-273 - SELECT with CASE + COALESCE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_273 AS BEGIN SELECT Name, CASE WHEN COALESCE(Bonus, 0) > 1000 THEN 'HighBonus' ELSE 'Standard' END AS BonusCategory FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-274 - SELECT with ISNULL + arithmetic
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_274 AS BEGIN SELECT Name, (Salary + ISNULL(Bonus, 0)) AS TotalComp FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-281 - Filter + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_281 AS BEGIN SELECT EmployeeID, Salary FROM Employees WHERE DepartmentID = 1 ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-282 - Multiple filters + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_282 AS BEGIN SELECT EmployeeID, Salary FROM Employees WHERE DepartmentID = 1 AND Salary > 50000 ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-283 - BETWEEN + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_283 AS BEGIN SELECT EmployeeID, Salary FROM Employees WHERE Salary BETWEEN 40000 AND 80000 ORDER BY Salary ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-284 - IN + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_284 AS BEGIN SELECT EmployeeID, DepartmentID FROM Employees WHERE DepartmentID IN (1, 2, 3) ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-285 - LIKE + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_285 AS BEGIN SELECT Name FROM Employees WHERE Name LIKE 'A%' ORDER BY Name; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-286 - NULL filter + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_286 AS BEGIN SELECT EmployeeID, TerminationDate FROM Employees WHERE TerminationDate IS NULL ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-287 - IS NOT NULL + filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_287 AS BEGIN SELECT EmployeeID, ManagerID FROM Employees WHERE ManagerID IS NOT NULL AND DepartmentID = 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-288 - DISTINCT + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_288 AS BEGIN SELECT DISTINCT City FROM Customers ORDER BY City ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-289 - TOP + sort
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_289 AS BEGIN SELECT TOP 5 Name, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-290 - TOP + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_290 AS BEGIN SELECT TOP 10 Name FROM Employees WHERE DepartmentID = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-291 - TOP + DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_291 AS BEGIN SELECT DISTINCT TOP 5 DepartmentID FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-292 - TOP + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_292 AS BEGIN SELECT TOP 3 DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID ORDER BY Cnt DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-293 - JOIN + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_293 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-294 - JOIN + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_294 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY d.DepartmentName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-295 - JOIN + DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_295 AS BEGIN SELECT DISTINCT d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-296 - JOIN + multiple filters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_296 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE e.Salary > 50000 AND d.Location = 'NY'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-297 - Multiple JOINs + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_297 AS BEGIN SELECT o.OrderID, c.CustomerName, e.Name FROM Orders o INNER JOIN Customers c ON o.CustomerID = c.CustomerID INNER JOIN Employees e ON o.EmployeeID = e.EmployeeID WHERE o.TotalAmount > 500; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-298 - LEFT JOIN + NULL filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_298 AS BEGIN SELECT c.CustomerID, c.CustomerName FROM Customers c LEFT JOIN Orders o ON c.CustomerID = o.CustomerID WHERE o.OrderID IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-299 - JOIN + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_299 AS BEGIN SELECT d.DepartmentName, COUNT(e.EmployeeID) AS EmpCount FROM Departments d INNER JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-300 - JOIN + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_300 AS BEGIN SELECT d.DepartmentName, SUM(e.Salary) AS Payroll FROM Departments d INNER JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName HAVING SUM(e.Salary) > 100000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-301 - JOIN + aggregate + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_301 AS BEGIN SELECT d.DepartmentName, COUNT(e.EmployeeID) AS Cnt FROM Departments d INNER JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName ORDER BY Cnt DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-302 - JOIN + subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_302 AS BEGIN SELECT e.Name, sub.AvgSal FROM Employees e INNER JOIN (SELECT DepartmentID, AVG(Salary) AS AvgSal FROM Employees GROUP BY DepartmentID) sub ON e.DepartmentID = sub.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-303 - JOIN + EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_303 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE EXISTS (SELECT 1 FROM Orders o WHERE o.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-304 - JOIN + CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_304 AS BEGIN SELECT e.Name, d.DepartmentName, CASE WHEN e.Salary > 70000 THEN 'High' ELSE 'Standard' END AS SalBand FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-305 - JOIN + CASE + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_305 AS BEGIN SELECT e.Name, d.DepartmentName, CASE WHEN e.Salary > 60000 THEN 'Tier1' ELSE 'Tier2' END AS Tier FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-306 - JOIN + CASE + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_306 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY CASE WHEN d.DepartmentName = 'Sales' THEN 1 ELSE 2 END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-307 - CASE + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_307 AS BEGIN SELECT Name, CASE WHEN Salary > 50000 THEN 'Senior' ELSE 'Junior' END AS RoleTitle FROM Employees WHERE DepartmentID = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-308 - CASE + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_308 AS BEGIN SELECT Name, CASE WHEN Salary > 60000 THEN 'A' ELSE 'B' END AS Grade FROM Employees ORDER BY Grade; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-309 - Multiple CASE + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_309 AS BEGIN SELECT Name, CASE WHEN Salary > 50000 THEN 'High' ELSE 'Low' END AS Pay, CASE WHEN Status = 'A' THEN 'Active' ELSE 'Inactive' END AS State FROM Employees WHERE DepartmentID = 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-310 - CASE + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_310 AS BEGIN SELECT CASE WHEN Salary > 50000 THEN 'High' ELSE 'Standard' END AS Tier, COUNT(*) AS Cnt FROM Employees GROUP BY CASE WHEN Salary > 50000 THEN 'High' ELSE 'Standard' END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-311 - CASE + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_311 AS BEGIN SELECT DepartmentID, SUM(CASE WHEN Status = 'FullTime' THEN Salary ELSE 0 END) AS FullTimePay FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-312 - CASE + aggregate + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_312 AS BEGIN SELECT DepartmentID, SUM(CASE WHEN Status = 'Active' THEN Salary ELSE 0 END) AS ActivePay FROM Employees GROUP BY DepartmentID HAVING SUM(CASE WHEN Status = 'Active' THEN Salary ELSE 0 END) > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-313 - CASE + DISTINCT + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_313 AS BEGIN SELECT DISTINCT CASE WHEN Salary > 60000 THEN 'High' ELSE 'Standard' END AS PayCategory FROM Employees ORDER BY PayCategory; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-314 - Arithmetic + WHERE + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_314 AS BEGIN SELECT Name, Salary * 12 AS AnnualSalary FROM Employees WHERE Salary > 4000 ORDER BY AnnualSalary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-315 - Multiple arithmetic expressions + aliases
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_315 AS BEGIN SELECT Salary + Bonus AS TotalComp, (Salary + Bonus) * 0.10 AS TaxRetention FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-316 - COALESCE + CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_316 AS BEGIN SELECT Name, CASE WHEN COALESCE(Bonus, 0) > 500 THEN 'BonusAwarded' ELSE 'NoBonus' END AS BonusState FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-317 - ISNULL + CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_317 AS BEGIN SELECT Name, CASE WHEN ISNULL(ManagerID, 0) = 0 THEN 'Executive' ELSE 'Subordinate' END AS ExecStatus FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-318 - NULL handling + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_318 AS BEGIN SELECT e.Name, COALESCE(d.DepartmentName, 'None') AS DeptName FROM Employees e LEFT JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-319 - NULL handling + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_319 AS BEGIN SELECT ISNULL(DepartmentID, 0) AS DeptKey, COUNT(*) AS MemberCount FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-320 - NULL handling + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_320 AS BEGIN SELECT AVG(ISNULL(Salary, 30000)) AS ImputedAverageSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-321 - GROUP BY + COUNT + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_321 AS BEGIN SELECT DepartmentID, COUNT(*) AS MemberCount FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 3; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-322 - GROUP BY + SUM + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_322 AS BEGIN SELECT DepartmentID, SUM(Salary) AS TotalSal FROM Employees GROUP BY DepartmentID HAVING SUM(Salary) >= 80000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-323 - GROUP BY + AVG + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_323 AS BEGIN SELECT DepartmentID, AVG(Salary) AS MeanSal FROM Employees GROUP BY DepartmentID ORDER BY MeanSal DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-324 - GROUP BY + MIN + MAX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_324 AS BEGIN SELECT DepartmentID, MIN(Salary) AS MinSal, MAX(Salary) AS MaxSal FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-325 - GROUP BY + multiple aggregates + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_325 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt, SUM(Salary) AS Tot FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 1 AND SUM(Salary) > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-326 - GROUP BY + HAVING + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_326 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 2 ORDER BY Cnt DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-327 - GROUP BY + WHERE + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_327 AS BEGIN SELECT DepartmentID, AVG(Salary) AS AvgSal FROM Employees WHERE Status = 'Active' GROUP BY DepartmentID HAVING AVG(Salary) > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-328 - Multiple GROUP BY columns + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_328 AS BEGIN SELECT DepartmentID, Status, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID, Status ORDER BY DepartmentID, Status; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-329 - Aggregate + scalar subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_329 AS BEGIN SELECT SUM(Salary) AS DeptPayroll, (SELECT COUNT(*) FROM Departments) AS TotalDepts FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-330 - Aggregate + EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_330 AS BEGIN SELECT SUM(TotalAmount) AS ActiveCustomerSales FROM Orders o WHERE EXISTS (SELECT 1 FROM Customers c WHERE c.CustomerID = o.CustomerID AND c.Status = 'Active'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-331 - IN subquery + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_331 AS BEGIN SELECT Name FROM Employees WHERE DepartmentID IN (SELECT DepartmentID FROM Departments WHERE IsActive = 1) AND Salary > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-332 - IN subquery + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_332 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE e.EmployeeID IN (SELECT DISTINCT EmployeeID FROM Sales); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-333 - EXISTS + multiple filters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_333 AS BEGIN SELECT c.CustomerName FROM Customers c WHERE EXISTS (SELECT 1 FROM Orders o WHERE o.CustomerID = c.CustomerID AND o.TotalAmount > 1000) AND c.Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-334 - NOT EXISTS + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_334 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE NOT EXISTS (SELECT 1 FROM DisciplinaryActions a WHERE a.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-335 - Correlated subquery + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_335 AS BEGIN SELECT e1.Name, e1.Salary FROM Employees e1 WHERE e1.Salary > (SELECT AVG(e2.Salary) FROM Employees e2 WHERE e2.DepartmentID = e1.DepartmentID) AND e1.Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-336 - Nested subquery + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_336 AS BEGIN SELECT dt.DepartmentID, dt.EmpCount FROM (SELECT DepartmentID, COUNT(*) AS EmpCount FROM Employees GROUP BY DepartmentID) dt ORDER BY dt.EmpCount DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-337 - Subquery + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_337 AS BEGIN SELECT AVG(dt.DeptTotal) AS MeanDeptPayroll FROM (SELECT DepartmentID, SUM(Salary) AS DeptTotal FROM Employees GROUP BY DepartmentID) dt; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-338 - Subquery + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_338 AS BEGIN SELECT dt.StatusGroup, COUNT(*) AS GroupCount FROM (SELECT Status AS StatusGroup FROM Employees) dt GROUP BY dt.StatusGroup; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-339 - Subquery + HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_339 AS BEGIN SELECT dt.DepartmentID, SUM(dt.Salary) AS SumSal FROM (SELECT DepartmentID, Salary FROM Employees WHERE Salary > 30000) dt GROUP BY dt.DepartmentID HAVING SUM(dt.Salary) > 100000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-340 - UNION + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_340 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers ORDER BY City ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-341 - UNION ALL + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_341 AS BEGIN SELECT City FROM Customers UNION ALL SELECT City FROM Suppliers ORDER BY City DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-342 - UNION + WHERE in each branch
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_342 AS BEGIN SELECT City FROM Customers WHERE Country = 'USA' UNION SELECT City FROM Suppliers WHERE Country = 'UK'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-343 - UNION + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_343 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID UNION SELECT c.CustomerName, 'Client' FROM Customers c; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-344 - UNION + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_344 AS BEGIN SELECT DepartmentID, SUM(Salary) AS TotalAmount FROM Employees GROUP BY DepartmentID UNION SELECT 999, SUM(TotalAmount) FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-345 - UNION + DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_345 AS BEGIN SELECT DISTINCT City FROM (SELECT City FROM Customers UNION SELECT City FROM Suppliers) t; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-346 - UNION + UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_346 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers UNION ALL SELECT City FROM RegionalOffices; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-347 - INTERSECT + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_347 AS BEGIN SELECT City FROM Customers WHERE Status = 'Active' INTERSECT SELECT City FROM Suppliers WHERE Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-348 - EXCEPT + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_348 AS BEGIN SELECT City FROM Customers WHERE Region = 'East' EXCEPT SELECT City FROM InactiveStores; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-349 - Multiple set operators + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_349 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers EXCEPT SELECT City FROM Warehouses ORDER BY City; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-351 - CTE + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_351 AS BEGIN WITH ActiveDept AS (SELECT DepartmentID, DepartmentName FROM Departments WHERE IsActive = 1) SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN ActiveDept d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-352 - CTE + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_352 AS BEGIN WITH SalesSummary AS (SELECT CustomerID, TotalAmount FROM Orders) SELECT CustomerID, SUM(TotalAmount) AS TotalSpent FROM SalesSummary GROUP BY CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-353 - CTE + HAVING + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_353 AS BEGIN WITH DeptSales AS (SELECT DepartmentID, Salary FROM Employees) SELECT DepartmentID, SUM(Salary) AS TotalSal FROM DeptSales GROUP BY DepartmentID HAVING SUM(Salary) > 80000 ORDER BY TotalSal DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-354 - Multiple CTEs + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_354 AS BEGIN WITH CTE_Cust AS (SELECT CustomerID, CustomerName FROM Customers), CTE_Ord AS (SELECT OrderID, CustomerID FROM Orders) SELECT c.CustomerName, o.OrderID FROM CTE_Cust c INNER JOIN CTE_Ord o ON c.CustomerID = o.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-356 - CTE + UNION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_356 AS BEGIN WITH AllLocations AS (SELECT City FROM Customers UNION SELECT City FROM Suppliers) SELECT City FROM AllLocations; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-365 - ROW_NUMBER + JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_365 AS BEGIN SELECT e.Name, d.DepartmentName, ROW_NUMBER() OVER (PARTITION BY d.DepartmentName ORDER BY e.Salary DESC) AS Pos FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: SEL-366 - ROW_NUMBER + GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_366 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt, ROW_NUMBER() OVER (ORDER BY COUNT(*) DESC) AS DeptRank FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-421 - SELECT with empty result
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_421 AS BEGIN SELECT EmployeeID, Name FROM Employees WHERE 1 = 0; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-422 - SELECT with NULL-only data
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_422 AS BEGIN SELECT NULL AS Val1, NULL AS Val2, NULL AS Val3; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-423 - SELECT with duplicate records
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_423 AS BEGIN SELECT City FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-424 - SELECT with all NULL columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_424 AS BEGIN SELECT CAST(NULL AS INT) AS Col1, CAST(NULL AS VARCHAR(50)) AS Col2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-425 - SELECT with NULL in IN list
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_425 AS BEGIN SELECT EmployeeID FROM Employees WHERE DepartmentID IN (1, 2, NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-426 - SELECT with NOT IN containing NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_426 AS BEGIN SELECT CustomerID FROM Customers WHERE CustomerID NOT IN (SELECT ManagerID FROM Employees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-427 - SELECT with zero division
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_427 AS BEGIN SELECT TotalAmount / NULLIF(ItemsCount, 0) AS SafePerItemPrice FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-428 - SELECT with very large numeric values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_428 AS BEGIN SELECT CAST(999999999999999999 AS BIGINT) AS BigVal; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-429 - SELECT with negative values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_429 AS BEGIN SELECT -100 AS NegativeInt, -45.67 AS NegativeDec; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-430 - SELECT with decimal precision boundary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_430 AS BEGIN SELECT CAST(123456789012345.6789 AS DECIMAL(19,4)) AS HighPrecisionVal; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-431 - SELECT with empty string
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_431 AS BEGIN SELECT EmployeeID, '' AS EmptyStringField FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-432 - SELECT with Unicode strings
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_432 AS BEGIN SELECT N'Unicode Test: ñ, é, ü, 汉字' AS UnicodeSample; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-433 - SELECT with special characters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_433 AS BEGIN SELECT 'O''Connor' AS EscapedQuote, 'Line1\nLine2' AS LineText; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-434 - SELECT with reserved keywords as identifiers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_434 AS BEGIN SELECT [User], [Group], [Order] FROM SystemAccessLog; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-435 - SELECT with case-sensitive identifiers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_435 AS BEGIN SELECT EmployeeID AS emp_id, EmployeeID AS EMP_ID FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-436 - SELECT with duplicate column names
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_436 AS BEGIN SELECT e.DepartmentID, d.DepartmentID FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-437 - SELECT with long aliases
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_437 AS BEGIN SELECT EmployeeID AS VeryLongColumnIdentifierThatExceedsStandardLengthInSomeLegacyDatabases FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-438 - SELECT with deeply nested expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_438 AS BEGIN SELECT (((Salary + 10) * 2) - (Salary / 2)) + 5 AS DeepExpression FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-439 - SELECT with deeply nested subqueries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_439 AS BEGIN SELECT (SELECT (SELECT (SELECT MAX(Salary) FROM Employees))) AS TripleNestedScalar; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-440 - SELECT with complex parenthesis
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_440 AS BEGIN SELECT EmployeeID FROM Employees WHERE ((DepartmentID = 1 AND (Salary > 50000 OR Status = 'A')) AND (Bonus IS NOT NULL OR Commission > 0)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-441 - SELECT with ambiguous columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_441 AS BEGIN SELECT EmployeeID, DepartmentName FROM Employees INNER JOIN Departments ON Employees.DepartmentID = Departments.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-442 - SELECT with missing table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_442 AS BEGIN SELECT * FROM NonExistentTable_12345; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-443 - SELECT with missing column
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_443 AS BEGIN SELECT NonExistentColumn_999 FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-444 - SELECT with invalid function
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_444 AS BEGIN SELECT NON_EXISTENT_FUNCTION(Salary) FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-445 - SELECT with unsupported syntax
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_445 AS BEGIN SELECT * FROM Employees TABLESAMPLE (10 PERCENT); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-446 - SELECT with mixed SQL Server syntax
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_446 AS BEGIN SELECT TOP 5 Name FROM Employees WITH (NOLOCK) ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-447 - SELECT with multiple statements
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_447 AS BEGIN SELECT EmployeeID FROM Employees; SELECT DepartmentID FROM Departments; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-448 - SELECT with comments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_448 AS BEGIN /* Heading comment */ SELECT EmployeeID -- single line comment
      FROM Employees /* inline comment */ WHERE Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-449 - SELECT with multiline formatting
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_449 AS BEGIN SELECT
          EmployeeID,
          Name,
          Salary
      FROM
          Employees
      WHERE
          DepartmentID = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @edge
  Scenario: SEL-450 - SELECT with nested BEGIN/END
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_450 AS BEGIN BEGIN BEGIN SELECT EmployeeID FROM Employees; END END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result


  @level2 @math_fn @edge
  Scenario: SEL-527 - Integer division truncation vs decimal division
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_527 AS BEGIN SELECT OrderID, ItemsCount / 2 AS IntHalf, ItemsCount / 2.0 AS DecHalf FROM Orders ORDER BY OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @filtering @edge
  Scenario: SEL-528 - Trailing spaces string comparison with TRIM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_528 AS BEGIN SELECT CustomerID, CustomerName FROM Customers WHERE RTRIM(LTRIM(Address)) = '10 Broadway' ORDER BY CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling @edge
  Scenario: SEL-529 - Empty string vs NULL distinction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_529 AS BEGIN SELECT EmployeeID, Name, Notes FROM Employees WHERE Notes = '' OR Notes IS NULL ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @projection @edge
  Scenario: SEL-530 - Duplicate output column aliases in SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_530 AS BEGIN SELECT e.EmployeeID AS IdVal, d.DepartmentID AS IdVal FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @null_handling @edge
  Scenario: SEL-531 - Parameter passed as NULL with fallback logic
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_531 @DepartmentID INT = NULL AS BEGIN SELECT EmployeeID, Name, DepartmentID FROM Employees WHERE (@DepartmentID IS NULL OR DepartmentID = @DepartmentID) ORDER BY EmployeeID; END;
      """
    And runtime parameters {"DepartmentID": null}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @combined
  Scenario: SEL-532 - Multi-table joined report across Employees Departments and Orders
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_532 AS BEGIN SELECT o.OrderID, e.Name, d.DepartmentName, o.TotalAmount FROM Orders o INNER JOIN Employees e ON o.EmployeeID = e.EmployeeID INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY o.OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @null_handling @combined
  Scenario: SEL-533 - Combined CASE COALESCE and NULLIF calculation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_533 AS BEGIN SELECT EmployeeID, CASE WHEN COALESCE(Bonus, 0) > 0 THEN Salary / NULLIF(Bonus, 0) ELSE 0 END AS SalaryToBonusRatio FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @subqueries @combined
  Scenario: SEL-534 - Nested derived table with correlated subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_534 AS BEGIN SELECT dt.DepartmentID, dt.MaxSal, (SELECT COUNT(*) FROM Employees e2 WHERE e2.DepartmentID = dt.DepartmentID AND e2.Salary = dt.MaxSal) AS TopEarnerCount FROM (SELECT DepartmentID, MAX(Salary) AS MaxSal FROM Employees GROUP BY DepartmentID) dt ORDER BY dt.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @combined
  Scenario: SEL-535 - Multiple recursive CTEs in a single query
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_535 AS BEGIN WITH NumSeq AS (SELECT 1 AS N UNION ALL SELECT N + 1 FROM NumSeq WHERE N < 3), FactorSeq AS (SELECT 10 AS F UNION ALL SELECT F + 10 FROM FactorSeq WHERE F < 30) SELECT a.N, b.F FROM NumSeq a CROSS JOIN FactorSeq b ORDER BY a.N, b.F; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
