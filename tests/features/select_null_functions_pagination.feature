Feature: NULL Handling, Built-in Functions, Type Conversion, and Pagination

  @level2 @null_handling
  Scenario: SEL-057 - SELECT with IS NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_057 AS BEGIN SELECT Name FROM Employees WHERE TerminationDate IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-058 - SELECT with IS NOT NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_058 AS BEGIN SELECT Name FROM Employees WHERE ManagerID IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-060 - SELECT with NULL replacement
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_060 AS BEGIN SELECT Name, ISNULL(Commission, 0) AS Comm FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-061 - SELECT with COALESCE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_061 AS BEGIN SELECT CustomerName, COALESCE(Phone, Mobile, 'N/A') AS ContactNumber FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-062 - SELECT with NULLIF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_062 AS BEGIN SELECT EmployeeID, NULLIF(ActualHours, BudgetedHours) AS VarianceHours FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-063 - SELECT NULL as output column
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_063 AS BEGIN SELECT EmployeeID, NULL AS MiddleInitial FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-064 - SELECT with NULL sorting
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_064 AS BEGIN SELECT EmployeeID, Commission FROM Employees ORDER BY Commission ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: SEL-065 - SELECT with nullable column filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_065 AS BEGIN SELECT EmployeeID, Bonus FROM Employees WHERE Bonus > 0 OR Bonus IS NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-066 - SELECT with UPPER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_066 AS BEGIN SELECT UPPER(Name) AS UpperName FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-067 - SELECT with LOWER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_067 AS BEGIN SELECT LOWER(Email) AS LowerEmail FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-068 - SELECT with LEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_068 AS BEGIN SELECT Name, LEN(Name) AS NameLength FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-069 - SELECT with LEFT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_069 AS BEGIN SELECT LEFT(PostalCode, 3) AS AreaPrefix FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-070 - SELECT with RIGHT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_070 AS BEGIN SELECT RIGHT(Phone, 4) AS LastFourDigits FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-071 - SELECT with SUBSTRING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_071 AS BEGIN SELECT SUBSTRING(Name, 1, 5) AS ShortName FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-072 - SELECT with TRIM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_072 AS BEGIN SELECT TRIM(Notes) AS CleanNotes FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-073 - SELECT with LTRIM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_073 AS BEGIN SELECT LTRIM(Address) AS CleanAddress FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-074 - SELECT with RTRIM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_074 AS BEGIN SELECT RTRIM(Address) AS CleanAddress FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-075 - SELECT with REPLACE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_075 AS BEGIN SELECT REPLACE(Phone, '-', '') AS DigitsOnly FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-076 - SELECT with CHARINDEX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_076 AS BEGIN SELECT Email, CHARINDEX('@', Email, 1) AS AtPos FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-077 - SELECT with CONCAT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_077 AS BEGIN SELECT CONCAT(FirstName, ' ', LastName) AS FullName FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-078 - SELECT with CONCAT_WS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_078 AS BEGIN SELECT CONCAT_WS(', ', City, State, Country) AS Location FROM Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: SEL-079 - SELECT with string expression and alias
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_079 AS BEGIN SELECT UPPER(SUBSTRING(Name, 1, 3)) AS CodeKey FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-080 - SELECT with ABS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_080 AS BEGIN SELECT ABS(Balance) AS AbsoluteBalance FROM Accounts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-081 - SELECT with ROUND
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_081 AS BEGIN SELECT ROUND(Salary, 2) AS RoundedSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-082 - SELECT with CEILING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_082 AS BEGIN SELECT CEILING(HoursWorked) AS BilledHours FROM TimeSheets; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-083 - SELECT with FLOOR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_083 AS BEGIN SELECT FLOOR(HoursWorked) AS WholeHours FROM TimeSheets; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-084 - SELECT with POWER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_084 AS BEGIN SELECT BaseVal, POWER(BaseVal, 2) AS SquaredVal FROM Metrics; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-085 - SELECT with SQRT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_085 AS BEGIN SELECT SQRT(Variance) AS StdDevApprox FROM Metrics; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-086 - SELECT with MOD
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_086 AS BEGIN SELECT OrderID, OrderID % 10 AS RemainderBucket FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: SEL-087 - SELECT with multiple math expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_087 AS BEGIN SELECT (UnitPrice * Quantity) * (1 - Discount) AS LineTotal FROM Sales; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-088 - SELECT with CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_088 AS BEGIN SELECT CAST(EmployeeID AS VARCHAR(20)) AS StringID FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-089 - SELECT with CONVERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_089 AS BEGIN SELECT CONVERT(VARCHAR(10), HireDate, 120) AS FormattedHireDate FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-095 - SELECT MIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_095 AS BEGIN SELECT MIN(Salary) AS MinSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-096 - SELECT MAX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_096 AS BEGIN SELECT MAX(Salary) AS MaxSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-097 - SELECT multiple aggregates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_097 AS BEGIN SELECT COUNT(*) AS Cnt, SUM(Salary) AS Tot, AVG(Salary) AS Mean FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-100 - SELECT TOP 1
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_100 AS BEGIN SELECT TOP 1 EmployeeID, Name FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-101 - SELECT TOP N
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_101 AS BEGIN SELECT TOP 10 OrderID, TotalAmount FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-102 - SELECT TOP with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_102 AS BEGIN SELECT TOP 5 ProductID, Price FROM Products ORDER BY Price DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-103 - SELECT TOP with ties
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_103 AS BEGIN SELECT TOP 5 WITH TIES EmployeeID, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-104 - SELECT TOP PERCENT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_104 AS BEGIN SELECT TOP 10 PERCENT CustomerID, TotalSpent FROM Customers ORDER BY TotalSpent DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-105 - SELECT with OFFSET
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_105 AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID OFFSET 10 ROWS; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-107 - SELECT with FETCH FIRST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_107 AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID OFFSET 0 ROWS FETCH NEXT 10 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination @parameterized
  Scenario: SEL-109 - SELECT with dynamic page number and size
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_109 @PageSize INT, @OffsetRows INT AS BEGIN SELECT CustomerID FROM Customers ORDER BY CustomerID OFFSET @OffsetRows ROWS FETCH NEXT @PageSize ROWS ONLY; END;
      """
    And runtime parameters {"OffsetRows": 2, "PageSize": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-110 - SELECT with negative/zero limit inputs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_110 AS BEGIN SELECT TOP 0 EmployeeID FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-205 - SELECT GETDATE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_205 AS BEGIN SELECT GETDATE() AS ServerTime; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-206 - SELECT SYSDATETIME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_206 AS BEGIN SELECT SYSDATETIME() AS PreciseTime; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-207 - SELECT GETUTCDATE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_207 AS BEGIN SELECT GETUTCDATE() AS UtcNow; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-208 - SELECT DATEADD
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_208 AS BEGIN SELECT OrderID, DATEADD(day, 7, OrderDate) AS DeliveryDueDate FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-209 - SELECT DATEDIFF
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_209 AS BEGIN SELECT OrderID, DATEDIFF(day, OrderDate, ShippedDate) AS ProcessingDays FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-210 - SELECT DATEPART
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_210 AS BEGIN SELECT OrderID, DATEPART(quarter, OrderDate) AS OrderQuarter FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-211 - SELECT DATENAME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_211 AS BEGIN SELECT OrderID, DATENAME(weekday, OrderDate) AS DayName FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-215 - SELECT date comparison
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_215 AS BEGIN SELECT OrderID FROM Orders WHERE OrderDate >= '2023-01-01'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-216 - SELECT date range with BETWEEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_216 AS BEGIN SELECT OrderID FROM Orders WHERE OrderDate BETWEEN '2023-01-01' AND '2023-12-31'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-217 - SELECT date with ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_217 AS BEGIN SELECT OrderID, OrderDate FROM Orders ORDER BY OrderDate DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-218 - SELECT date calculation expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_218 AS BEGIN SELECT OrderID, DATEDIFF(day, OrderDate, DATEADD(month, 1, OrderDate)) AS MonthLength FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-219 - SELECT with leap date
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_219 AS BEGIN SELECT OrderID FROM Orders WHERE OrderDate = '2024-02-29'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-220 - SELECT with month-end date
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_220 AS BEGIN SELECT EOMONTH(OrderDate) AS EndOfMonth FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: SEL-222 - SELECT with datetimeoffset
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_222 AS BEGIN SELECT TODATETIMEOFFSET(GETDATE(), 330) AS LocalizedTime; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @pagination
  Scenario: SEL-374 - Top salary per department
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_374 AS BEGIN WITH Ranked AS (SELECT e.Name, e.DepartmentID, e.Salary, ROW_NUMBER() OVER (PARTITION BY e.DepartmentID ORDER BY e.Salary DESC) AS Rn FROM Employees e) SELECT Name, DepartmentID, Salary FROM Ranked WHERE Rn = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @pagination
  Scenario: SEL-375 - Top N employees
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_375 AS BEGIN SELECT TOP 5 Name, Salary FROM Employees WHERE Status = 'Active' ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @pagination
  Scenario: SEL-376 - Top N per group
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_376 AS BEGIN WITH Ranked AS (SELECT EmployeeID, DepartmentID, Salary, DENSE_RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS Drk FROM Employees) SELECT * FROM Ranked WHERE Drk <= 3; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @null_handling
  Scenario: SEL-389 - NULL-safe employee report
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_389 AS BEGIN SELECT e.Name, COALESCE(d.DepartmentName, 'No Dept') AS Dept, CASE WHEN ISNULL(e.Bonus, 0) > 0 THEN 'HasBonus' ELSE 'BaseOnly' END AS PayType FROM Employees e LEFT JOIN Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @null_handling
  Scenario: SEL-390 - NULL-safe aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_390 AS BEGIN SELECT ISNULL(d.DepartmentName, 'Unallocated') AS Dept, SUM(ISNULL(e.Salary, 0)) AS Payroll FROM Departments d FULL OUTER JOIN Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentName; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datetime_fn
  Scenario: SEL-403 - Conditional date filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_403 AS BEGIN SELECT OrderID, OrderDate, CASE WHEN DATEDIFF(day, OrderDate, ShippedDate) <= 2 THEN 'Fast' ELSE 'Normal' END AS ShippingSpeed FROM Orders WHERE OrderDate >= DATEADD(month, -6, GETDATE()); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-451 - Data type CAST INT and BIGINT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_451 AS BEGIN SELECT CAST(EmployeeID AS INT) AS EmpInt, CAST(Salary AS BIGINT) AS SalBig FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-452 - Data type CAST SMALLINT and TINYINT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_452 AS BEGIN SELECT CAST(DepartmentID AS SMALLINT) AS DeptSmall, CAST(1 AS TINYINT) AS FlagTiny FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-453 - Data type BIT parameter and literal
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_453 @OnlyActive BIT AS BEGIN SELECT EmployeeID, CAST(1 AS BIT) AS IsFlagged FROM Employees WHERE (@OnlyActive = 1 AND Status = 'Active'); END;
      """
    And runtime parameters {"OnlyActive": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-454 - Data type DECIMAL and NUMERIC precision
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_454 AS BEGIN SELECT CAST(Salary AS DECIMAL(10, 2)) AS DecSal, CAST(Bonus AS NUMERIC(12, 4)) AS NumBonus FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-455 - Data type FLOAT and REAL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_455 AS BEGIN SELECT CAST(Salary AS FLOAT) AS FloatSal, CAST(PerformanceRating AS REAL) AS RealRating FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-456 - Data type MONEY and SMALLMONEY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_456 @MinSal MONEY AS BEGIN SELECT EmployeeID, CAST(Salary AS MONEY) AS MoneySal, CAST(100.50 AS SMALLMONEY) AS SmallFee FROM Employees WHERE Salary >= @MinSal; END;
      """
    And runtime parameters {"MinSal": 60000}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-457 - Data type VARCHAR and NVARCHAR parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_457 @RoleFilter VARCHAR(50), @CityFilter NVARCHAR(100) AS BEGIN SELECT EmployeeID, CAST(Name AS NVARCHAR(100)) AS NameU FROM Employees WHERE Role = @RoleFilter OR City = @CityFilter; END;
      """
    And runtime parameters {"RoleFilter": "Senior", "CityFilter": "London"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-458 - Data type CHAR and NCHAR fixed width
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_458 AS BEGIN SELECT CAST(Country AS CHAR(5)) AS CountryCode, CAST(State AS NCHAR(4)) AS StateCode FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-459 - Data type VARCHAR(MAX) and NVARCHAR(MAX)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_459 AS BEGIN SELECT CAST(Notes AS VARCHAR(MAX)) AS NotesText, CAST(Address AS NVARCHAR(MAX)) AS FullAddr FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-460 - Data type DATE parameter and CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_460 @AfterDate DATE AS BEGIN SELECT EmployeeID, CAST(HireDate AS DATE) AS HiredOn FROM Employees WHERE CAST(HireDate AS DATE) >= @AfterDate; END;
      """
    And runtime parameters {"AfterDate": "2021-01-01"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-461 - Data type DATETIME and DATETIME2
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_461 @CutOff DATETIME2 AS BEGIN SELECT OrderID, CAST(OrderDate AS DATETIME) AS OrdDt, CAST(OrderDate AS DATETIME2) AS OrdDt2 FROM Orders WHERE OrderDate >= @CutOff; END;
      """
    And runtime parameters {"CutOff": "2024-01-01"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-462 - Data type SMALLDATETIME and TIME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_462 AS BEGIN SELECT OrderID, CAST(OrderDate AS SMALLDATETIME) AS SmallDt, CAST('14:30:00' AS TIME) AS CutoffTime FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-463 - Data type DATETIMEOFFSET parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_463 @RefTs DATETIMEOFFSET AS BEGIN SELECT OrderID, CAST(@RefTs AS DATETIMEOFFSET) AS RefZone FROM Orders; END;
      """
    And runtime parameters {"RefTs": "2024-01-01T00:00:00+00:00"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-464 - Data type UNIQUEIDENTIFIER UUID parameter and CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_464 @TenantGuid UNIQUEIDENTIFIER AS BEGIN SELECT EmployeeID, CAST('550e8400-e29b-41d4-a716-446655440000' AS UNIQUEIDENTIFIER) AS StaticUuid, @TenantGuid AS InputUuid FROM Employees; END;
      """
    And runtime parameters {"TenantGuid": "550e8400-e29b-41d4-a716-446655440001"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-465 - Data type VARBINARY(MAX) CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_465 AS BEGIN SELECT EmployeeID, CAST(Name AS VARBINARY(MAX)) AS NameBytes FROM Employees WHERE EmployeeID = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-466 - Data type BINARY fixed length CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_466 AS BEGIN SELECT EmployeeID, CAST(EmployeeID AS BINARY(4)) AS IdBinary FROM Employees WHERE EmployeeID = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-467 - Data type TEXT legacy column cast
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_467 AS BEGIN SELECT EmployeeID, CAST(Notes AS VARCHAR(200)) AS SafeNotes FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-468 - Data type XML CAST
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_468 AS BEGIN SELECT CAST('<row><id>1</id></row>' AS XML) AS XmlDoc; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: SEL-469 - TRY_CAST numeric and date safe casting
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_469 AS BEGIN SELECT EmployeeID, TRY_CAST(PostalCode AS INT) AS ZipInt, TRY_CAST(HireDate AS DATE) AS SafeHireDate FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @parameterized
  Scenario: SEL-470 - Multi-datatype procedure signature mix
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_470 @DeptID SMALLINT, @MinSal DECIMAL(10, 2), @ActiveFlag BIT, @NameLike NVARCHAR(50) AS BEGIN SELECT EmployeeID, Name, Salary FROM Employees WHERE DepartmentID = @DeptID AND Salary >= @MinSal AND (@ActiveFlag = 1 OR Name LIKE @NameLike); END;
      """
    And runtime parameters {"DeptID": 10, "MinSal": 60000.0, "ActiveFlag": 1, "NameLike": "%Doe%"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-471 - Pagination TOP 1 highest salary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_471 AS BEGIN SELECT TOP 1 EmployeeID, Name, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-472 - Pagination parenthesized TOP (4)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_472 AS BEGIN SELECT TOP (4) EmployeeID, Name FROM Employees ORDER BY EmployeeID ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination @parameterized
  Scenario: SEL-473 - Pagination parameterized TOP (@TopN)
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_473 @TopN INT AS BEGIN SELECT TOP (@TopN) EmployeeID, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    And runtime parameters {"TopN": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-474 - Pagination TOP 25 PERCENT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_474 AS BEGIN SELECT TOP 25 PERCENT EmployeeID, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-475 - Pagination TOP 2 WITH TIES on duplicate salary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_475 AS BEGIN SELECT TOP 2 WITH TIES EmployeeID, Name, Salary FROM Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-476 - Pagination OFFSET 0 FETCH FIRST 3 ROWS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_476 AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID ASC OFFSET 0 ROWS FETCH NEXT 3 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-477 - Pagination OFFSET 3 FETCH NEXT 4 ROWS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_477 AS BEGIN SELECT EmployeeID, Salary FROM Employees ORDER BY EmployeeID ASC OFFSET 3 ROWS FETCH NEXT 4 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination @parameterized
  Scenario: SEL-478 - Pagination page number and page size arithmetic
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_478 @PageNum INT, @PageSize INT AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID ASC OFFSET ((@PageNum - 1) * @PageSize) ROWS FETCH NEXT @PageSize ROWS ONLY; END;
      """
    And runtime parameters {"PageNum": 2, "PageSize": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-479 - Pagination OFFSET without FETCH limit
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_479 AS BEGIN SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID ASC OFFSET 5 ROWS; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @pagination
  Scenario: SEL-480 - Pagination multi-column ORDER BY with OFFSET FETCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_480 AS BEGIN SELECT EmployeeID, DepartmentID, Salary FROM Employees ORDER BY DepartmentID ASC, Salary DESC OFFSET 1 ROWS FETCH NEXT 4 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @window @cte
  Scenario: SEL-481 - Pagination using ROW_NUMBER range
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_481 AS BEGIN WITH Paged AS (SELECT EmployeeID, Name, ROW_NUMBER() OVER (ORDER BY EmployeeID ASC) AS RowNum FROM Employees) SELECT EmployeeID, Name FROM Paged WHERE RowNum BETWEEN 3 AND 6; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @window @cte @parameterized
  Scenario: SEL-482 - Pagination parameterized ROW_NUMBER BETWEEN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_482 @StartRow INT, @EndRow INT AS BEGIN WITH RankedPage AS (SELECT EmployeeID, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC) AS Rn FROM Employees) SELECT EmployeeID, Salary FROM RankedPage WHERE Rn BETWEEN @StartRow AND @EndRow; END;
      """
    And runtime parameters {"StartRow": 2, "EndRow": 5}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @parameterized
  Scenario: SEL-483 - Pagination keyset seek cursor style
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_483 @LastSeenID INT, @BatchSize INT AS BEGIN SELECT EmployeeID, Name FROM Employees WHERE EmployeeID > @LastSeenID ORDER BY EmployeeID ASC OFFSET 0 ROWS FETCH NEXT @BatchSize ROWS ONLY; END;
      """
    And runtime parameters {"LastSeenID": 3, "BatchSize": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @distinct
  Scenario: SEL-484 - Pagination with DISTINCT and OFFSET FETCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_484 AS BEGIN SELECT DISTINCT City FROM Employees ORDER BY City ASC OFFSET 1 ROWS FETCH NEXT 3 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @pagination @joins
  Scenario: SEL-485 - Pagination over JOIN query with tie-breaker
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_485 AS BEGIN SELECT e.EmployeeID, e.Name, d.DepartmentName FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID ORDER BY e.Salary DESC, e.EmployeeID ASC OFFSET 2 ROWS FETCH NEXT 3 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result


  @level2 @conditional @tsql_specific
  Scenario: SEL-501 - SELECT with IIF conditional function
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_501 AS BEGIN SELECT EmployeeID, Name, IIF(Salary >= 75000, 'High', 'Standard') AS PayBand FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional @tsql_specific
  Scenario: SEL-502 - SELECT with CHOOSE indexed selection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_502 AS BEGIN SELECT OrderID, CHOOSE(ItemsCount + 1, 'None', 'Low', 'Medium', 'Bulk', 'Large') AS SizeTier FROM Orders ORDER BY OrderID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @filtering
  Scenario: SEL-503 - SELECT with bitwise operators
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_503 AS BEGIN SELECT EmployeeID, (DepartmentID & 10) AS MaskedDept, (DepartmentID | 1) AS FlagDept FROM Employees WHERE (DepartmentID & 10) = 10 ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn @tsql_specific
  Scenario: SEL-504 - SELECT with DATEFROMPARTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_504 AS BEGIN SELECT DATEFROMPARTS(2024, 6, 15) AS MidYearDate; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn @tsql_specific
  Scenario: SEL-505 - SELECT with SWITCHOFFSET
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_505 AS BEGIN SELECT OrderID, SWITCHOFFSET(CAST(OrderDate AS DATETIMEOFFSET), 330) AS IstOrderDate FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion @tsql_specific
  Scenario: SEL-506 - SELECT with TRY_CONVERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_506 AS BEGIN SELECT EmployeeID, TRY_CONVERT(INT, PostalCode) AS ZipNum FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @tsql_specific
  Scenario: SEL-507 - SELECT with FORMAT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_507 AS BEGIN SELECT EmployeeID, FORMAT(Salary, 'N2') AS FormattedSalary FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @tsql_specific
  Scenario: SEL-508 - SELECT with ISNUMERIC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_508 AS BEGIN SELECT EmployeeID, ISNUMERIC(PostalCode) AS HasNumericZip FROM Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @tsql_specific
  Scenario: SEL-509 - SELECT with PATINDEX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_509 AS BEGIN SELECT EmployeeID, PATINDEX('%@%', Email) AS AtPos FROM Employees WHERE Email IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @tsql_specific
  Scenario: SEL-510 - SELECT with STUFF string injection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_510 AS BEGIN SELECT OrderID, STUFF(OrderNumber, 1, 3, 'INV') AS InvoiceCode FROM Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @tsql_specific
  Scenario: SEL-511 - SELECT with REPLICATE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_511 AS BEGIN SELECT DepartmentID, REPLICATE('*', 3) AS Marker FROM Departments; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @string_fn @tsql_specific
  Scenario: SEL-512 - SELECT with STRING_AGG
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_512 AS BEGIN SELECT DepartmentID, STRING_AGG(Name, ', ') AS TeamMembers FROM Employees GROUP BY DepartmentID ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @aggregation @string_fn @tsql_specific
  Scenario: SEL-513 - SELECT with STRING_AGG WITHIN GROUP
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_513 AS BEGIN SELECT DepartmentID, STRING_AGG(Name, ', ') WITHIN GROUP (ORDER BY Name ASC) AS OrderedMembers FROM Employees GROUP BY DepartmentID ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @string_fn @tsql_specific
  Scenario: SEL-514 - SELECT with STRING_SPLIT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_514 AS BEGIN SELECT value AS TagItem FROM STRING_SPLIT('alpha,beta,gamma', ','); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: SEL-515 - SELECT with OPENJSON
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_515 AS BEGIN SELECT [key] AS JsonKey, value AS JsonVal FROM OPENJSON('{"region":"East","tier":1}'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @projection @tsql_specific
  Scenario: SEL-516 - SELECT with VALUES table constructor in FROM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_516 AS BEGIN SELECT v.DeptCode, v.DeptLabel FROM (VALUES (10, 'Eng'), (20, 'Sales')) AS v(DeptCode, DeptLabel) ORDER BY v.DeptCode; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
