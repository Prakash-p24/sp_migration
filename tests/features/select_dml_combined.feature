Feature: Combined DML (INSERT, UPDATE, DELETE) with SELECT Stored Procedures
  BDD validation of stored procedures combining INSERT, UPDATE, and DELETE
  with SELECT queries, joins, subqueries, CTEs, and result verification.

  @level3 @dml_select @combined
  Scenario: SEL-536 - INSERT INTO SELECT basic projection into archive table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_536 AS BEGIN INSERT INTO ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM Employees WHERE DepartmentID = 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @combined
  Scenario: SEL-537 - INSERT INTO SELECT with calculated salary expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_537 AS BEGIN INSERT INTO ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary * 1.10 FROM Employees WHERE Status = 'Active' AND Bonus IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @aggregation @combined
  Scenario: SEL-538 - INSERT INTO SELECT with GROUP BY and HAVING aggregation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_538 AS BEGIN INSERT INTO DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM Employees GROUP BY DepartmentID HAVING COUNT(*) > 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @joins @combined
  Scenario: SEL-539 - INSERT INTO SELECT with INNER JOIN
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_539 AS BEGIN INSERT INTO ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.IsActive = 1; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @combined
  Scenario: SEL-540 - INSERT INTO SELECT followed by SELECT verification
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_540 AS BEGIN INSERT INTO ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM Employees WHERE DepartmentID = 20; SELECT EmployeeID, Name, Salary FROM ArchiveEmployees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @subqueries @combined
  Scenario: SEL-541 - UPDATE with WHERE IN subquery followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_541 AS BEGIN UPDATE Employees SET Salary = Salary + 1000 WHERE DepartmentID IN (SELECT DepartmentID FROM Departments WHERE IsActive = 1); SELECT EmployeeID, Salary FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @subqueries @combined
  Scenario: SEL-542 - UPDATE SET from correlated scalar subquery followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_542 AS BEGIN UPDATE Employees SET Bonus = (SELECT SUM(TotalAmount) * 0.1 FROM Orders o WHERE o.EmployeeID = Employees.EmployeeID) WHERE EmployeeID IN (SELECT DISTINCT EmployeeID FROM Orders); SELECT EmployeeID, Bonus FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @joins @combined
  Scenario: SEL-543 - UPDATE with FROM INNER JOIN followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_543 AS BEGIN UPDATE e SET e.Salary = e.Salary * 1.05 FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.DepartmentName = 'Sales'; SELECT EmployeeID, Salary FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @cte @combined
  Scenario: SEL-544 - UPDATE inside CTE followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_544 AS BEGIN WITH LowBonus AS (SELECT EmployeeID, Bonus FROM Employees WHERE Bonus IS NULL OR Bonus < 1000) UPDATE LowBonus SET Bonus = 1000; SELECT EmployeeID, Bonus FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @subqueries @combined
  Scenario: SEL-545 - DELETE with WHERE IN subquery followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_545 AS BEGIN DELETE FROM Employees WHERE DepartmentID IN (SELECT DepartmentID FROM Departments WHERE IsActive = 0 OR DepartmentID = 30); SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @dml_select @subqueries @combined
  Scenario: SEL-546 - DELETE with WHERE EXISTS subquery followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_546 AS BEGIN DELETE FROM Employees WHERE EXISTS (SELECT 1 FROM DisciplinaryActions da WHERE da.EmployeeID = Employees.EmployeeID); SELECT EmployeeID, Name FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @joins @combined
  Scenario: SEL-547 - DELETE with INNER JOIN followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_547 AS BEGIN DELETE e FROM Employees e INNER JOIN Departments d ON e.DepartmentID = d.DepartmentID WHERE d.DepartmentName = 'Sales'; SELECT EmployeeID, DepartmentID FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @cte @combined
  Scenario: SEL-548 - DELETE with CTE followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_548 AS BEGIN WITH InactiveStaff AS (SELECT EmployeeID FROM Employees WHERE Status = 'Inactive') DELETE FROM Employees WHERE EmployeeID IN (SELECT EmployeeID FROM InactiveStaff); SELECT EmployeeID, Status FROM Employees ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @combined
  Scenario: SEL-549 - Combined INSERT SELECT plus UPDATE plus final SELECT summary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_549 AS BEGIN INSERT INTO DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM Employees GROUP BY DepartmentID; UPDATE DeptPayroll SET TotalSalary = TotalSalary * 1.1 WHERE DepartmentID = 10; SELECT DepartmentID, TotalSalary FROM DeptPayroll ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @dml_select @parameterized @combined
  Scenario: SEL-550 - Parameterized INSERT SELECT plus DELETE plus final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_550 @TargetDeptID INT AS BEGIN INSERT INTO ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM Employees WHERE DepartmentID = @TargetDeptID; DELETE FROM Employees WHERE DepartmentID = @TargetDeptID; SELECT EmployeeID, Name FROM ArchiveEmployees ORDER BY EmployeeID; END;
      """
    And runtime parameters {"TargetDeptID": 20}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
