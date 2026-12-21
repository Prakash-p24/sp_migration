Feature: MSSQL INSERT Stored Procedures - Expressions, Functions, and INSERT SELECT
  BDD validation of Expressions and Functions in INSERT (INS-035 to INS-050)
  and INSERT ... SELECT Variations (INS-051 to INS-070).

  @level2 @math_fn
  Scenario: INS-035 - INSERT with arithmetic expressions in VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_035 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (9101, 101, 1, 2 + 3, (1500.00 - 100.00) / 2.0); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-036 - INSERT with plus string concatenation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_036 @Prefix VARCHAR(10), @Code VARCHAR(20) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (20, @Prefix + '-' + @Code); END;
      """
    And runtime parameters {"Prefix": "SEC", "Code": "HIGH"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn @null_handling
  Scenario: INS-037 - INSERT comparing plus NULL propagation vs CONCAT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_037 @First VARCHAR(20), @Middle VARCHAR(20) = NULL, @Last VARCHAR(20) AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (302, @First + @Middle, CONCAT(@First, ' ', @Middle, ' ', @Last)); END;
      """
    And runtime parameters {"First": "Ada", "Middle": null, "Last": "Lovelace"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-038 - INSERT with UPPER LOWER LTRIM RTRIM and SUBSTRING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_038 @RawName VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (21, UPPER(LTRIM(RTRIM(SUBSTRING(@RawName, 1, 12))))); END;
      """
    And runtime parameters {"RawName": "  backend_core_service  "}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-039 - INSERT with REPLACE LEFT and RIGHT string functions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_039 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (22, REPLACE(LEFT('ALPHA_BETA_GAMMA', 10), '_', '-') + ':' + RIGHT('00042', 3)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: INS-040 - INSERT with GETDATE GETUTCDATE and SYSUTCDATETIME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_040 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DtCol, Dt2Col, Notes) VALUES (1, GETDATE(), SYSUTCDATETIME(), CAST(GETUTCDATE() AS VARCHAR(40))); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datetime_fn
  Scenario: INS-041 - INSERT with DATEADD and EOMONTH calculations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_041 @StartDate DATE AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (5010, 1, 250.00, 0.05, 0, DATEADD(DAY, 15, @StartDate), CAST(EOMONTH(@StartDate) AS VARCHAR(10))); END;
      """
    And runtime parameters {"StartDate": "2025-02-10"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-042 - INSERT with ROUND CEILING FLOOR and ABS numeric functions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_042 @Val DECIMAL(10,4) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, NumCol, FloatCol, IntCol) VALUES (2, ROUND(@Val, 2), CEILING(@Val), FLOOR(@Val), ABS(-42)); END;
      """
    And runtime parameters {"Val": 17.346}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: INS-043 - INSERT with simple CASE expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_043 @Code CHAR(1) AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity) VALUES (710, 'Disk Alert', CASE @Code WHEN 'C' THEN 'CRITICAL' WHEN 'H' THEN 'HIGH' ELSE 'LOW' END); END;
      """
    And runtime parameters {"Code": "C"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: INS-044 - INSERT with searched CASE expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_044 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary, CASE WHEN Salary >= 80000 THEN 'Executive' WHEN Salary >= 60000 THEN 'Mid' ELSE 'Entry' END, 1 FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @type_conversion
  Scenario: INS-045 - INSERT with CAST and CONVERT style code
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_045 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, IntCol, VarcharCol, DateCol) VALUES (3, CAST('450' AS INT), CONVERT(VARCHAR(20), CAST('2025-05-01 10:20:30' AS DATETIME), 120), CAST('2025-05-01' AS DATE)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-046 - INSERT with multi-argument COALESCE and ISNULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_046 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, COALESCE(Name, FirstName, LastName, 'Unknown'), ISNULL(Department, 'General'), Salary + ISNULL(Bonus, 0) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling @math_fn
  Scenario: INS-047 - INSERT with NULLIF division-by-zero protection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_047 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, VarcharCol) SELECT OrderID, TotalAmount / NULLIF(ItemsCount, 0), NULLIF(Status, 'Pending') FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional @tsql_specific
  Scenario: INS-048 - INSERT with IIF and CHOOSE conditional functions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_048 @TierIdx INT, @Amount DECIMAL(10,2) AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam) VALUES (711, 'Billing Check', IIF(@Amount >= 1000, 'HIGH', 'NORMAL'), CHOOSE(@TierIdx, 'Tier1', 'Tier2', 'Tier3')); END;
      """
    And runtime parameters {"TierIdx": 2, "Amount": 1200.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @combined
  Scenario: INS-049 - INSERT with deeply nested multi-type expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_049 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, UPPER(COALESCE(Name, LastName)), LEFT(Department, 4), ROUND(Salary * CASE WHEN COALESCE(Bonus, 0) > 2000 THEN 1.10 ELSE 1.05 END, 2), 'ACTIVE', 0 FROM dbo.Employees WHERE Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @tsql_specific @string_fn
  Scenario: INS-050 - INSERT with HASHBYTES SHA2_256 digest generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_050 @Payload VARCHAR(200) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, VarbinCol, Notes) VALUES (50, HASHBYTES('SHA2_256', @Payload), 'hashed'); END;
      """
    And runtime parameters {"Payload": "sensitive-record"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-051 - Basic INSERT SELECT column-to-column copy
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_051 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @filtering @parameterized
  Scenario: INS-052 - INSERT SELECT with parameterized WHERE predicate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_052 @MinSalary DECIMAL(10,2) AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary >= @MinSalary AND Status = 'Active'; END;
      """
    And runtime parameters {"MinSalary": 70000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @joins
  Scenario: INS-053 - INSERT SELECT with INNER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_053 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @joins
  Scenario: INS-054 - INSERT SELECT with multi-table INNER JOIN chain
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_054 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT ROW_NUMBER() OVER (ORDER BY o.OrderID), o.OrderID, e.Name + ':' + d.DepartmentName FROM dbo.Orders o INNER JOIN dbo.Employees e ON o.EmployeeID = e.EmployeeID INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @joins @null_handling
  Scenario: INS-055 - INSERT SELECT with LEFT OUTER JOIN and NULL handling
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_055 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT d.DepartmentID, COALESCE(SUM(e.Salary), 0) FROM dbo.Departments d LEFT OUTER JOIN dbo.Employees e ON d.DepartmentID = e.DepartmentID GROUP BY d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @joins
  Scenario: INS-056 - INSERT SELECT with RIGHT OUTER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_056 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, COALESCE(e.Name, 'N/A'), d.DepartmentName, COALESCE(e.Salary, 0) FROM dbo.Employees e RIGHT OUTER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE e.EmployeeID IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @joins
  Scenario: INS-057 - INSERT SELECT with FULL OUTER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_057 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT COALESCE(a.ID, b.ID + 100), COALESCE(CAST(a.PrimaryRef AS VARCHAR(20)), CAST(b.RefID AS VARCHAR(20))) FROM dbo.TableA a FULL OUTER JOIN dbo.TableB b ON a.PrimaryRef = b.RefID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @joins
  Scenario: INS-058 - INSERT SELECT with CROSS JOIN matrix generation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_058 AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) SELECT CONCAT(UPPER(w.City), '_', CAST(c.CustomerID AS VARCHAR(10))), 0, c.CustomerName FROM dbo.Warehouses w CROSS JOIN dbo.Customers c WHERE c.Status = 'Active'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @aggregation
  Scenario: INS-059 - INSERT SELECT with GROUP BY and aggregates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_059 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @aggregation
  Scenario: INS-060 - INSERT SELECT with GROUP BY and HAVING
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_060 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID HAVING COUNT(*) >= 2 AND AVG(Salary) > 50000; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @distinct
  Scenario: INS-061 - INSERT SELECT with DISTINCT deduplication
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_061 AS BEGIN INSERT INTO dbo.TargetMarkets (MarketID, City) SELECT ROW_NUMBER() OVER (ORDER BY c.City) + 100, c.City FROM (SELECT DISTINCT City FROM dbo.Customers WHERE City IS NOT NULL) c; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @pagination @ordering
  Scenario: INS-062 - INSERT SELECT with TOP N and ORDER BY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_062 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP (3) EmployeeID, Name, Department, Salary FROM dbo.Employees ORDER BY Salary DESC, EmployeeID ASC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @pagination @ordering
  Scenario: INS-063 - INSERT SELECT with ORDER BY OFFSET FETCH NEXT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_063 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees ORDER BY Salary DESC, EmployeeID ASC OFFSET 2 ROWS FETCH NEXT 4 ROWS ONLY; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @pagination @tsql_specific
  Scenario: INS-064 - INSERT SELECT with TOP N WITH TIES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_064 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP (2) WITH TIES EmployeeID, Name, Department, Salary FROM dbo.Employees ORDER BY Salary DESC; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @set_ops
  Scenario: INS-065 - INSERT SELECT combining sources via UNION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_065 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select @set_ops
  Scenario: INS-066 - INSERT SELECT combining sources via UNION ALL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_066 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION ALL SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @set_ops
  Scenario: INS-067 - INSERT SELECT using INTERSECT and EXCEPT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_067 AS BEGIN INSERT INTO dbo.BlacklistedCities (CityID, City) SELECT ROW_NUMBER() OVER (ORDER BY City) + 10, City FROM (SELECT City FROM dbo.Customers INTERSECT SELECT City FROM dbo.Warehouses EXCEPT SELECT City FROM dbo.BlacklistedCities) q; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @window
  Scenario: INS-068 - INSERT SELECT with ROW_NUMBER and RANK window functions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_068 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, Department, Salary, 'RANK_' + CAST(RANK() OVER (PARTITION BY DepartmentID ORDER BY Salary DESC) AS VARCHAR(10)), ROW_NUMBER() OVER (ORDER BY EmployeeID) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @window
  Scenario: INS-069 - INSERT SELECT with partitioned running SUM OVER
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_069 AS BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DISTINCT DepartmentID, SUM(Salary) OVER (PARTITION BY DepartmentID) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_select @subqueries
  Scenario: INS-070 - INSERT SELECT with correlated scalar subquery
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_070 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT e.EmployeeID, e.Name, e.Department, e.Salary, 'CORR', (SELECT COUNT(*) FROM dbo.Orders o WHERE o.EmployeeID = e.EmployeeID) FROM dbo.Employees e; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
