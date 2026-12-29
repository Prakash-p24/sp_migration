@transactions @tsql_specific
Feature: SELECT Stored Procedures with Context-Aware Transaction Handling
  50 BDD scenarios (SEL-551 to SEL-600) validating MSSQL-to-PostgreSQL transaction ownership,
  savepoints, nested transactions, TRY/CATCH diagnostics, conditional rollback, and SELECT outputs.

  @level3 @transactions @cursor
  Scenario: SEL-551 - Transaction UPDATE followed by COMMIT and employee SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_551 @EmpID INT, @BonusAmt DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Bonus = COALESCE(Bonus, 0) + @BonusAmt WHERE EmployeeID = @EmpID;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Salary, Bonus FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    And runtime parameters {"EmpID": 1, "BonusAmt": 500.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor
  Scenario: SEL-552 - Transaction INSERT audit log followed by COMMIT and SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_552 @OrderKey INT, @ActionLabel VARCHAR(50) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRAN;
          INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) VALUES (@OrderKey + 8000, @OrderKey, @ActionLabel);
          COMMIT TRAN;
          SELECT AuditID, OrderID, ActionTaken FROM dbo.OrderAuditLog WHERE OrderID = @OrderKey ORDER BY AuditID;
      END;
      """
    And runtime parameters {"OrderKey": 101, "ActionLabel": "TX_AUDIT"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor
  Scenario: SEL-553 - Transaction DELETE cleanup with COMMIT and remaining rows SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_553 @TargetBatch INT AS
      BEGIN
          BEGIN TRANSACTION;
          DELETE FROM dbo.ImportLogs WHERE BatchID = @TargetBatch AND LogLevel = 'DEBUG';
          COMMIT TRANSACTION;
          SELECT LogID, BatchID, LogLevel, Message FROM dbo.ImportLogs WHERE BatchID = @TargetBatch ORDER BY LogID;
      END;
      """
    And runtime parameters {"TargetBatch": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @multi_result
  Scenario: SEL-554 - Transaction multiple DML returning two SELECT result cursors
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_554 @AcctID INT, @Delta DECIMAL(12,2) AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = Balance + @Delta WHERE AccountID = @AcctID;
          INSERT INTO dbo.Logs (AccountID, Region) VALUES (@AcctID, 'GLOBAL');
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
          SELECT LogID, AccountID, Region FROM dbo.Logs WHERE AccountID = @AcctID ORDER BY LogID;
      END;
      """
    And runtime parameters {"AcctID": 1, "Delta": 100.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @joins
  Scenario: SEL-555 - Transaction UPDATE with JOIN SELECT cursor projection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_555 @DeptID INT, @Pct DECIMAL(5,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + (Salary * @Pct / 100.0) WHERE DepartmentID = @DeptID;
          COMMIT TRANSACTION;
          SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE e.DepartmentID = @DeptID ORDER BY e.EmployeeID;
      END;
      """
    And runtime parameters {"DeptID": 10, "Pct": 5.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @cte
  Scenario: SEL-556 - Transaction DML followed by CTE summary SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_556 @MinSal DECIMAL(12,2) AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Bonus = 100 WHERE Salary >= @MinSal AND Bonus IS NULL;
          COMMIT TRANSACTION;
          WITH HighEarners AS (
              SELECT EmployeeID, Name, Department, Salary, Bonus FROM dbo.Employees WHERE Salary >= @MinSal
          )
          SELECT EmployeeID, Name, Department, Salary, Bonus FROM HighEarners ORDER BY Salary DESC, EmployeeID ASC;
      END;
      """
    And runtime parameters {"MinSal": 70000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @aggregation
  Scenario: SEL-557 - Transaction INSERT INTO DeptPayroll followed by GROUP BY aggregate SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_557 @DeptKey INT AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          DELETE FROM dbo.DeptPayroll WHERE DepartmentID = @DeptKey;
          INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary)
          SELECT DepartmentID, SUM(Salary) FROM dbo.Employees WHERE DepartmentID = @DeptKey GROUP BY DepartmentID;
          COMMIT TRANSACTION;
          SELECT DepartmentID, COUNT(*) AS EmpCount, SUM(Salary) AS TotalSal, AVG(Salary) AS AvgSal FROM dbo.Employees WHERE DepartmentID = @DeptKey GROUP BY DepartmentID;
      END;
      """
    And runtime parameters {"DeptKey": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @window_fn
  Scenario: SEL-558 - Transaction UPDATE followed by window function ranked SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_558 @DeptKey INT, @Raise DECIMAL(10,2) AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + @Raise WHERE DepartmentID = @DeptKey;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Salary, ROW_NUMBER() OVER (ORDER BY Salary DESC, EmployeeID ASC) AS SalRank FROM dbo.Employees WHERE DepartmentID = @DeptKey;
      END;
      """
    And runtime parameters {"DeptKey": 10, "Raise": 250.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-559 - Transaction UPDATE with @@ROWCOUNT guard ROLLBACK THROW and final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_559 @EmpID INT, @NewSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = @NewSal WHERE EmployeeID = @EmpID;
          IF @@ROWCOUNT = 0
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51001, 'Employee not found for salary update.', 1;
          END;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Salary FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @cursor @conditional
  Scenario: SEL-560 - Transaction conditional ROLLBACK ELSE COMMIT via EXISTS check before SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_560 @EmpID INT, @MinSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + 5000 WHERE EmployeeID = @EmpID;
          IF @@ROWCOUNT = 0
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51002, 'Employee missing.', 1;
          END;
          IF EXISTS (SELECT 1 FROM dbo.Employees WHERE EmployeeID = @EmpID AND Salary < @MinSal)
          BEGIN
              ROLLBACK TRANSACTION;
          END
          ELSE
          BEGIN
              COMMIT TRANSACTION;
          END;
          SELECT EmployeeID, Name, Salary FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @cursor @conditional
  Scenario: SEL-561 - Transaction conditional ROLLBACK with early RETURN before SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_561 @AcctID INT, @Delta DECIMAL(12,2), @AbortFlag INT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = Balance + @Delta WHERE AccountID = @AcctID;
          IF @AbortFlag = 1
          BEGIN
              ROLLBACK TRANSACTION;
              RETURN;
          END;
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @cursor @conditional
  Scenario: SEL-562 - Transaction with RAISERROR severity 16 on @@ROWCOUNT 0 before SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_562 @ProdID INT, @QtyDelta INT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Products SET UnitsInStock = UnitsInStock - @QtyDelta WHERE ProductID = @ProdID AND UnitsInStock >= @QtyDelta;
          IF @@ROWCOUNT = 0
          BEGIN
              ROLLBACK TRANSACTION;
              RAISERROR('Insufficient stock for product %d', 16, 1, @ProdID);
              RETURN;
          END;
          COMMIT TRANSACTION;
          SELECT ProductID, ProductName, UnitsInStock FROM dbo.Products WHERE ProductID = @ProdID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-563 - Transaction DELETE with conditional ROLLBACK THROW on active orders check
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_563 @CustID INT AS
      BEGIN
          BEGIN TRANSACTION;
          DELETE FROM dbo.Customers WHERE CustomerID = @CustID;
          IF EXISTS (SELECT 1 FROM dbo.Orders WHERE CustomerID = @CustID AND Status = 'OPEN')
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51003, 'Cannot delete customer with open orders.', 1;
          END;
          COMMIT TRANSACTION;
          SELECT CustomerID, CustomerName, Status FROM dbo.Customers ORDER BY CustomerID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @cursor @conditional
  Scenario: SEL-564 - Nested IF ELSE transaction with conditional rollback threshold and SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_564 @DeptKey INT, @MinSal DECIMAL(12,2), @IncAmt DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          IF EXISTS (SELECT 1 FROM dbo.Employees WHERE DepartmentID = @DeptKey)
          BEGIN
              UPDATE dbo.Employees SET Salary = Salary + @IncAmt WHERE DepartmentID = @DeptKey;
              IF EXISTS (SELECT 1 FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Salary > @MinSal)
              BEGIN
                  UPDATE dbo.Employees SET Status = 'CAPPED' WHERE DepartmentID = @DeptKey AND Salary > @MinSal;
                  COMMIT TRANSACTION;
              END
              ELSE
              BEGIN
                  ROLLBACK TRANSACTION;
              END;
          END
          ELSE
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51004, 'No department employees found.', 1;
          END;
          SELECT EmployeeID, Name, DepartmentID, Salary, Status FROM dbo.Employees WHERE DepartmentID = @DeptKey ORDER BY EmployeeID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-565 - Transaction upsert IF NOT EXISTS INSERT ELSE UPDATE followed by SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_565 @TagKey INT, @TagLabel VARCHAR(50) AS
      BEGIN
          BEGIN TRANSACTION;
          IF NOT EXISTS (SELECT 1 FROM dbo.Tags WHERE TagID = @TagKey)
              INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel);
          ELSE
              UPDATE dbo.Tags SET TagName = @TagLabel WHERE TagID = @TagKey;
          COMMIT TRANSACTION;
          SELECT TagID, TagName FROM dbo.Tags WHERE TagID = @TagKey;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-566 - Transaction BIT flag conditional ROLLBACK THROW with SELECT result
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_566 @InvID INT, @Pay BIT, @ForceFail BIT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.BillingInvoices SET IsPaid = @Pay WHERE InvoiceID = @InvID;
          IF @ForceFail = 1
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51005, 'Forced payment rollback.', 1;
          END;
          COMMIT TRANSACTION;
          SELECT InvoiceID, Amount, IsPaid FROM dbo.BillingInvoices WHERE InvoiceID = @InvID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-567 - Transaction capturing @@ROWCOUNT in local variable for conditional COMMIT or ROLLBACK
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_567 @OrderKey INT, @NewStatus VARCHAR(20) AS
      BEGIN
          DECLARE @RowsHit INT;
          BEGIN TRANSACTION;
          UPDATE dbo.Orders SET Status = @NewStatus WHERE OrderID = @OrderKey;
          SET @RowsHit = @@ROWCOUNT;
          IF @RowsHit = 0
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51006, 'Order missing.', 1;
          END;
          COMMIT TRANSACTION;
          SELECT OrderID, OrderNumber, Status FROM dbo.Orders WHERE OrderID = @OrderKey;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @cursor @conditional
  Scenario: SEL-568 - Transaction with TOP sorted SELECT cursor after conditional ROLLBACK check
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_568 @DeptKey INT, @LimitRows INT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Bonus = 250 WHERE DepartmentID = @DeptKey;
          IF @@ROWCOUNT = 0
          BEGIN
              ROLLBACK TRANSACTION;
              THROW 51007, 'Empty department.', 1;
          END;
          COMMIT TRANSACTION;
          SELECT TOP (@LimitRows) EmployeeID, Name, Salary, Bonus FROM dbo.Employees WHERE DepartmentID = @DeptKey ORDER BY Salary DESC;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @nested @cursor
  Scenario: SEL-569 - Two-level nested BEGIN TRANSACTION COMMIT followed by SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_569 @AcctA INT, @AcctB INT, @TransferAmt DECIMAL(12,2) AS
      BEGIN
          BEGIN TRANSACTION;
              UPDATE dbo.Accounts SET Balance = Balance - @TransferAmt WHERE AccountID = @AcctA;
              BEGIN TRANSACTION;
                  UPDATE dbo.Accounts SET Balance = Balance + @TransferAmt WHERE AccountID = @AcctB;
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts WHERE AccountID IN (@AcctA, @AcctB) ORDER BY AccountID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @nested @cursor
  Scenario: SEL-570 - Three-level nested BEGIN TRANSACTION COMMIT with @@TRANCOUNT projections and final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_570 @EmpID INT, @NewSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = @NewSal WHERE EmployeeID = @EmpID;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Status = 'ACTIVE' WHERE EmployeeID = @EmpID;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Email = CONCAT('emp_', EmployeeID, '@corp.local') WHERE EmployeeID = @EmpID;
          SELECT @@TRANCOUNT AS DepthBeforeCommit;
          COMMIT TRANSACTION;
          SELECT @@TRANCOUNT AS DepthAfterCommit1;
          COMMIT TRANSACTION;
          SELECT @@TRANCOUNT AS DepthAfterCommit2;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Salary, Status, Email FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @nested @cursor
  Scenario: SEL-571 - Nested transaction INSERT in outer scope and UPDATE in inner scope with SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_571 @BatchNo INT, @RegionCode VARCHAR(30) AS
      BEGIN
          BEGIN TRANSACTION;
              INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchNo, 'nested_sp', @RegionCode);
              BEGIN TRANSACTION;
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'Inner commit step');
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT b.BatchID, b.Region, l.Message FROM dbo.ImportBatches b INNER JOIN dbo.ImportLogs l ON b.BatchID = l.BatchID WHERE b.BatchID = @BatchNo;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @nested @cursor
  Scenario: SEL-572 - Nested transaction with inner unqualified ROLLBACK and SELECT verification
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_572 @EmpID INT AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + 10000 WHERE EmployeeID = @EmpID;
          SELECT @@TRANCOUNT AS OuterTransactionCount;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Bonus = 0 WHERE EmployeeID = @EmpID;
          SELECT @@TRANCOUNT AS InnerTransactionCount;
          ROLLBACK TRANSACTION;
          SELECT @@TRANCOUNT AS TransactionCountAfterRollback;
          SELECT EmployeeID, Name, Salary, Bonus FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @nested @cursor
  Scenario: SEL-573 - Nested transaction with conditional inner THROW and caller SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_573 @EmpID INT, @MinSal DECIMAL(12,2) AS
      BEGIN
          BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = Salary + 500 WHERE EmployeeID = @EmpID;
              BEGIN TRANSACTION;
                  IF EXISTS (SELECT 1 FROM dbo.Employees WHERE EmployeeID = @EmpID AND Salary < @MinSal)
                  BEGIN
                      ROLLBACK TRANSACTION;
                      THROW 51008, 'Inner nested salary threshold failed.', 1;
                  END;
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Salary FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @nested @cursor @joins
  Scenario: SEL-574 - Nested transaction updating joined Employees and Departments before SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_574 @DeptKey INT, @NewLoc VARCHAR(50) AS
      BEGIN
          BEGIN TRANSACTION;
              UPDATE dbo.Departments SET Location = @NewLoc WHERE DepartmentID = @DeptKey;
              BEGIN TRANSACTION;
                  UPDATE e SET e.City = @NewLoc FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE d.DepartmentID = @DeptKey;
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT e.EmployeeID, e.Name, e.City, d.Location FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID WHERE d.DepartmentID = @DeptKey ORDER BY e.EmployeeID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @nested @cursor @table_variable
  Scenario: SEL-575 - Nested transaction using @TableVar staging audit selected at end
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_575 @BatchNo INT AS
      BEGIN
          DECLARE @LogBuffer TABLE (StepNo INT, DetailText VARCHAR(100));
          BEGIN TRANSACTION;
              INSERT INTO @LogBuffer (StepNo, DetailText) VALUES (1, 'OuterStart');
              BEGIN TRANSACTION;
                  INSERT INTO @LogBuffer (StepNo, DetailText) VALUES (2, 'InnerStep');
                  INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (@BatchNo, 'NestedAudit');
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT StepNo, DetailText FROM @LogBuffer ORDER BY StepNo;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @nested @cursor
  Scenario: SEL-576 - Two-level nested transaction staging into temp table before SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_576 @TagKey INT, @TagLabel VARCHAR(50) AS
      BEGIN
          CREATE TABLE #TagOut (TagID INT, TagName VARCHAR(50));
          BEGIN TRANSACTION;
              BEGIN TRANSACTION;
                  INSERT INTO #TagOut (TagID, TagName) VALUES (@TagKey, @TagLabel);
              COMMIT TRANSACTION;
          COMMIT TRANSACTION;
          SELECT TagID, TagName FROM #TagOut;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @cursor
  Scenario: SEL-577 - SAVE TRANSACTION partial rollback before COMMIT and SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_577 @EmpID INT AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + 5000 WHERE EmployeeID = @EmpID;
          SAVE TRANSACTION SalaryUpdated;
          UPDATE dbo.Employees SET Status = 'INACTIVE' WHERE EmployeeID = @EmpID;
          ROLLBACK TRANSACTION SalaryUpdated;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Salary, Status FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @cursor
  Scenario: SEL-578 - SAVE TRANSACTION around INSERT preserving first INSERT in final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_578 @BaseTag INT AS
      BEGIN
          BEGIN TRANSACTION;
          INSERT INTO dbo.Tags (TagID, TagName) VALUES (@BaseTag, 'KeptTag');
          SAVE TRANSACTION sp_second_tag;
          INSERT INTO dbo.Tags (TagID, TagName) VALUES (@BaseTag + 1, 'RolledBackTag');
          ROLLBACK TRANSACTION sp_second_tag;
          COMMIT TRANSACTION;
          SELECT TagID, TagName FROM dbo.Tags WHERE TagID >= @BaseTag ORDER BY TagID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @cursor
  Scenario: SEL-579 - Multiple sibling savepoints with repeated rollback and final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_579 @BatchNo INT AS
      BEGIN
          BEGIN TRANSACTION;
              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'before_sp');
              SAVE TRANSACTION sp1;
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'WARN', 'attempt1');
                  ROLLBACK TRANSACTION sp1;
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'WARN', 'attempt2');
                  ROLLBACK TRANSACTION sp1;
              SAVE TRANSACTION sp2;
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'sp2_kept');
              COMMIT TRANSACTION;
          SELECT LogLevel, Message FROM dbo.ImportLogs WHERE BatchID = @BatchNo ORDER BY LogID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @nested @cursor
  Scenario: SEL-580 - Nested savepoints with conditional rollback to inner or outer savepoint and SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_580 @BatchNo INT, @ModeFlag INT AS
      BEGIN
          BEGIN TRANSACTION;
              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'base');
              SAVE TRANSACTION sp_outer;
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'step1');
                  SAVE TRANSACTION sp_inner;
                      INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'step2');
                      IF @ModeFlag = 2
                          ROLLBACK TRANSACTION sp_inner;
                      IF @ModeFlag = 1
                          ROLLBACK TRANSACTION sp_outer;
              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'after');
          COMMIT TRANSACTION;
          SELECT LogID, Message FROM dbo.ImportLogs WHERE BatchID = @BatchNo ORDER BY LogID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @loops @cursor
  Scenario: SEL-581 - Savepoint inside WHILE loop rolling back specific iteration before SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_581 @AcctID INT AS
      BEGIN
          DECLARE @step INT = 1;
          BEGIN TRANSACTION;
              WHILE @step <= 3
              BEGIN
                  SAVE TRANSACTION sp_iter;
                  UPDATE dbo.Accounts SET Balance = Balance + 10 WHERE AccountID = @AcctID;
                  IF @step = 2
                      ROLLBACK TRANSACTION sp_iter;
                  SET @step = @step + 1;
              END;
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @cursor
  Scenario: SEL-582 - Partial savepoint rollback with conditional full ROLLBACK THROW before SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_582 @AcctID INT, @AbortAll INT AS
      BEGIN
          BEGIN TRANSACTION;
              UPDATE dbo.Accounts SET Balance = Balance + 25 WHERE AccountID = @AcctID;
              SAVE TRANSACTION sp_partial;
              UPDATE dbo.Accounts SET Balance = Balance + 50 WHERE AccountID = @AcctID;
              ROLLBACK TRANSACTION sp_partial;
              IF @AbortAll = 1
              BEGIN
                  ROLLBACK TRANSACTION;
                  THROW 51009, 'Full rollback requested after savepoint.', 1;
              END;
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @try_catch @cursor
  Scenario: SEL-583 - Savepoint inside BEGIN TRY block preserving caught TRY recovery and SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_583 @BatchNo INT AS
      BEGIN
          BEGIN TRANSACTION;
              BEGIN TRY
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'in_try_keep');
                  SAVE TRANSACTION sp_try;
                      INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'INFO', 'in_try_rb');
                      ROLLBACK TRANSACTION sp_try;
              END TRY
              BEGIN CATCH
                  INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchNo, 'ERROR', 'caught_try');
              END CATCH;
          COMMIT TRANSACTION;
          SELECT LogID, LogLevel, Message FROM dbo.ImportLogs WHERE BatchID = @BatchNo ORDER BY LogID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @cursor
  Scenario: SEL-584 - Savepoint isolating DELETE before COMMIT and summary SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_584 @DeptKey INT AS
      BEGIN
          BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Bonus = 150 WHERE DepartmentID = @DeptKey;
              SAVE TRANSACTION sp_before_del;
              DELETE FROM dbo.Employees WHERE DepartmentID = @DeptKey;
              ROLLBACK TRANSACTION sp_before_del;
          COMMIT TRANSACTION;
          SELECT EmployeeID, Name, Bonus FROM dbo.Employees WHERE DepartmentID = @DeptKey ORDER BY EmployeeID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @savepoints @nested @cursor
  Scenario: SEL-585 - Nested transaction with SAVE TRANSACTION conditional @@ROWCOUNT rollback and SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_585 @EmpID INT, @IncAmt DECIMAL(12,2), @MinSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRY
              BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = Salary + @IncAmt WHERE EmployeeID = @EmpID;
              IF @@ROWCOUNT = 0
                  THROW 51010, 'Employee not found.', 1;
              BEGIN TRANSACTION;
              SAVE TRANSACTION BeforeStatusUpdate;
              UPDATE dbo.Employees SET Status = 'REVIEW' WHERE EmployeeID = @EmpID AND Salary < @MinSal;
              IF @@ROWCOUNT > 0
              BEGIN
                  ROLLBACK TRANSACTION BeforeStatusUpdate;
              END;
              COMMIT TRANSACTION;
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0
                  ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
          SELECT EmployeeID, Name, Salary, Status FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @xact_state @cursor
  Scenario: SEL-586 - TRY CATCH transaction with XACT_STATE rollback guard THROW and SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_586 @EmpID INT, @NewSal DECIMAL(12,2) AS
      BEGIN
          BEGIN TRY
              BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = @NewSal WHERE EmployeeID = @EmpID;
              IF @NewSal <= 0
                  THROW 51011, 'Salary must be positive.', 1;
              COMMIT TRANSACTION;
              SELECT EmployeeID, Name, Salary FROM dbo.Employees WHERE EmployeeID = @EmpID;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0
                  ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @trancount @cursor
  Scenario: SEL-587 - TRY CATCH transaction with @@TRANCOUNT rollback guard THROW and SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_587 @TagKey INT, @TagLabel VARCHAR(50) AS
      BEGIN
          BEGIN TRY
              BEGIN TRANSACTION;
              INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagKey, @TagLabel);
              COMMIT TRANSACTION;
              SELECT TagID, TagName FROM dbo.Tags WHERE TagID = @TagKey;
          END TRY
          BEGIN CATCH
              IF @@TRANCOUNT > 0
                  ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @cursor
  Scenario: SEL-588 - Multi-DML TRY CATCH transaction auditing completion before SELECT cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_588 @EmpID INT, @NewSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRY
              BEGIN TRANSACTION;
              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@EmpID, 'INFO', 'SALARY_UPDATE_STARTED');
              UPDATE dbo.Employees SET Salary = @NewSal WHERE EmployeeID = @EmpID;
              IF @@ROWCOUNT = 0
              BEGIN
                  THROW 51012, 'Employee missing.', 1;
              END;
              DELETE FROM dbo.ImportLogs WHERE BatchID = @EmpID AND Message = 'SALARY_UPDATE_STARTED';
              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@EmpID, 'INFO', 'SALARY_UPDATE_COMPLETED');
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0
              BEGIN
                  ROLLBACK TRANSACTION;
              END;
              THROW;
          END CATCH;
          SELECT LogID, BatchID, Message FROM dbo.ImportLogs WHERE BatchID = @EmpID ORDER BY LogID DESC;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @diagnostics @cursor
  Scenario: SEL-589 - TRY CATCH selecting error diagnostics before THROW with outer SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_589 @EmpID INT, @NewSal DECIMAL(12,2) AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRY
              BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = @NewSal WHERE EmployeeID = @EmpID;
              IF @@ROWCOUNT = 0
                  THROW 51013, 'Employee not found.', 1;
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              SELECT
                  ERROR_NUMBER() AS ErrorNumber,
                  ERROR_MESSAGE() AS ErrorMessage,
                  ERROR_LINE() AS ErrorLine,
                  XACT_STATE() AS TransactionState,
                  @@TRANCOUNT AS TransactionCount;
              IF XACT_STATE() <> 0
                  ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
          SELECT EmployeeID, Salary FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @diagnostics @inout
  Scenario: SEL-590 - Nested TRY CATCH capturing error message and context line into OUTPUT params
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_590 @EmpID INT, @RaisePct DECIMAL(12,2), @ErrMsg NVARCHAR(4000) OUTPUT, @ErrLine INT OUTPUT AS
      BEGIN
          BEGIN TRY
              BEGIN TRANSACTION;
                  UPDATE dbo.Employees SET Salary = Salary + @RaisePct WHERE EmployeeID = @EmpID;
                  BEGIN TRY
                      BEGIN TRANSACTION;
                          IF @RaisePct <= 0
                              THROW 51014, 'Raise must be positive.', 1;
                      COMMIT TRANSACTION;
                  END TRY
                  BEGIN CATCH
                      IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                      THROW;
                  END CATCH;
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              DECLARE @Msg NVARCHAR(4000) = ERROR_MESSAGE();
              DECLARE @Ln INT = ERROR_LINE();
              IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
              SET @ErrMsg = @Msg;
              SET @ErrLine = @Ln;
          END CATCH;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @output_clause @table_variable @cursor
  Scenario: SEL-591 - Transaction INSERT OUTPUT INSERTED into @TableVar returning SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_591 @DeptKey INT AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRY
              BEGIN TRANSACTION;
              DECLARE @Archived TABLE (EmployeeID INT, EmpName VARCHAR(100), Salary DECIMAL(12,2));
              INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary)
              OUTPUT INSERTED.EmployeeID, INSERTED.Name, INSERTED.Salary
              INTO @Archived
              SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DeptKey AND Name IS NOT NULL;
              IF NOT EXISTS (SELECT 1 FROM @Archived)
                  THROW 51015, 'No employees in department.', 1;
              COMMIT TRANSACTION;
              SELECT EmployeeID, EmpName, Salary FROM @Archived ORDER BY EmployeeID;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0
                  ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @nested @cursor
  Scenario: SEL-592 - Three-level nested TRY CATCH with nested transactions savepoint and SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_592 @EmpID INT, @IncAmt DECIMAL(12,2) AS
      BEGIN
          BEGIN TRY
              BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = Salary + @IncAmt WHERE EmployeeID = @EmpID;
              BEGIN TRY
                  BEGIN TRANSACTION;
                  SAVE TRANSACTION L2Sp;
                  UPDATE dbo.Employees SET Bonus = 300 WHERE EmployeeID = @EmpID;
                  BEGIN TRY
                      BEGIN TRANSACTION;
                      INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@EmpID, 'INFO', 'L3_OK');
                      COMMIT TRANSACTION;
                  END TRY
                  BEGIN CATCH
                      IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                      THROW;
                  END CATCH;
                  COMMIT TRANSACTION;
              END TRY
              BEGIN CATCH
                  IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                  THROW;
              END CATCH;
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
          SELECT EmployeeID, Name, Salary, Bonus FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @try_catch @nested @cursor
  Scenario: SEL-593 - Five-level nested TRY CATCH transaction returning SELECT result cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_593 @EmpID INT, @IncAmt DECIMAL(12,2), @ErrLvl INT AS
      BEGIN
          SET NOCOUNT ON;
          BEGIN TRY
              BEGIN TRANSACTION;
              UPDATE dbo.Employees SET Salary = Salary + @IncAmt WHERE EmployeeID = @EmpID;
              IF @@ROWCOUNT = 0 THROW 51021, 'L1 missing', 1;
              BEGIN TRY
                  BEGIN TRANSACTION;
                  IF @ErrLvl = 2 THROW 51022, 'L2 error', 1;
                  BEGIN TRY
                      BEGIN TRANSACTION;
                      SAVE TRANSACTION L3Sp;
                      UPDATE dbo.Employees SET Email = CONCAT('l3_', EmployeeID, '@corp.com') WHERE EmployeeID = @EmpID;
                      IF @ErrLvl = 3 THROW 51023, 'L3 error', 1;
                      BEGIN TRY
                          BEGIN TRANSACTION;
                          INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@EmpID, 'INFO', 'L4');
                          IF @ErrLvl = 4 THROW 51024, 'L4 error', 1;
                          BEGIN TRY
                              BEGIN TRANSACTION;
                              INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@EmpID, 'INFO', 'L5');
                              IF @ErrLvl = 5 THROW 51025, 'L5 error', 1;
                              COMMIT TRANSACTION;
                          END TRY
                          BEGIN CATCH
                              IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                              THROW;
                          END CATCH;
                          COMMIT TRANSACTION;
                      END TRY
                      BEGIN CATCH
                          IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                          THROW;
                      END CATCH;
                      COMMIT TRANSACTION;
                  END TRY
                  BEGIN CATCH
                      IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                      THROW;
                  END CATCH;
                  COMMIT TRANSACTION;
              END TRY
              BEGIN CATCH
                  IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
                  THROW;
              END CATCH;
              COMMIT TRANSACTION;
          END TRY
          BEGIN CATCH
              IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
              THROW;
          END CATCH;
          SELECT EmployeeID, Name, Salary, Email FROM dbo.Employees WHERE EmployeeID = @EmpID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @inout
  Scenario: SEL-594 - Procedure-managed transaction with scalar SELECT INTO OUTPUT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_594 @AcctID INT, @NewBal DECIMAL(12,2), @FinalBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = @NewBal WHERE AccountID = @AcctID;
          SELECT @FinalBal = Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level3 @transactions @inout
  Scenario: SEL-595 - Procedure-managed transaction with multiple scalar aggregate OUTPUT parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_595 @DeptKey INT, @Raise DECIMAL(10,2), @EmpCnt INT OUTPUT, @TotalPay DECIMAL(12,2) OUTPUT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Salary = Salary + @Raise WHERE DepartmentID = @DeptKey;
          SELECT @EmpCnt = COUNT(*), @TotalPay = SUM(Salary) FROM dbo.Employees WHERE DepartmentID = @DeptKey;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @inout @cursor @multi_result
  Scenario: SEL-596 - Caller-owned transaction returning INOUT parameter and two SELECT cursors
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_596 @AcctID INT, @NewBal DECIMAL(12,2), @AppliedBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = @NewBal WHERE AccountID = @AcctID;
          INSERT INTO dbo.Logs (AccountID, Region) VALUES (@AcctID, 'UPDATED');
          SET @AppliedBal = @NewBal;
          COMMIT TRANSACTION;
          SELECT AccountID, Balance FROM dbo.Accounts ORDER BY AccountID;
          SELECT LogID, AccountID, Region FROM dbo.Logs ORDER BY LogID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @isolation @inout
  Scenario: SEL-597 - Transaction with ISOLATION LEVEL SERIALIZABLE and scalar OUTPUT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_597 @AcctID INT, @Delta DECIMAL(12,2), @OutBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          SET TRANSACTION ISOLATION LEVEL SERIALIZABLE;
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = Balance + @Delta WHERE AccountID = @AcctID;
          SELECT @OutBal = Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @isolation @inout
  Scenario: SEL-598 - Transaction with ISOLATION LEVEL SNAPSHOT mapped to REPEATABLE READ and scalar OUTPUT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_598 @EmpID INT, @BonusAmt DECIMAL(12,2), @OutTotal DECIMAL(12,2) OUTPUT AS
      BEGIN
          SET TRANSACTION ISOLATION LEVEL SNAPSHOT;
          BEGIN TRANSACTION;
          UPDATE dbo.Employees SET Bonus = COALESCE(Bonus, 0) + @BonusAmt WHERE EmployeeID = @EmpID;
          SELECT @OutTotal = Salary + COALESCE(Bonus, 0) FROM dbo.Employees WHERE EmployeeID = @EmpID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @legacy_error @inout
  Scenario: SEL-599 - Legacy @@ERROR non-zero rollback guard with scalar OUTPUT assignment
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_599 @AcctID INT, @Delta DECIMAL(12,2), @OutBal DECIMAL(12,2) OUTPUT AS
      BEGIN
          BEGIN TRANSACTION;
          UPDATE dbo.Accounts SET Balance = Balance + @Delta WHERE AccountID = @AcctID;
          IF @@ERROR <> 0
          BEGIN
              ROLLBACK TRANSACTION;
              RETURN;
          END;
          SELECT @OutBal = Balance FROM dbo.Accounts WHERE AccountID = @AcctID;
          COMMIT TRANSACTION;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract

  @level4 @transactions @cursor
  Scenario: SEL-600 - SET XACT_ABORT ON transaction wrapping multi-table updates and final SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE sp_sel_600 @OrderKey INT, @NewStatus VARCHAR(20) AS
      BEGIN
          SET NOCOUNT ON;
          SET XACT_ABORT ON;
          BEGIN TRANSACTION;
          UPDATE dbo.Orders SET Status = @NewStatus WHERE OrderID = @OrderKey;
          INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) VALUES (@OrderKey + 9000, @OrderKey, @NewStatus);
          COMMIT TRANSACTION;
          SELECT o.OrderID, o.Status, a.ActionTaken FROM dbo.Orders o INNER JOIN dbo.OrderAuditLog a ON o.OrderID = a.OrderID WHERE o.OrderID = @OrderKey ORDER BY a.AuditID;
      END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
