Feature: JOINs, Subqueries, APPLY, and Set Operators

  @level1 @joins
  Scenario: SEL-008 - SELECT with INNER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_008
      AS
      BEGIN
          SELECT e.EmployeeID, e.Name, d.DepartmentName
          FROM Employees e
          INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @subqueries
  Scenario: SEL-009 - SELECT with IN subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_009
      AS
      BEGIN
          SELECT EmployeeID, Name
          FROM Employees
          WHERE DepartmentID IN (SELECT DepartmentID FROM Departments WHERE Location = 'New York');
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @subqueries
  Scenario: SEL-013 - SELECT with EXISTS subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_013
      AS
      BEGIN
          SELECT d.DepartmentID, d.DepartmentName
          FROM Departments d
          WHERE EXISTS (SELECT 1 FROM Employees e WHERE e.DepartmentID = d.DepartmentID);
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @joins
  Scenario: SEL-014 - SELECT with LEFT JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_014
      AS
      BEGIN
          SELECT e.Name, d.DepartmentName
          FROM Employees e
          LEFT JOIN Departments d ON e.DepartmentID = d.DepartmentID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @set_ops
  Scenario: SEL-015 - SELECT with UNION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_015
      AS
      BEGIN
          SELECT Name FROM FullTimeEmployees
          UNION
          SELECT Name FROM PartTimeEmployees;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @set_ops
  Scenario: SEL-016 - SELECT with UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_016
      AS
      BEGIN
          SELECT Name FROM FullTimeEmployees
          UNION ALL
          SELECT Name FROM PartTimeEmployees;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @joins
  Scenario: SEL-019 - JOIN + CASE WHEN + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_019
      AS
      BEGIN
          SELECT e.EmployeeID, e.Name,
                 CASE WHEN e.Salary >= 50000 THEN 'Senior' ELSE 'Junior' END AS Level,
                 d.DepartmentName
          FROM Employees e
          INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID
          WHERE e.Status = 'Active';
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-131 - SELECT with scalar subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_131 AS BEGIN SELECT EmployeeID, (SELECT MAX(Salary) FROM Employees) AS MaxCoSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-132 - SELECT with multi-row subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_132 AS BEGIN SELECT EmployeeID, Name FROM Employees WHERE DepartmentID IN (SELECT DepartmentID FROM Departments WHERE IsActive = 1); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-133 - SELECT with IN subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_133 AS BEGIN SELECT OrderID FROM Orders WHERE CustomerID IN (SELECT CustomerID FROM Customers WHERE Region = 'North'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-134 - SELECT with NOT IN subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_134 AS BEGIN SELECT CustomerID FROM Customers WHERE CustomerID NOT IN (SELECT CustomerID FROM Orders); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-135 - SELECT with EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_135 AS BEGIN SELECT c.CustomerID FROM Customers c WHERE EXISTS (SELECT 1 FROM Orders o WHERE o.CustomerID = c.CustomerID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-136 - SELECT with NOT EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_136 AS BEGIN SELECT c.CustomerID FROM Customers c WHERE NOT EXISTS (SELECT 1 FROM Orders o WHERE o.CustomerID = c.CustomerID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-137 - SELECT with correlated subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_137 AS BEGIN SELECT e1.EmployeeID, e1.Salary FROM Employees e1 WHERE e1.Salary > (SELECT AVG(e2.Salary) FROM Employees e2 WHERE e2.DepartmentID = e1.DepartmentID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-138 - SELECT with nested subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_138 AS BEGIN SELECT OrderID FROM Orders WHERE CustomerID IN (SELECT CustomerID FROM Customers WHERE City IN (SELECT City FROM RegionalOffices)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-139 - SELECT with subquery in SELECT list
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_139 AS BEGIN SELECT d.DepartmentName, (SELECT COUNT(*) FROM Employees e WHERE e.DepartmentID = d.DepartmentID) AS EmpCount FROM Departments d; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-140 - SELECT with subquery in FROM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_140 AS BEGIN SELECT dt.DeptID, dt.AvgSal FROM (SELECT DepartmentID AS DeptID, AVG(Salary) AS AvgSal FROM Employees GROUP BY DepartmentID) dt; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @subqueries
  Scenario: SEL-141 - SELECT with subquery in WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_141 AS BEGIN SELECT OrderID, TotalAmount FROM Orders WHERE TotalAmount > (SELECT AVG(TotalAmount) FROM Orders); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-146 - SELECT with INNER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_146 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-147 - SELECT with LEFT JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_147 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e LEFT JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-148 - SELECT with RIGHT JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_148 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e RIGHT JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-149 - SELECT with FULL OUTER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_149 AS BEGIN SELECT c.CustomerName, o.OrderID FROM Customers c FULL OUTER JOIN Orders o ON c.CustomerID = o.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-150 - SELECT with CROSS JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_150 AS BEGIN SELECT d.DepartmentName, p.ProductName FROM Departments d CROSS JOIN Products p; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-151 - SELECT with multiple INNER JOINs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_151 AS BEGIN SELECT o.OrderID, c.CustomerName, e.Name FROM Orders o INNER JOIN Customers c ON o.CustomerID = c.CustomerID INNER JOIN Employees e ON o.EmployeeID = e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-152 - SELECT with mixed JOIN types
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_152 AS BEGIN SELECT o.OrderID, c.CustomerName, e.Name FROM Orders o INNER JOIN Customers c ON o.CustomerID = c.CustomerID LEFT JOIN Employees e ON o.EmployeeID = e.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-153 - SELECT with JOIN and multiple conditions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_153 AS BEGIN SELECT a.AccountID, b.LogID FROM Accounts a INNER JOIN Logs b ON a.AccountID = b.AccountID AND a.Region = b.Region; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-154 - SELECT with JOIN and AND
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_154 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID AND d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-155 - SELECT with JOIN and OR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_155 AS BEGIN SELECT a.ID, b.ID FROM TableA a INNER JOIN TableB b ON a.PrimaryRef = b.RefID OR a.SecondaryRef = b.AltRefID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-156 - SELECT with self JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_156 AS BEGIN SELECT e.Name, m.Name AS ManagerName FROM Employees e LEFT JOIN Employees m ON e.ManagerID = m.EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-157 - SELECT with aliases in JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_157 AS BEGIN SELECT emp.Name, dept.DepartmentName FROM Employees AS emp INNER JOIN Departments AS dept ON emp.DepartmentID = dept.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-158 - SELECT with JOIN and WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_158 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.Location = 'Chicago'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-159 - SELECT with JOIN and DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_159 AS BEGIN SELECT DISTINCT d.DepartmentName FROM Departments d INNER JOIN Employees e ON d.DepartmentID = e.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-160 - SELECT with JOIN and ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_160 AS BEGIN SELECT e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY d.DepartmentName ASC, e.Name ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-161 - SELECT with JOIN and GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_161 AS BEGIN SELECT d.DepartmentName, COUNT(e.EmployeeID) AS EmpCount FROM Departments d LEFT JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-162 - SELECT with JOIN and subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_162 AS BEGIN SELECT c.CustomerName, ord.TotalOrders FROM Customers c INNER JOIN (SELECT CustomerID, COUNT(*) AS TotalOrders FROM Orders GROUP BY CustomerID) ord ON c.CustomerID = ord.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins
  Scenario: SEL-163 - SELECT with 3+ table JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_163 AS BEGIN SELECT o.OrderID, c.CustomerName, p.ProductName, s.Quantity FROM Orders o INNER JOIN Customers c ON o.CustomerID = c.CustomerID INNER JOIN Sales s ON o.OrderID = s.OrderID INNER JOIN Products p ON s.ProductID = p.ProductID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-179 - SELECT with UNION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_179 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-180 - SELECT with UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_180 AS BEGIN SELECT City FROM Customers UNION ALL SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-181 - SELECT with INTERSECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_181 AS BEGIN SELECT City FROM Customers INTERSECT SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-182 - SELECT with INTERSECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_182 AS BEGIN SELECT City FROM Customers INTERSECT SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-183 - SELECT with EXCEPT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_183 AS BEGIN SELECT City FROM Customers EXCEPT SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-184 - SELECT with EXCEPT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_184 AS BEGIN SELECT City FROM Customers EXCEPT SELECT City FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-185 - UNION with multiple SELECT statements
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_185 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers UNION SELECT City FROM Warehouses; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-186 - UNION with different source tables
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_186 AS BEGIN SELECT Name AS FullName, 'Employee' AS SourceType FROM Employees UNION SELECT CustomerName AS FullName, 'Customer' AS SourceType FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-187 - UNION with compatible data types
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_187 AS BEGIN SELECT CAST(EmployeeID AS VARCHAR(50)) AS IDVal FROM Employees UNION SELECT OrderNumber AS IDVal FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-188 - UNION with aliases
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_188 AS BEGIN SELECT FirstName AS PersonName FROM Employees UNION SELECT CustomerName AS PersonName FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @set_ops
  Scenario: SEL-275 - SELECT with UNION and NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_275 AS BEGIN SELECT ManagerID FROM Employees UNION SELECT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @subqueries
  Scenario: SEL-382 - Multi-level subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_382 AS BEGIN SELECT CustomerName FROM Customers WHERE CustomerID IN (SELECT CustomerID FROM Orders o WHERE EXISTS (SELECT 1 FROM Sales s WHERE s.OrderID = o.OrderID AND s.UnitPrice > 100)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @subqueries
  Scenario: SEL-383 - Scalar subquery in SELECT list
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_383 AS BEGIN SELECT e.Name, (SELECT d.DepartmentName FROM Departments d WHERE d.DepartmentID = e.DepartmentID) AS DeptName, (SELECT AVG(Salary) FROM Employees) AS CoAvg FROM Employees e; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @joins
  Scenario: SEL-411 - DISTINCT with complex JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_411 AS BEGIN SELECT DISTINCT c.CustomerID, c.CustomerName, d.DepartmentName FROM Customers c INNER JOIN Orders o ON c.CustomerID = o.CustomerID INNER JOIN Employees e ON o.EmployeeID = e.EmployeeID INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE o.Status = 'Shipped'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @joins
  Scenario: SEL-413 - JOIN + subquery + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_413 AS BEGIN SELECT d.DepartmentName, sub.MaxSalary FROM Departments d INNER JOIN (SELECT DepartmentID, MAX(Salary) AS MaxSalary FROM Employees GROUP BY DepartmentID) sub ON d.DepartmentID = sub.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @joins
  Scenario: SEL-414 - JOIN + multiple correlated subqueries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_414 AS BEGIN SELECT e.Name, d.DepartmentName, (SELECT COUNT(*) FROM Orders o WHERE o.EmployeeID = e.EmployeeID) AS OrderCount FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE EXISTS (SELECT 1 FROM Sales s WHERE s.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
