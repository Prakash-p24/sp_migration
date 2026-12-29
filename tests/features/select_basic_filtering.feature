Feature: Basic SELECT, Filtering, Ordering, Arithmetic, and Projection

  @level1 @basic @filtering
  Scenario: SEL-001 - SELECT single value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_001
      AS
      BEGIN
          SELECT 1;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering @parameterized
  Scenario: SEL-002 - SELECT single row with multiple columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_002
          @EmployeeID INT
      AS
      BEGIN
          SELECT EmployeeID, Name, Salary
          FROM Employees
          WHERE EmployeeID = @EmployeeID;
      END;
      """
    And runtime parameters {"EmployeeID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering @parameterized
  Scenario: SEL-003 - SELECT multiple rows with filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_003
          @Department VARCHAR(50)
      AS
      BEGIN
          SELECT EmployeeID, Name, Department
          FROM Employees
          WHERE Department = @Department;
      END;
      """
    And runtime parameters {"Department": "Engineering"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering @parameterized
  Scenario: SEL-005 - SELECT single value with parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_005
          @EmployeeID INT
      AS
      BEGIN
          SELECT Name
          FROM Employees
          WHERE EmployeeID = @EmployeeID;
      END;
      """
    And runtime parameters {"EmployeeID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-006 - SELECT multiple rows without WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_006
      AS
      BEGIN
          SELECT EmployeeID, Name, Salary
          FROM Employees;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-007 - SELECT with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_007
      AS
      BEGIN
          SELECT EmployeeID, Name, Salary
          FROM Employees
          ORDER BY Salary DESC;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-010 - SELECT DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_010
      AS
      BEGIN
          SELECT DISTINCT Department
          FROM Employees;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-021 - SELECT single column
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_021 AS BEGIN SELECT Name FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-022 - SELECT multiple columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_022 AS BEGIN SELECT EmployeeID, Name, Salary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-023 - SELECT all columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_023 AS BEGIN SELECT * FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-024 - SELECT with no WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_024 AS BEGIN SELECT DepartmentID, DepartmentName FROM Departments; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering @parameterized
  Scenario: SEL-025 - SELECT with equality
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_025 @ID INT AS BEGIN SELECT Name FROM Employees WHERE EmployeeID = @ID; END;
      """
    And runtime parameters {"ID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-026 - SELECT with not equal
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_026 AS BEGIN SELECT Name FROM Employees WHERE Status <> 'Terminated'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-027 - SELECT greater than
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_027 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-028 - SELECT less than
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_028 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary < 30000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-029 - SELECT greater than or equal
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_029 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary >= 60000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-030 - SELECT less than or equal
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_030 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary <= 40000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-031 - SELECT with AND
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_031 AS BEGIN SELECT Name FROM Employees WHERE DepartmentID = 1 AND Salary > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-032 - SELECT with OR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_032 AS BEGIN SELECT Name FROM Employees WHERE DepartmentID = 1 OR DepartmentID = 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-033 - SELECT with AND + OR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_033 AS BEGIN SELECT Name FROM Employees WHERE (DepartmentID = 1 OR DepartmentID = 2) AND Salary > 45000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-034 - SELECT with NOT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_034 AS BEGIN SELECT Name FROM Employees WHERE NOT (DepartmentID = 3); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-035 - SELECT with BETWEEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_035 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary BETWEEN 40000 AND 80000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-036 - SELECT with NOT BETWEEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_036 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary NOT BETWEEN 30000 AND 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-037 - SELECT with IN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_037 AS BEGIN SELECT Name FROM Employees WHERE DepartmentID IN (1, 2, 4); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-038 - SELECT with NOT IN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_038 AS BEGIN SELECT Name FROM Employees WHERE DepartmentID NOT IN (3, 5); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-039 - SELECT with LIKE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_039 AS BEGIN SELECT Name FROM Employees WHERE Name LIKE 'John%'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-040 - SELECT with NOT LIKE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_040 AS BEGIN SELECT Name FROM Employees WHERE Name NOT LIKE 'Temp%'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-041 - SELECT with wildcard prefix
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_041 AS BEGIN SELECT Name FROM Employees WHERE Email LIKE '%@domain.com'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-042 - SELECT with wildcard suffix
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_042 AS BEGIN SELECT Name FROM Employees WHERE LastName LIKE 'Mc%'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-043 - SELECT with wildcard middle
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_043 AS BEGIN SELECT ProductName FROM Products WHERE ProductName LIKE '%Pro%'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-044 - SELECT with underscore wildcard
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_044 AS BEGIN SELECT CustomerName FROM Customers WHERE PostalCode LIKE '1000_'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-045 - SELECT with ORDER BY ASC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_045 AS BEGIN SELECT Name, Salary FROM Employees ORDER BY Salary ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-046 - SELECT with ORDER BY DESC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_046 AS BEGIN SELECT Name, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-047 - SELECT with multiple ORDER BY columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_047 AS BEGIN SELECT DepartmentID, Salary, Name FROM Employees ORDER BY DepartmentID ASC, Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-048 - SELECT with DISTINCT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_048 AS BEGIN SELECT DISTINCT DepartmentID FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-049 - SELECT with DISTINCT multiple columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_049 AS BEGIN SELECT DISTINCT DepartmentID, Status FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-050 - SELECT with column alias
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_050 AS BEGIN SELECT Salary AS MonthlyCompensation FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-051 - SELECT with table alias
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_051 AS BEGIN SELECT e.Name FROM Employees AS e; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-052 - SELECT with arithmetic expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_052 AS BEGIN SELECT Name, Salary + 1000 AS AdjustedSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-053 - SELECT with subtraction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_053 AS BEGIN SELECT Name, Salary - 500 AS NetSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-054 - SELECT with multiplication
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_054 AS BEGIN SELECT Name, Salary * 1.10 AS RaisedSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-055 - SELECT with division
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_055 AS BEGIN SELECT Name, Salary / 12 AS MonthlySalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @basic @filtering
  Scenario: SEL-056 - SELECT with concatenation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_056 AS BEGIN SELECT FirstName + ' ' + LastName AS FullName FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-111 - SELECT with large row limit
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_111 AS BEGIN SELECT TOP 1000000 OrderID FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-143 - SELECT with ANY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_143 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary > ANY (SELECT Salary FROM Employees WHERE DepartmentID = 2); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-144 - SELECT with ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_144 AS BEGIN SELECT Name, Salary FROM Employees WHERE Salary > ALL (SELECT Salary FROM Employees WHERE DepartmentID = 1); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-145 - SELECT with multiple subqueries
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_145 AS BEGIN SELECT (SELECT COUNT(*) FROM Customers) AS TotalCust, (SELECT COUNT(*) FROM Orders) AS TotalOrders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-174 - SELECT with multiple aggregates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_174 AS BEGIN SELECT DepartmentID, COUNT(*) AS TotalEmployees, SUM(Salary) AS TotalSalary, AVG(Salary) AS AverageSalary FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-189 - Set operation with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_189 AS BEGIN SELECT City FROM Customers UNION SELECT City FROM Suppliers ORDER BY City ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-190 - Set operation with WHERE per branch
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_190 AS BEGIN SELECT City FROM Customers WHERE Country = 'USA' UNION SELECT City FROM Suppliers WHERE Country = 'Canada'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-212 - SELECT YEAR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_212 AS BEGIN SELECT OrderID, YEAR(OrderDate) AS OrderYear FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-213 - SELECT MONTH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_213 AS BEGIN SELECT OrderID, MONTH(OrderDate) AS OrderMonth FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-214 - SELECT DAY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_214 AS BEGIN SELECT OrderID, DAY(OrderDate) AS OrderDay FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-221 - SELECT with time values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_221 AS BEGIN SELECT CAST(OrderDate AS TIME) AS OrderTimeOnly FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-225 - SELECT with multiple WHEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_225 AS BEGIN SELECT Score, CASE WHEN Score >= 90 THEN 'A' WHEN Score >= 80 THEN 'B' WHEN Score >= 70 THEN 'C' ELSE 'F' END AS Grade FROM Grades; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-226 - SELECT with ELSE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_226 AS BEGIN SELECT Rating, CASE WHEN Rating >= 4 THEN 'Positive' ELSE 'Non-Positive' END AS ReviewCategory FROM Reviews; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-243 - SELECT from temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_243 AS BEGIN SELECT * FROM #LocalTemp; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-245 - SELECT from derived table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_245 AS BEGIN SELECT d.Name FROM (SELECT DepartmentName AS Name FROM Departments) d; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-246 - SELECT with multiple derived tables
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_246 AS BEGIN SELECT d1.ColA, d2.ColB FROM (SELECT 1 AS ColA) d1 CROSS JOIN (SELECT 2 AS ColB) d2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-247 - SELECT with APPLY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_247 AS BEGIN SELECT d.DepartmentName, ca.TopSalary FROM Departments d CROSS APPLY (SELECT MAX(Salary) AS TopSalary FROM Employees e WHERE e.DepartmentID = d.DepartmentID) ca; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-248 - SELECT with OUTER APPLY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_248 AS BEGIN SELECT d.DepartmentName, oa.TopSalary FROM Departments d OUTER APPLY (SELECT MAX(Salary) AS TopSalary FROM Employees e WHERE e.DepartmentID = d.DepartmentID) oa; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-249 - SELECT with ROLLUP
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_249 AS BEGIN SELECT DepartmentID, Status, SUM(Salary) AS TotalSalary FROM Employees GROUP BY ROLLUP (DepartmentID, Status); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-250 - SELECT with CUBE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_250 AS BEGIN SELECT DepartmentID, Status, COUNT(*) AS TotalCount FROM Employees GROUP BY CUBE (DepartmentID, Status); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-251 - SELECT with GROUPING SETS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_251 AS BEGIN SELECT DepartmentID, Status, SUM(Salary) AS TotalSalary FROM Employees GROUP BY GROUPING SETS ((DepartmentID, Status), (DepartmentID), ()); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-252 - SELECT with GROUPING function
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_252 AS BEGIN SELECT DepartmentID, GROUPING(DepartmentID) AS IsDeptTotal, SUM(Salary) AS TotalSalary FROM Employees GROUP BY ROLLUP (DepartmentID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-253 - SELECT with multiple ROLLUP columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_253 AS BEGIN SELECT Region, DepartmentID, Status, SUM(Salary) AS TotalSalary FROM Employees GROUP BY ROLLUP (Region, DepartmentID, Status); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-255 - SELECT with conditional aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_255 AS BEGIN SELECT DepartmentID, SUM(CASE WHEN Status = 'Active' THEN Salary ELSE 0 END) AS ActiveSalary FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-256 - SELECT with filtered aggregate logic
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_256 AS BEGIN SELECT DepartmentID, COUNT(CASE WHEN Salary > 80000 THEN 1 END) AS HighEarnerCount FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-258 - SELECT with nested aggregate query
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_258 AS BEGIN SELECT MAX(DeptTotal) AS MaxDeptPayroll FROM (SELECT DepartmentID, SUM(Salary) AS DeptTotal FROM Employees GROUP BY DepartmentID) sub; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-262 - SELECT with column renaming
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_262 AS BEGIN SELECT EmpID = EmployeeID, EmpName = Name FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-263 - SELECT with schema-qualified table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_263 AS BEGIN SELECT Name FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-264 - SELECT with database-qualified table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_264 AS BEGIN SELECT Name FROM CorpDB.dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-265 - SELECT with quoted identifiers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_265 AS BEGIN SELECT "EmployeeID", "Name" FROM "Employees"; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-266 - SELECT with reserved keyword column
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_266 AS BEGIN SELECT [Order], [User], [Group] FROM SystemTable; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-268 - SELECT with constants
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_268 AS BEGIN SELECT EmployeeID, 'USA' AS CountryCode, 100 AS DefaultBonus FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-269 - SELECT with multiple literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_269 AS BEGIN SELECT 1 AS IntVal, 3.1415 AS FloatVal, 'Text' AS StrVal; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-271 - SELECT with nested function calls
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_271 AS BEGIN SELECT UPPER(SUBSTRING(RTRIM(Name), 1, 4)) AS CodeRef FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-272 - SELECT with multiple expression aliases
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_272 AS BEGIN SELECT Salary * 12 AS AnnualSalary, (Salary * 12) * 0.15 AS EstimatedTax FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-276 - SELECT with empty string
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_276 AS BEGIN SELECT EmployeeID, '' AS BlankField FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-277 - SELECT with Unicode string
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_277 AS BEGIN SELECT CustomerID FROM Customers WHERE CustomerName = N'Müller'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-278 - SELECT with decimal precision
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_278 AS BEGIN SELECT CAST(12345.6789 AS DECIMAL(18,4)) AS PreciseVal; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-279 - SELECT with implicit type conversion
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_279 AS BEGIN SELECT EmployeeID, 'ID: ' + CAST(EmployeeID AS VARCHAR(10)) AS Tag FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @basic @filtering
  Scenario: SEL-280 - SELECT with explicit type conversion
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_280 AS BEGIN SELECT EmployeeID, CAST(HireDate AS DATE) AS PureDate, CONVERT(VARCHAR(20), Salary) AS SalaryStr FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-371 - Complex employee report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_371 AS BEGIN SELECT e.Name, d.DepartmentName, CASE WHEN e.Salary > 70000 THEN 'Exec' ELSE 'Staff' END AS Level FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1 ORDER BY e.Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-372 - Department salary analysis
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_372 AS BEGIN SELECT DepartmentID, COUNT(*) AS Headcount, AVG(Salary) AS MeanSalary FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 2 ORDER BY MeanSalary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-378 - Department with employee threshold
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_378 AS BEGIN SELECT d.DepartmentName, COUNT(e.EmployeeID) AS StaffCount FROM Departments d INNER JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName HAVING COUNT(e.EmployeeID) >= 5; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-379 - Employees without departments
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_379 AS BEGIN SELECT e.Name FROM Employees e LEFT JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.DepartmentID IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-380 - Employees with matching records
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_380 AS BEGIN SELECT e.Name FROM Employees e WHERE EXISTS (SELECT 1 FROM Sales s WHERE s.EmployeeID = e.EmployeeID AND s.Quantity > 5) AND e.Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-381 - Employees without matching records
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_381 AS BEGIN SELECT e.Name FROM Employees e WHERE NOT EXISTS (SELECT 1 FROM Sales s WHERE s.EmployeeID = e.EmployeeID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-386 - Conditional average salary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_386 AS BEGIN SELECT DepartmentID, AVG(CASE WHEN PerformanceRating >= 4 THEN Salary END) AS HighPerfAvg FROM Employees GROUP BY DepartmentID HAVING AVG(CASE WHEN PerformanceRating >= 4 THEN Salary END) > 60000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-387 - Multiple conditional aggregates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_387 AS BEGIN SELECT DepartmentID, SUM(CASE WHEN Role = 'Dev' THEN 1 ELSE 0 END) AS DevCount, SUM(CASE WHEN Role = 'QA' THEN 1 ELSE 0 END) AS QACount FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-388 - Salary range classification
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_388 AS BEGIN SELECT Name, Salary, CASE WHEN Salary BETWEEN 80000 AND 150000 THEN 'High' WHEN Salary BETWEEN 40000 AND 79999 THEN 'Mid' ELSE 'Entry' END AS SalaryBracket FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-396 - Three-table analytical query
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_396 AS BEGIN SELECT c.Region, p.Category, SUM(s.Quantity) AS UnitsSold FROM Customers c INNER JOIN Orders o ON c.CustomerID = o.CustomerID INNER JOIN Sales s ON o.OrderID = s.OrderID INNER JOIN Products p ON s.ProductID = p.ProductID GROUP BY c.Region, p.Category HAVING SUM(s.Quantity) > 100; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-397 - Four-table report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_397 AS BEGIN SELECT c.CustomerName, o.OrderID, p.ProductName, s.UnitPrice * s.Quantity AS TotalLine FROM Customers c INNER JOIN Orders o ON c.CustomerID = o.CustomerID INNER JOIN Sales s ON o.OrderID = s.OrderID INNER JOIN Products p ON s.ProductID = p.ProductID WHERE o.Status = 'Completed' ORDER BY o.OrderDate DESC, TotalLine DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-398 - Multi-branch set query
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_398 AS BEGIN SELECT City, 'North' AS Sector FROM Customers WHERE Region = 'North' UNION ALL SELECT City, 'South' AS Sector FROM Customers WHERE Region = 'South' UNION SELECT City, 'Supplier' AS Sector FROM Suppliers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-399 - Complex set comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_399 AS BEGIN SELECT CustomerID FROM Customers WHERE Region = 'West' INTERSECT SELECT CustomerID FROM Orders WHERE TotalAmount > 1000 EXCEPT SELECT CustomerID FROM Blacklist ORDER BY CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-400 - Paginated analytical report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_400 AS BEGIN SELECT DepartmentID, COUNT(*) AS TotalEmployees, SUM(Salary) AS TotalPayroll FROM Employees GROUP BY DepartmentID HAVING COUNT(*) >= 2 ORDER BY TotalPayroll DESC OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-402 - Monthly salary report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_402 AS BEGIN SELECT DATEPART(year, OrderDate) AS OrdYr, DATEPART(month, OrderDate) AS OrdMo, SUM(TotalAmount) AS MonthlyRevenue FROM Orders GROUP BY DATEPART(year, OrderDate), DATEPART(month, OrderDate) ORDER BY OrdYr, OrdMo; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-412 - DISTINCT with aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_412 AS BEGIN SELECT COUNT(DISTINCT CustomerID) AS UniqueBuyers, SUM(TotalAmount) AS TotalRevenue FROM Orders WHERE Status = 'Delivered'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-415 - Multi-condition nested filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_415 AS BEGIN SELECT Name FROM Employees WHERE (DepartmentID IN (1, 2) OR NOT (Status = 'Terminated')) AND Salary BETWEEN 40000 AND 90000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-416 - Complex expression SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_416 AS BEGIN SELECT Name, '$' + CAST(CAST(ROUND(Salary * 1.085, 2) AS DECIMAL(10,2)) AS VARCHAR(20)) AS FormattedAdjustedSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-417 - String transformation report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_417 AS BEGIN SELECT EmployeeID, CONCAT(UPPER(SUBSTRING(LastName, 1, 3)), '_', REPLACE(Phone, '-', '')) AS EmployeeBarcode FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-418 - Numeric precision scenario
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_418 AS BEGIN SELECT DepartmentID, ROUND(CAST(AVG(Salary) AS DECIMAL(18,4)), 2) AS PreciseAvgSalary FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @basic @filtering
  Scenario: SEL-419 - Mixed data types
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_419 AS BEGIN SELECT EmployeeID, Name + ' (' + CAST(EmployeeID AS VARCHAR(10)) + ')' AS Label, HireDate, DATEDIFF(year, HireDate, GETDATE()) AS YearsTenure, Salary * 1.1 AS NextYearSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
