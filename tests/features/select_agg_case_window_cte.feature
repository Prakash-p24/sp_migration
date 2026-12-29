Feature: Aggregations, GROUP BY, Conditional Logic, Window Functions, and CTEs

  @level1 @aggregation
  Scenario: SEL-004 - SELECT scalar COUNT aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_004
      AS
      BEGIN
          SELECT COUNT(*) FROM Employees;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @aggregation
  Scenario: SEL-011 - SELECT with GROUP BY and COUNT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_011
      AS
      BEGIN
          SELECT Department, COUNT(*) AS TotalEmployees
          FROM Employees
          GROUP BY Department;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @conditional @parameterized
  Scenario: SEL-017 - CASE WHEN + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_017
          @Department VARCHAR(50)
      AS
      BEGIN
          SELECT EmployeeID, Name,
                 CASE WHEN Salary >= 50000 THEN 'High' ELSE 'Low' END AS SalaryGrade
          FROM Employees
          WHERE Department = @Department;
      END;
      """
    And runtime parameters {"Department": "Engineering"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @conditional
  Scenario: SEL-018 - CASE WHEN + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_018
      AS
      BEGIN
          SELECT EmployeeID, Name,
                 CASE WHEN Salary >= 50000 THEN 'High' ELSE 'Low' END AS SalaryGrade
          FROM Employees
          ORDER BY Salary DESC;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @aggregation
  Scenario: SEL-020 - GROUP BY + HAVING + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_sel_020
      AS
      BEGIN
          SELECT Department, COUNT(*) AS TotalEmployees
          FROM Employees
          GROUP BY Department
          HAVING COUNT(*) > 5
          ORDER BY TotalEmployees DESC;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-059 - SELECT with NULL in CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_059 AS BEGIN SELECT Name, CASE WHEN ManagerID IS NULL THEN 'Top Manager' ELSE 'Staff' END AS RoleTitle FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-090 - SELECT COUNT(*)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_090 AS BEGIN SELECT COUNT(*) AS TotalEmployees FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-091 - SELECT COUNT(column)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_091 AS BEGIN SELECT COUNT(ManagerID) AS AssignedManagers FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-092 - SELECT COUNT(DISTINCT column)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_092 AS BEGIN SELECT COUNT(DISTINCT DepartmentID) AS ActiveDepts FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-093 - SELECT SUM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_093 AS BEGIN SELECT SUM(Salary) AS TotalPayroll FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-094 - SELECT AVG
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_094 AS BEGIN SELECT AVG(Salary) AS AvgPayroll FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-098 - SELECT aggregate without GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_098 AS BEGIN SELECT SUM(TotalAmount) AS TotalRevenue FROM Orders WHERE Status = 'Completed'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-099 - SELECT aggregate with GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_099 AS BEGIN SELECT DepartmentID, SUM(Salary) AS DeptPayroll FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-112 - SELECT with ROW_NUMBER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_112 AS BEGIN SELECT EmployeeID, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS RowNum FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-113 - SELECT with RANK
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_113 AS BEGIN SELECT EmployeeID, RANK() OVER (ORDER BY Salary DESC) AS SalRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-114 - SELECT with DENSE_RANK
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_114 AS BEGIN SELECT EmployeeID, DENSE_RANK() OVER (ORDER BY Salary DESC) AS DenseSalRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-115 - SELECT with NTILE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_115 AS BEGIN SELECT CustomerID, NTILE(4) OVER (ORDER BY TotalSpent DESC) AS Quartile FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-116 - ROW_NUMBER with PARTITION BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_116 AS BEGIN SELECT EmployeeID, DepartmentID, ROW_NUMBER() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS DeptRowNum FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-117 - RANK with PARTITION BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_117 AS BEGIN SELECT EmployeeID, DepartmentID, RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS DeptRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-118 - Window function with multiple sort columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_118 AS BEGIN SELECT EmployeeID, ROW_NUMBER() OVER (ORDER BY DepartmentID ASC, Salary DESC) AS SequenceNum FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-119 - Window function with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_119 AS BEGIN SELECT OrderID, OrderDate, TotalAmount, ROW_NUMBER() OVER (ORDER BY OrderDate ASC) AS OrderSeq FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-120 - Window function without partition
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_120 AS BEGIN SELECT EmployeeID, Salary, DENSE_RANK() OVER (ORDER BY Salary DESC) AS GlobalRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-121 - SELECT with LAG
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_121 AS BEGIN SELECT OrderID, OrderDate, LAG(OrderDate, 1) OVER (ORDER BY OrderDate) AS PrevOrderDate FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-122 - SELECT with LEAD
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_122 AS BEGIN SELECT OrderID, OrderDate, LEAD(OrderDate, 1) OVER (ORDER BY OrderDate) AS NextOrderDate FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-123 - SELECT with FIRST_VALUE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_123 AS BEGIN SELECT EmployeeID, DepartmentID, FIRST_VALUE(Salary) OVER (PARTITION BY DepartmentID ORDER BY HireDate) AS FirstHireSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-124 - SELECT with LAST_VALUE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_124 AS BEGIN SELECT EmployeeID, DepartmentID, LAST_VALUE(Salary) OVER (PARTITION BY DepartmentID ORDER BY HireDate ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) AS LastHireSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-125 - SELECT with SUM OVER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_125 AS BEGIN SELECT OrderID, TotalAmount, SUM(TotalAmount) OVER (ORDER BY OrderDate) AS RunningRevenue FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-126 - SELECT with AVG OVER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_126 AS BEGIN SELECT OrderID, TotalAmount, AVG(TotalAmount) OVER (ORDER BY OrderDate ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) AS MovingAvg FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-127 - Window function with ROWS frame
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_127 AS BEGIN SELECT OrderID, SUM(TotalAmount) OVER (ORDER BY OrderID ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) AS WindowTotal FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-128 - Window function with RANGE frame
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_128 AS BEGIN SELECT OrderID, TotalAmount, SUM(TotalAmount) OVER (ORDER BY OrderDate RANGE UNBOUNDED PRECEDING) AS RangeRunningTotal FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-129 - Multiple window functions in one SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_129 AS BEGIN SELECT EmployeeID, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS RN, RANK() OVER (ORDER BY Salary DESC) AS RK FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @window
  Scenario: SEL-130 - Window function with filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_130 AS BEGIN WITH RankedEmployees AS (SELECT EmployeeID, Salary, DENSE_RANK() OVER (ORDER BY Salary DESC) AS Drk FROM Employees) SELECT EmployeeID, Salary FROM RankedEmployees WHERE Drk <= 3; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-142 - SELECT with subquery in HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_142 AS BEGIN SELECT DepartmentID, SUM(Salary) AS TotalSal FROM Employees GROUP BY DepartmentID HAVING SUM(Salary) > (SELECT AVG(Salary) * 5 FROM Employees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-164 - SELECT with simple GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_164 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-165 - SELECT with multiple GROUP BY columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_165 AS BEGIN SELECT DepartmentID, Status, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID, Status; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-166 - SELECT with HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_166 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 5; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-175 - SELECT with HAVING and multiple conditions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_175 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt, SUM(Salary) AS Tot FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 2 AND SUM(Salary) > 100000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-176 - SELECT with HAVING and subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_176 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > (SELECT AVG(DeptCount) FROM (SELECT COUNT(*) AS DeptCount FROM Employees GROUP BY DepartmentID) sub); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-177 - SELECT with GROUP BY expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_177 AS BEGIN SELECT DATEPART(year, OrderDate) AS OrdYear, COUNT(*) AS Cnt FROM Orders GROUP BY DATEPART(year, OrderDate); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-178 - SELECT with GROUP BY and NULL values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_178 AS BEGIN SELECT ManagerID, COUNT(*) AS ReportCount FROM Employees GROUP BY ManagerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-194 - SELECT with simple CTE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_194 AS BEGIN WITH ActiveDept AS (SELECT DepartmentID, DepartmentName FROM Departments WHERE IsActive = 1) SELECT * FROM ActiveDept; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-195 - SELECT with CTE + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_195 AS BEGIN WITH HighSal AS (SELECT EmployeeID, Salary FROM Employees) SELECT * FROM HighSal WHERE Salary > 75000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-197 - SELECT with multiple CTEs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_197 AS BEGIN WITH CTE1 AS (SELECT CustomerID FROM Customers WHERE Region = 'North'), CTE2 AS (SELECT OrderID, CustomerID FROM Orders WHERE Status = 'Shipped') SELECT CTE2.OrderID FROM CTE2 INNER JOIN CTE1 ON CTE2.CustomerID = CTE1.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-198 - SELECT with dependent CTEs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_198 AS BEGIN WITH AllSales AS (SELECT CustomerID, TotalAmount FROM Orders), BigSales AS (SELECT CustomerID, TotalAmount FROM AllSales WHERE TotalAmount > 1000) SELECT CustomerID, COUNT(*) AS BigCount FROM BigSales GROUP BY CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-200 - SELECT with CTE + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_200 AS BEGIN WITH SortedEmp AS (SELECT EmployeeID, Salary FROM Employees) SELECT * FROM SortedEmp ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-201 - SELECT with CTE + subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_201 AS BEGIN WITH AvgDept AS (SELECT DepartmentID, AVG(Salary) AS MeanSal FROM Employees GROUP BY DepartmentID) SELECT DepartmentID FROM AvgDept WHERE MeanSal > (SELECT AVG(Salary) FROM Employees); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized
  Scenario: SEL-202 - SELECT with recursive CTE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_202 @RootID INT AS BEGIN WITH Hierarchy AS (SELECT EmployeeID, ManagerID, 0 AS Depth FROM Employees WHERE EmployeeID = @RootID UNION ALL SELECT e.EmployeeID, e.ManagerID, h.Depth + 1 FROM Employees e INNER JOIN Hierarchy h ON e.ManagerID = h.EmployeeID) SELECT * FROM Hierarchy; END;
      """
    And runtime parameters {"RootID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized
  Scenario: SEL-203 - Recursive CTE with termination condition
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_203 @MaxLoops INT AS BEGIN WITH NumberGen AS (SELECT 1 AS N UNION ALL SELECT N + 1 FROM NumberGen WHERE N < @MaxLoops) SELECT N FROM NumberGen; END;
      """
    And runtime parameters {"MaxLoops": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized
  Scenario: SEL-204 - Recursive CTE with multiple columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_204 @StartID INT AS BEGIN WITH PartTree AS (SELECT PartID, SubPartID, Quantity FROM BillOfMaterials WHERE PartID = @StartID UNION ALL SELECT b.PartID, b.SubPartID, p.Quantity * b.Quantity FROM BillOfMaterials b INNER JOIN PartTree p ON b.PartID = p.SubPartID) SELECT * FROM PartTree; END;
      """
    And runtime parameters {"StartID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-223 - SELECT with simple CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_223 AS BEGIN SELECT Status, CASE Status WHEN 'A' THEN 'Active' WHEN 'P' THEN 'Pending' ELSE 'Other' END AS StatusDesc FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-224 - SELECT with searched CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_224 AS BEGIN SELECT Salary, CASE WHEN Salary >= 100000 THEN 'Executive' WHEN Salary >= 60000 THEN 'Mid' ELSE 'Entry' END AS Band FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-227 - SELECT with nested CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_227 AS BEGIN SELECT DepartmentID, Salary, CASE WHEN DepartmentID = 1 THEN CASE WHEN Salary > 80000 THEN 'Exec' ELSE 'Staff' END ELSE 'Other' END AS Cat FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional @parameterized
  Scenario: SEL-230 - SELECT with CASE in WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_230 @RoleType VARCHAR(20) AS BEGIN SELECT Name FROM Employees WHERE (CASE WHEN @RoleType = 'Senior' THEN 70000 ELSE 40000 END) <= Salary; END;
      """
    And runtime parameters {"RoleType": "Senior"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional @parameterized
  Scenario: SEL-231 - SELECT with CASE in ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_231 @SortMode INT AS BEGIN SELECT Name, Salary, HireDate FROM Employees ORDER BY CASE WHEN @SortMode = 1 THEN Salary END DESC, CASE WHEN @SortMode = 2 THEN HireDate END ASC; END;
      """
    And runtime parameters {"SortMode": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-232 - SELECT with CASE in GROUP BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_232 AS BEGIN SELECT CASE WHEN Salary >= 60000 THEN 'High' ELSE 'Standard' END AS Tier, COUNT(*) AS Cnt FROM Employees GROUP BY CASE WHEN Salary >= 60000 THEN 'High' ELSE 'Standard' END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-233 - SELECT with multiple CASE expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_233 AS BEGIN SELECT Name, CASE WHEN Salary > 50000 THEN 'WellPaid' ELSE 'LowPaid' END AS PayTier, CASE WHEN DepartmentID = 1 THEN 'HQ' ELSE 'Branch' END AS LocTier FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-234 - SELECT with CASE and aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_234 AS BEGIN SELECT DepartmentID, CASE WHEN AVG(Salary) > 70000 THEN 'HighCost' ELSE 'StandardCost' END AS CostTier FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: SEL-235 - SELECT with CASE using AND/OR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_235 AS BEGIN SELECT Name, CASE WHEN DepartmentID = 1 AND Salary > 60000 THEN 'HQ-Leader' WHEN DepartmentID = 2 OR Salary > 90000 THEN 'Special' ELSE 'General' END AS Designation FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @aggregation
  Scenario: SEL-257 - SELECT with multiple HAVING expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_257 AS BEGIN SELECT DepartmentID, COUNT(*) AS Cnt, AVG(Salary) AS AvgSal FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 2 AND AVG(Salary) > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-259 - SELECT with table hints
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_259 AS BEGIN SELECT Name FROM Employees WITH (NOLOCK); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-260 - SELECT with locking hints
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_260 AS BEGIN SELECT Name FROM Employees WITH (ROWLOCK); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-261 - SELECT with WITH hint syntax
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_261 AS BEGIN SELECT OrderID FROM Orders WITH (HOLDLOCK, UPDLOCK); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @cte
  Scenario: SEL-267 - SELECT with special characters in identifier
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_267 AS BEGIN SELECT [First Name], [Salary $] FROM [Staff-List]; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-350 - CTE + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_350 AS BEGIN WITH ActiveEmp AS (SELECT EmployeeID, Salary FROM Employees WHERE Status = 'Active') SELECT * FROM ActiveEmp WHERE Salary > 60000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-355 - CTE + subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_355 AS BEGIN WITH HighSalary AS (SELECT EmployeeID, Salary FROM Employees WHERE Salary > (SELECT AVG(Salary) FROM Employees)) SELECT * FROM HighSalary; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-357 - CTE + CASE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_357 AS BEGIN WITH EvaluatedEmp AS (SELECT Name, CASE WHEN Salary > 60000 THEN 'High' ELSE 'Standard' END AS Grade FROM Employees) SELECT * FROM EvaluatedEmp; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-358 - CTE + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_358 AS BEGIN WITH DeptAgg AS (SELECT DepartmentID, AVG(Salary) AS AvgSal FROM Employees GROUP BY DepartmentID) SELECT * FROM DeptAgg WHERE AvgSal > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-359 - CTE + pagination
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_359 AS BEGIN WITH OrderedOrders AS (SELECT OrderID, OrderDate, ROW_NUMBER() OVER (ORDER BY OrderDate DESC) AS RowNum FROM Orders) SELECT OrderID, OrderDate FROM OrderedOrders WHERE RowNum BETWEEN 1 AND 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-360 - ROW_NUMBER + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_360 AS BEGIN WITH Ranked AS (SELECT EmployeeID, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS Rn FROM Employees) SELECT * FROM Ranked WHERE Rn <= 5; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-361 - ROW_NUMBER + PARTITION BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_361 AS BEGIN SELECT EmployeeID, DepartmentID, ROW_NUMBER() OVER (PARTITION BY DepartmentID ORDER BY HireDate) AS DeptSeq FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-362 - ROW_NUMBER + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_362 AS BEGIN SELECT Name, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS RankNum FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-363 - RANK + PARTITION BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_363 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS SalRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-364 - DENSE_RANK + WHERE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_364 AS BEGIN WITH RankedStaff AS (SELECT EmployeeID, DepartmentID, Salary, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS Drk FROM Employees) SELECT * FROM RankedStaff WHERE Drk <= 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-367 - Window function + aggregate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_367 AS BEGIN SELECT DepartmentID, SUM(Salary) AS DeptTotal, RANK() OVER (ORDER BY SUM(Salary) DESC) AS PayrollRank FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-368 - LAG + LEAD
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_368 AS BEGIN SELECT OrderID, OrderDate, LAG(OrderDate, 1) OVER (ORDER BY OrderDate) AS PriorDate, LEAD(OrderDate, 1) OVER (ORDER BY OrderDate) AS NextDate FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-369 - Window functions + multiple sort columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_369 AS BEGIN SELECT EmployeeID, ROW_NUMBER() OVER (ORDER BY DepartmentID ASC, Salary DESC, HireDate ASC) AS ComplexSeq FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-370 - Window + WHERE + ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_370 AS BEGIN WITH WinData AS (SELECT EmployeeID, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS Rn FROM Employees WHERE Status = 'Active') SELECT * FROM WinData ORDER BY Rn ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-373 - Employee ranking by department
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_373 AS BEGIN SELECT e.Name, d.DepartmentName, ROW_NUMBER() OVER (PARTITION BY e.DepartmentID ORDER BY e.Salary DESC) AS DeptPos FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation
  Scenario: SEL-377 - Employee and department summary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_377 AS BEGIN SELECT d.DepartmentName, COUNT(e.EmployeeID) AS TotalStaff, ISNULL(AVG(e.Salary), 0) AS AvgSal FROM Departments d LEFT JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @conditional
  Scenario: SEL-384 - Complex CASE categorization
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_384 AS BEGIN SELECT Name, CASE WHEN ManagerID IS NULL THEN 'Top Exec' ELSE CASE WHEN Salary >= 80000 THEN 'Senior Lead' ELSE 'Team Member' END END AS Tier FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation
  Scenario: SEL-385 - Conditional department summary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_385 AS BEGIN SELECT DepartmentID, SUM(CASE WHEN Status = 'FullTime' THEN Salary ELSE 0 END) AS FTSalary, COUNT(CASE WHEN Status = 'PartTime' THEN 1 END) AS PTCount FROM Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte
  Scenario: SEL-391 - Multi-CTE report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_391 AS BEGIN WITH CTE1 AS (SELECT DepartmentID, COUNT(*) AS Headcount FROM Employees GROUP BY DepartmentID), CTE2 AS (SELECT DepartmentID, SUM(Salary) AS TotalSal FROM Employees GROUP BY DepartmentID) SELECT d.DepartmentName, c1.Headcount, c2.TotalSal FROM Departments d INNER JOIN CTE1 c1 ON d.DepartmentID = c1.DepartmentID INNER JOIN CTE2 c2 ON d.DepartmentID = c2.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte
  Scenario: SEL-392 - Recursive employee hierarchy
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_392 AS BEGIN WITH OrgHierarchy AS (SELECT EmployeeID, ManagerID, 1 AS TierLevel FROM Employees WHERE ManagerID IS NULL UNION ALL SELECT e.EmployeeID, e.ManagerID, o.TierLevel + 1 FROM Employees e INNER JOIN OrgHierarchy o ON e.ManagerID = o.EmployeeID) SELECT * FROM OrgHierarchy; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte
  Scenario: SEL-393 - Recursive hierarchy with filters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_393 AS BEGIN WITH OrgTree AS (SELECT EmployeeID, ManagerID, 0 AS Depth FROM Employees WHERE EmployeeID = 1 UNION ALL SELECT e.EmployeeID, e.ManagerID, o.Depth + 1 FROM Employees e INNER JOIN OrgTree o ON e.ManagerID = o.EmployeeID WHERE o.Depth < 5) SELECT ot.EmployeeID, ot.Depth, d.DepartmentName FROM OrgTree ot INNER JOIN Employees emp ON ot.EmployeeID = emp.EmployeeID INNER JOIN Departments d ON emp.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-394 - CTE + window ranking
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_394 AS BEGIN WITH NumberedOrders AS (SELECT CustomerID, OrderID, TotalAmount, ROW_NUMBER() OVER (PARTITION BY CustomerID ORDER BY TotalAmount DESC) AS OrderRank FROM Orders) SELECT * FROM NumberedOrders WHERE OrderRank <= 2; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte
  Scenario: SEL-395 - CTE + multiple set operations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_395 AS BEGIN WITH PoolA AS (SELECT CustomerID FROM Orders WHERE Status = 'Shipped' UNION SELECT CustomerID FROM Invoices), PoolB AS (SELECT CustomerID FROM Defaulters) SELECT CustomerID FROM PoolA EXCEPT SELECT CustomerID FROM PoolB; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation
  Scenario: SEL-401 - Date-based employee summary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_401 AS BEGIN SELECT YEAR(HireDate) AS HireYear, COUNT(*) AS TotalHires, AVG(Salary) AS MeanSalary FROM Employees WHERE HireDate >= '2020-01-01' GROUP BY YEAR(HireDate); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-404 - Running salary total
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_404 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, SUM(Salary) OVER (PARTITION BY DepartmentID ORDER BY HireDate) AS DeptRunningPayroll FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation
  Scenario: SEL-405 - Running employee count
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_405 AS BEGIN SELECT EmployeeID, DepartmentID, HireDate, COUNT(*) OVER (PARTITION BY DepartmentID ORDER BY HireDate ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS SeniorityRank FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-406 - Previous salary comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_406 AS BEGIN SELECT EmployeeID, Salary, LAG(Salary, 1) OVER (ORDER BY HireDate) AS PriorSalary, Salary - LAG(Salary, 1) OVER (ORDER BY HireDate) AS SalaryDelta FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-407 - Next record analysis
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_407 AS BEGIN SELECT OrderID, OrderDate, LEAD(OrderDate, 1) OVER (ORDER BY OrderDate) AS NextOrderDate, CASE WHEN DATEDIFF(day, OrderDate, LEAD(OrderDate, 1) OVER (ORDER BY OrderDate)) > 30 THEN 'Lapsed' ELSE 'Active' END AS FollowUpCategory FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-408 - Ranking and aggregate report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_408 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, RANK() OVER (ORDER BY Salary DESC) AS GlobalRank, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS DeptDenseRank, AVG(Salary) OVER (PARTITION BY DepartmentID) AS DeptMeanSal FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-409 - Window frame calculation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_409 AS BEGIN SELECT OrderID, TotalAmount, AVG(TotalAmount) OVER (ORDER BY OrderDate ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING) AS CenteredMovingAvg FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-410 - Multiple window calculations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_410 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS Rn, RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS Rk, SUM(Salary) OVER (PARTITION BY DepartmentID) AS DeptTotalPayroll FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-420 - Large analytical SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_420 AS BEGIN WITH SalesBase AS (SELECT o.OrderID, o.CustomerID, o.TotalAmount, o.OrderDate, c.Region FROM Orders o INNER JOIN Customers c ON o.CustomerID = c.CustomerID) SELECT Region, COUNT(*) AS TotalOrders, SUM(TotalAmount) AS TotalSales, RANK() OVER (ORDER BY SUM(TotalAmount) DESC) AS RegionSalesRank FROM SalesBase GROUP BY Region HAVING COUNT(*) >= 5 ORDER BY TotalSales DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-486 - CTE with explicit column alias list
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_486 AS BEGIN WITH EmpView (EmpCode, FullName, MonthlyPay) AS (SELECT EmployeeID, Name, Salary / 12 FROM Employees WHERE Status = 'Active') SELECT EmpCode, FullName, MonthlyPay FROM EmpView ORDER BY EmpCode ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte
  Scenario: SEL-487 - Chained CTEs (CTE2 depends on CTE1)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_487 AS BEGIN WITH ActiveEmp AS (SELECT EmployeeID, DepartmentID, Salary FROM Employees WHERE Status = 'Active'), DeptPay AS (SELECT DepartmentID, SUM(Salary) AS TotalPay FROM ActiveEmp GROUP BY DepartmentID) SELECT DepartmentID, TotalPay FROM DeptPay ORDER BY TotalPay DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @joins
  Scenario: SEL-488 - Multiple independent CTEs joined together
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_488 AS BEGIN WITH DeptCounts AS (SELECT DepartmentID, COUNT(*) AS EmpCnt FROM Employees GROUP BY DepartmentID), DeptNames AS (SELECT DepartmentID, DepartmentName FROM Departments) SELECT n.DepartmentName, c.EmpCnt FROM DeptNames n INNER JOIN DeptCounts c ON n.DepartmentID = c.DepartmentID ORDER BY c.EmpCnt DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @joins
  Scenario: SEL-489 - CTE joined with physical table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_489 AS BEGIN WITH TopDept AS (SELECT DepartmentID, MAX(Salary) AS MaxSal FROM Employees GROUP BY DepartmentID) SELECT d.DepartmentName, t.MaxSal FROM TopDept t INNER JOIN Departments d ON t.DepartmentID = d.DepartmentID ORDER BY t.MaxSal DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @null_handling
  Scenario: SEL-490 - CTE with LEFT JOIN and COALESCE fallback
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_490 AS BEGIN WITH ActiveTotals AS (SELECT DepartmentID, SUM(Salary) AS DeptSum FROM Employees WHERE Status = 'Active' GROUP BY DepartmentID) SELECT d.DepartmentName, COALESCE(a.DeptSum, 0) AS ActivePayroll FROM Departments d LEFT JOIN ActiveTotals a ON d.DepartmentID = a.DepartmentID ORDER BY d.DepartmentName ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @aggregation
  Scenario: SEL-491 - CTE with GROUP BY and HAVING threshold
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_491 AS BEGIN WITH EngOrders AS (SELECT CustomerID, TotalAmount FROM Orders WHERE Status <> 'Cancelled') SELECT CustomerID, COUNT(*) AS OrdCnt, SUM(TotalAmount) AS OrdSum FROM EngOrders GROUP BY CustomerID HAVING SUM(TotalAmount) > 1000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @window
  Scenario: SEL-492 - CTE top-2 earners per department via DENSE_RANK
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_492 AS BEGIN WITH Ranked AS (SELECT EmployeeID, DepartmentID, Salary, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS SalRank FROM Employees) SELECT EmployeeID, DepartmentID, Salary FROM Ranked WHERE SalRank <= 2 ORDER BY DepartmentID ASC, Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @window
  Scenario: SEL-493 - CTE computing LAG salary delta per department
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_493 AS BEGIN WITH SalHistory AS (SELECT EmployeeID, DepartmentID, Salary, LAG(Salary) OVER (PARTITION BY DepartmentID ORDER BY Salary ASC) AS PrevSalary FROM Employees) SELECT EmployeeID, Salary, COALESCE(Salary - PrevSalary, 0) AS SalaryStep FROM SalHistory ORDER BY EmployeeID ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized
  Scenario: SEL-494 - Recursive CTE parameterized number sequence
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_494 @MaxVal INT AS BEGIN WITH SeqCTE AS (SELECT 1 AS Num UNION ALL SELECT Num + 1 FROM SeqCTE WHERE Num < @MaxVal) SELECT Num FROM SeqCTE ORDER BY Num ASC; END;
      """
    And runtime parameters {"MaxVal": 5}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte
  Scenario: SEL-495 - Recursive CTE org chart hierarchy levels
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_495 AS BEGIN WITH EmpTree AS (SELECT EmployeeID, Name, ManagerID, 0 AS Lvl FROM Employees WHERE ManagerID IS NULL UNION ALL SELECT e.EmployeeID, e.Name, e.ManagerID, t.Lvl + 1 FROM Employees e INNER JOIN EmpTree t ON e.ManagerID = t.EmployeeID) SELECT EmployeeID, Name, Lvl FROM EmpTree ORDER BY Lvl ASC, EmployeeID ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @parameterized
  Scenario: SEL-496 - Recursive CTE bill of materials explosion
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_496 @RootPart INT AS BEGIN WITH BomCTE AS (SELECT PartID, SubPartID, Quantity FROM BillOfMaterials WHERE PartID = @RootPart UNION ALL SELECT b.PartID, b.SubPartID, c.Quantity * b.Quantity FROM BillOfMaterials b INNER JOIN BomCTE c ON b.PartID = c.SubPartID) SELECT PartID, SubPartID, Quantity FROM BomCTE; END;
      """
    And runtime parameters {"RootPart": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @set_ops
  Scenario: SEL-497 - CTE combined with UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_497 AS BEGIN WITH FtStaff AS (SELECT Name FROM FullTimeEmployees), PtStaff AS (SELECT Name FROM PartTimeEmployees) SELECT Name FROM FtStaff UNION ALL SELECT Name FROM PtStaff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @set_ops
  Scenario: SEL-498 - CTE combined with EXCEPT set difference
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_498 AS BEGIN WITH CustCities AS (SELECT City FROM Customers), SupCities AS (SELECT City FROM Suppliers) SELECT City FROM CustCities EXCEPT SELECT City FROM SupCities ORDER BY City ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @cte @pagination
  Scenario: SEL-499 - CTE with ORDER BY and OFFSET FETCH pagination
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_499 AS BEGIN WITH HighPaid AS (SELECT EmployeeID, Name, Salary FROM Employees WHERE Salary >= 50000) SELECT EmployeeID, Name, Salary FROM HighPaid ORDER BY Salary DESC OFFSET 1 ROWS FETCH NEXT 3 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @cte @select_into
  Scenario: SEL-500 - CTE materialized into target table via SELECT INTO
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_500 AS BEGIN WITH DeptSummary AS (SELECT DepartmentID, COUNT(*) AS HeadCount, SUM(Salary) AS TotalPay FROM Employees GROUP BY DepartmentID) SELECT DepartmentID, HeadCount, TotalPay INTO DeptSummarySnapshot FROM DeptSummary; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result


  @level3 @aggregation @edge
  Scenario: SEL-517 - Aggregate on empty table returns NULL SUM and zero COUNT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_517 AS BEGIN SELECT COUNT(*) AS RowCnt, SUM(Salary) AS TotalSal FROM ArchiveEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @subqueries @tsql_specific
  Scenario: SEL-518 - SELECT with SOME quantified subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_518 AS BEGIN SELECT EmployeeID, Name, Salary FROM Employees WHERE Salary > SOME (SELECT Salary FROM PartTimeEmployees) ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @window
  Scenario: SEL-519 - Window MIN and MAX OVER partition
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_519 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, MIN(Salary) OVER (PARTITION BY DepartmentID) AS MinDeptSal, MAX(Salary) OVER (PARTITION BY DepartmentID) AS MaxDeptSal FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @window
  Scenario: SEL-520 - Window RANGE BETWEEN frame specification
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_520 AS BEGIN SELECT EmployeeID, DepartmentID, Salary, SUM(Salary) OVER (PARTITION BY DepartmentID ORDER BY Salary ASC RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS RangeRunningTotal FROM Employees ORDER BY DepartmentID, Salary, EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation @tsql_specific
  Scenario: SEL-521 - SELECT with PIVOT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_521 AS BEGIN SELECT Region, [Hardware], [Software] FROM (SELECT Sales.Region, Products.Category, Sales.Amount FROM Sales INNER JOIN Products ON Sales.ProductID = Products.ProductID) src PIVOT (SUM(Amount) FOR Category IN ([Hardware], [Software])) pvt; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: SEL-522 - SELECT with UNPIVOT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_522 AS BEGIN SELECT EmployeeID, MetricType, MetricVal FROM (SELECT EmployeeID, Salary, Bonus FROM Employees WHERE Bonus IS NOT NULL) src UNPIVOT (MetricVal FOR MetricType IN (Salary, Bonus)) unpvt; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @aggregation @combined @tsql_specific
  Scenario: SEL-523 - SELECT with PIVOT and regional aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_523 AS BEGIN SELECT pvt.Region, COALESCE(pvt.[Hardware], 0) + COALESCE(pvt.[Software], 0) AS CombinedTotal FROM (SELECT s.Region, p.Category, s.Amount FROM Sales s INNER JOIN Products p ON s.ProductID = p.ProductID) src PIVOT (SUM(Amount) FOR Category IN ([Hardware], [Software])) pvt; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @string_fn @tsql_specific
  Scenario: SEL-524 - SELECT with FOR XML PATH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_524 AS BEGIN SELECT STUFF((SELECT ', ' + Name FROM Employees WHERE DepartmentID = 10 ORDER BY EmployeeID FOR XML PATH(''), TYPE).value('.', 'NVARCHAR(MAX)'), 1, 2, '') AS DeptRoster; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: SEL-525 - SELECT with FOR JSON PATH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_525 AS BEGIN SELECT EmployeeID, Name, Salary FROM Employees WHERE DepartmentID = 10 ORDER BY EmployeeID FOR JSON PATH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datetime_fn @tsql_specific
  Scenario: SEL-526 - SELECT from temporal table FOR SYSTEM_TIME AS OF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_526 AS BEGIN SELECT EmployeeID, Name, Salary FROM TemporalEmployees FOR SYSTEM_TIME AS OF '2024-01-01 00:00:00' ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
