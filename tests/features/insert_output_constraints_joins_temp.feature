Feature: MSSQL INSERT Stored Procedures - OUTPUT, Constraints, Joins/Control Flow, and Temp Objects
  BDD validation of OUTPUT Clause (INS-107 to INS-118), Constraints (INS-119 to INS-132),
  Joins and Conditional Logic (INS-133 to INS-144), and Temporary Objects (INS-145 to INS-154).

  @level3 @output_clause @tsql_specific
  Scenario: INS-107 - INSERT with OUTPUT INSERTED star direct result set
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_107 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) OUTPUT INSERTED.* VALUES (201, 'DirectOutput'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @tsql_specific
  Scenario: INS-108 - INSERT with OUTPUT selecting specific columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_108 AS BEGIN INSERT INTO dbo.Suppliers (SupplierID, SupplierName, City, Country) OUTPUT INSERTED.SupplierID, INSERTED.SupplierName VALUES (50, 'Apex Logistics', 'Zurich', 'Switzerland'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @output_clause @tsql_specific
  Scenario: INS-109 - MERGE INSERT context with OUTPUT action and INSERTED
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_109 @TagID INT, @TagName VARCHAR(50) AS BEGIN MERGE INTO dbo.Tags AS tgt USING (SELECT @TagID AS TagID, @TagName AS TagName) AS src ON tgt.TagID = src.TagID WHEN NOT MATCHED THEN INSERT (TagID, TagName) VALUES (src.TagID, src.TagName) OUTPUT $action, INSERTED.TagID, INSERTED.TagName; END;
      """
    And runtime parameters {"TagID": 202, "TagName": "MergeInsert"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @temp_objects @tsql_specific
  Scenario: INS-110 - OUTPUT INSERTED into table variable
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_110 AS BEGIN DECLARE @InsertedTags TABLE (TagID INT, TagName VARCHAR(50)); INSERT INTO dbo.Tags (TagID, TagName) OUTPUT INSERTED.TagID, INSERTED.TagName INTO @InsertedTags VALUES (203, 'CapturedInTableVar'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @temp_objects @tsql_specific
  Scenario: INS-111 - OUTPUT INSERTED into local temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_111 AS BEGIN CREATE TABLE #OutOrders (ParentID INT, OrderCode VARCHAR(30)); INSERT INTO dbo.ParentOrders (OrderCode) OUTPUT INSERTED.ParentID, INSERTED.OrderCode INTO #OutOrders VALUES ('TEMP-OUT-1'); SELECT ParentID, OrderCode FROM #OutOrders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @tsql_specific
  Scenario: INS-112 - OUTPUT returning multiple aliased columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_112 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) OUTPUT INSERTED.InvoiceID AS CreatedInvoiceId, INSERTED.ReferenceCode AS RefNum, INSERTED.Amount AS GrossAmount VALUES (5101, 1, 500.00, 0.08, 0, '2025-03-01', 'INV-5101'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @math_fn @tsql_specific
  Scenario: INS-113 - OUTPUT projecting arithmetic and string expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_113 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) OUTPUT INSERTED.OrderItemID, INSERTED.Quantity * INSERTED.UnitPrice AS LineTotal, 'ORDER-' + CAST(INSERTED.OrderID AS VARCHAR(10)) AS OrderLabel VALUES (9201, 101, 1, 4, 250.00); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @insert_multi @tsql_specific
  Scenario: INS-114 - OUTPUT captured across multi-row VALUES INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_114 AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) OUTPUT INSERTED.CategoryID, INSERTED.CategoryName VALUES (201, 'AI', 1), (202, 'ML', 1), (203, 'Data', 1); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @output_clause @insert_select @tsql_specific
  Scenario: INS-115 - OUTPUT captured during INSERT SELECT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_115 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) OUTPUT INSERTED.EmployeeID, INSERTED.Salary SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @output_clause @identity @tsql_specific
  Scenario: INS-116 - OUTPUT capturing identity ID and DEFAULT timestamp
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_116 @OrderCode VARCHAR(30) AS BEGIN INSERT INTO dbo.ParentOrders (OrderCode) OUTPUT INSERTED.ParentID, INSERTED.OrderCode, INSERTED.CreatedAt VALUES (@OrderCode); END;
      """
    And runtime parameters {"OrderCode": "TS-OUT-1"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @output_clause @temp_objects @tsql_specific
  Scenario: INS-117 - OUTPUT into table variable followed by SELECT projection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_117 AS BEGIN DECLARE @NewTickets TABLE (TicketID INT, Status VARCHAR(20)); INSERT INTO dbo.JobTickets (Notes) OUTPUT INSERTED.TicketID, INSERTED.Status INTO @NewTickets VALUES ('Nightly job'); SELECT TicketID, Status FROM @NewTickets; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @output_clause @transactions @tsql_specific
  Scenario: INS-118 - OUTPUT into table variable inside TRY CATCH transaction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_118 @TagID INT, @TagName VARCHAR(50) AS BEGIN DECLARE @LogOut TABLE (TagID INT); BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) OUTPUT INSERTED.TagID INTO @LogOut VALUES (@TagID, @TagName); COMMIT TRANSACTION; SELECT TagID FROM @LogOut; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    And runtime parameters {"TagID": 299, "TagName": "TxOutput"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @constraints @transactions
  Scenario: INS-119 - Primary key duplicate violation handling in TRY CATCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_119 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END TRY BEGIN CATCH INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@TagID, 'WARN', 'Duplicate PK rejected'); END CATCH; END;
      """
    And runtime parameters {"TagID": 1, "TagName": "DuplicateTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints @subqueries
  Scenario: INS-120 - Foreign key validation and parent lookup guard
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_120 @OrderItemID INT, @OrderID INT, @ProductID INT, @Qty INT AS BEGIN IF EXISTS (SELECT 1 FROM dbo.Orders WHERE OrderID = @OrderID) AND EXISTS (SELECT 1 FROM dbo.Products WHERE ProductID = @ProductID) BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT @OrderItemID, @OrderID, ProductID, @Qty, Price FROM dbo.Products WHERE ProductID = @ProductID; END; END;
      """
    And runtime parameters {"OrderItemID": 9301, "OrderID": 101, "ProductID": 1, "Qty": 2}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints @transactions
  Scenario: INS-121 - UNIQUE constraint violation capture and error logging
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_121 @DeptID INT, @DeptName VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Departments (DepartmentID, DepartmentName, IsActive) VALUES (@DeptID, @DeptName, 1); END TRY BEGIN CATCH IF ERROR_NUMBER() = 2627 BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@DeptID, 'ERROR', ERROR_MESSAGE()); END; END CATCH; END;
      """
    And runtime parameters {"DeptID": 10, "DeptName": "Engineering"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints
  Scenario: INS-122 - CHECK constraint boundary validation guard before INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_122 @OrderItemID INT, @OrderID INT, @Qty INT, @Price DECIMAL(10,2) AS BEGIN IF @Qty > 0 AND @Price >= 0 BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (@OrderItemID, @OrderID, 1, @Qty, @Price); END; ELSE THROW 50001, 'Quantity must be positive and price non-negative', 1; END;
      """
    And runtime parameters {"OrderItemID": 9302, "OrderID": 101, "Qty": 3, "Price": 99.95}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @constraints @null_handling
  Scenario: INS-123 - NOT NULL constraint safety via parameter coercion
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_123 @EntryID INT, @EventName VARCHAR(50) = NULL AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (@EntryID, COALESCE(NULLIF(LTRIM(RTRIM(@EventName)), ''), 'UNNAMED_EVENT')); END;
      """
    And runtime parameters {"EntryID": 3001, "EventName": null}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @constraints
  Scenario: INS-124 - DEFAULT constraint firing on omitted NOT NULL columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_124 @TicketID INT, @Title VARCHAR(100) AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title) VALUES (@TicketID, @Title); END;
      """
    And runtime parameters {"TicketID": 750, "Title": "Verify defaults"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @constraints @subqueries @insert_select
  Scenario: INS-125 - Duplicate-key avoidance via INSERT SELECT WHERE NOT EXISTS
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_125 AS BEGIN INSERT INTO dbo.Departments (DepartmentID, DepartmentName, Location, IsActive) SELECT 70, 'Platform', 'Austin', 1 WHERE NOT EXISTS (SELECT 1 FROM dbo.Departments d WHERE d.DepartmentID = 70); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints @conditional
  Scenario: INS-126 - Conditional duplicate guard using IF NOT EXISTS INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_126 @TagID INT, @TagName VARCHAR(50) AS BEGIN IF NOT EXISTS (SELECT 1 FROM dbo.Tags WHERE TagID = @TagID) BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END; END;
      """
    And runtime parameters {"TagID": 400, "TagName": "IdempotentTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @constraints @tsql_specific
  Scenario: INS-127 - Conditional insert-if-absent via MERGE statement
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_127 AS BEGIN MERGE INTO dbo.DeptPayroll AS tgt USING (SELECT DepartmentID, SUM(Salary) AS TotalSalary FROM dbo.Employees GROUP BY DepartmentID) AS src ON tgt.DepartmentID = src.DepartmentID WHEN NOT MATCHED THEN INSERT (DepartmentID, TotalSalary) VALUES (src.DepartmentID, src.TotalSalary); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @constraints @transactions @tsql_specific
  Scenario: INS-128 - Catching specific SQL Server constraint error codes 2627 2601 547
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_128 @OrderItemID INT, @OrderID INT, @ProductID INT AS BEGIN BEGIN TRY INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (@OrderItemID, @OrderID, @ProductID, 1, 10.00); END TRY BEGIN CATCH DECLARE @ErrNum INT = ERROR_NUMBER(); IF @ErrNum IN (2627, 2601) INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@OrderItemID, 'WARN', 'Duplicate key conflict'); ELSE IF @ErrNum = 547 INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@OrderItemID, 'ERROR', 'FK violation'); ELSE THROW; END CATCH; END;
      """
    And runtime parameters {"OrderItemID": 9303, "OrderID": 101, "ProductID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @constraints @tsql_specific
  Scenario: INS-129 - Multi-row duplicate-safe insert simulating IGNORE_DUP_KEY semantics
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_129 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT src.TagID, src.TagName FROM (VALUES (1, 'DupExisting'), (401, 'NewTagA'), (402, 'NewTagB')) AS src(TagID, TagName) WHERE NOT EXISTS (SELECT 1 FROM dbo.Tags t WHERE t.TagID = src.TagID); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints
  Scenario: INS-130 - Composite primary key uniqueness check before INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_130 @RegionCode VARCHAR(10), @FiscalYear INT, @TargetAmount DECIMAL(14,2) AS BEGIN IF NOT EXISTS (SELECT 1 FROM dbo.RegionTargets WHERE RegionCode = @RegionCode AND FiscalYear = @FiscalYear) INSERT INTO dbo.RegionTargets (RegionCode, FiscalYear, TargetAmount) VALUES (@RegionCode, @FiscalYear, @TargetAmount); END;
      """
    And runtime parameters {"RegionCode": "APAC", "FiscalYear": 2025, "TargetAmount": 1800000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints @transactions
  Scenario: INS-131 - Multi-table parent-child foreign key chain INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_131 @OrderCode VARCHAR(30), @Sku1 VARCHAR(20), @Sku2 VARCHAR(20) AS BEGIN BEGIN TRANSACTION; DECLARE @NewParentID INT; INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @NewParentID = SCOPE_IDENTITY(); INSERT INTO dbo.ChildItems (ParentID, Sku, Qty) VALUES (@NewParentID, @Sku1, 2), (@NewParentID, @Sku2, 5); COMMIT TRANSACTION; END;
      """
    And runtime parameters {"OrderCode": "CHAIN-1", "Sku1": "A1", "Sku2": "B2"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @constraints @subqueries
  Scenario: INS-132 - Self-referencing hierarchical foreign key INSERT validation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_132 @EmpID INT, @EmpName VARCHAR(50), @MgrID INT = NULL AS BEGIN IF @MgrID IS NULL OR EXISTS (SELECT 1 FROM dbo.Employees WHERE EmployeeID = @MgrID) BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) VALUES (@EmpID, @EmpName, 'Management', 90000.00); END; END;
      """
    And runtime parameters {"EmpID": 99, "EmpName": "NewLead", "MgrID": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @insert_select
  Scenario: INS-133 - INSERT driven by INNER JOIN source rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_133 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT o.OrderID + 1000, o.OrderID, c.CustomerName + ':' + o.Status FROM dbo.Orders o INNER JOIN dbo.Customers c ON o.CustomerID = c.CustomerID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @joins @null_handling @insert_select
  Scenario: INS-134 - INSERT driven by LEFT JOIN with COALESCE defaults
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_134 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, COALESCE(e.Name, 'Unassigned'), COALESCE(d.DepartmentName, 'NoDept'), e.Salary FROM dbo.Employees e LEFT JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @insert_select
  Scenario: INS-135 - INSERT driven by mixed INNER and LEFT JOINs
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_135 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT s.SaleID + 5000, o.OrderID, p.ProductID, s.Quantity, COALESCE(s.UnitPrice, p.Price) FROM dbo.Sales s INNER JOIN dbo.Orders o ON s.OrderID = o.OrderID LEFT JOIN dbo.Products p ON s.ProductID = p.ProductID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @joins @conditional @insert_select
  Scenario: INS-136 - INSERT using CASE expression on joined columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_136 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary, CASE WHEN d.IsActive = 1 AND e.Salary >= 75000 THEN 'Prime' WHEN d.IsActive = 1 THEN 'Core' ELSE 'InactiveDept' END, e.DepartmentID FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @subqueries
  Scenario: INS-137 - Conditional INSERT triggered only when EXISTS returns true
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_137 @DeptID INT AS BEGIN IF EXISTS (SELECT 1 FROM dbo.Employees WHERE DepartmentID = @DeptID) BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees WHERE DepartmentID = @DeptID GROUP BY DepartmentID; END; END;
      """
    And runtime parameters {"DeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @subqueries
  Scenario: INS-138 - Conditional INSERT triggered when NOT EXISTS holds
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_138 @DeptID INT, @DeptName VARCHAR(50) AS BEGIN IF NOT EXISTS (SELECT 1 FROM dbo.Departments WHERE DepartmentID = @DeptID) BEGIN INSERT INTO dbo.Departments (DepartmentID, DepartmentName, Location, IsActive) VALUES (@DeptID, @DeptName, 'Remote', 1); END; END;
      """
    And runtime parameters {"DeptID": 90, "DeptName": "Innovation"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @filtering @parameterized @insert_select
  Scenario: INS-139 - INSERT SELECT with conditional optional parameter filtering
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_139 @DepartmentID INT = NULL, @MinSalary DECIMAL(10,2) = NULL AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE (@DepartmentID IS NULL OR DepartmentID = @DepartmentID) AND (@MinSalary IS NULL OR Salary >= @MinSalary); END;
      """
    And runtime parameters {"DepartmentID": null, "MinSalary": 70000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-140 - INSERT inside IF ELSE two-path branching
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_140 @IsPriority BIT, @TicketID INT, @Title VARCHAR(100) AS BEGIN IF @IsPriority = 1 INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam) VALUES (@TicketID, @Title, 'CRITICAL', 'Escalations'); ELSE INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam) VALUES (@TicketID, @Title, 'LOW', 'General'); END;
      """
    And runtime parameters {"IsPriority": 1, "TicketID": 780, "Title": "Service down"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional
  Scenario: INS-141 - Multi-tier IF ELSE IF ELSE conditional INSERT routing
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_141 @Score INT, @Label VARCHAR(30) AS BEGIN IF @Score >= 90 INSERT INTO dbo.Tags (TagID, TagName) VALUES (901, 'PLATINUM:' + @Label); ELSE IF @Score >= 70 INSERT INTO dbo.Tags (TagID, TagName) VALUES (902, 'GOLD:' + @Label); ELSE INSERT INTO dbo.Tags (TagID, TagName) VALUES (903, 'SILVER:' + @Label); END;
      """
    And runtime parameters {"Score": 85, "Label": "Account"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @tsql_specific
  Scenario: INS-142 - INSERT inside WHILE counter loop
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_142 @MaxCount INT AS BEGIN DECLARE @i INT = 1; WHILE @i <= @MaxCount BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (@i, 'Step_' + CAST(@i AS VARCHAR(10))); SET @i = @i + 1; END; END;
      """
    And runtime parameters {"MaxCount": 4}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @conditional @pagination @tsql_specific
  Scenario: INS-143 - Chunked WHILE batch INSERT SELECT TOP loop
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_143 @BatchSize INT AS BEGIN DECLARE @Rows INT = 1; WHILE @Rows > 0 BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP (@BatchSize) e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e WHERE NOT EXISTS (SELECT 1 FROM dbo.ArchiveEmployees a WHERE a.EmployeeID = e.EmployeeID) ORDER BY e.EmployeeID; SET @Rows = @@ROWCOUNT; END; END;
      """
    And runtime parameters {"BatchSize": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @conditional @tsql_specific
  Scenario: INS-144 - WHILE loop INSERT using BREAK and CONTINUE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_144 AS BEGIN DECLARE @idx INT = 0; WHILE @idx < 6 BEGIN SET @idx = @idx + 1; IF @idx = 3 CONTINUE; IF @idx = 5 BREAK; INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (@idx, 'Loop_' + CAST(@idx AS VARCHAR(5))); END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @temp_objects @tsql_specific
  Scenario: INS-145 - Create and INSERT into local temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_145 AS BEGIN CREATE TABLE #TempEmp (EmployeeID INT, Name VARCHAR(100)); INSERT INTO #TempEmp (EmployeeID, Name) SELECT EmployeeID, Name FROM dbo.Employees WHERE DepartmentID = 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @tsql_specific
  Scenario: INS-146 - Populate local temp table then return result cursor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_146 AS BEGIN CREATE TABLE #StageTotals (DepartmentID INT, TotalPay DECIMAL(12,2)); INSERT INTO #StageTotals (DepartmentID, TotalPay) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID; SELECT DepartmentID, TotalPay FROM #StageTotals ORDER BY DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @tsql_specific
  Scenario: INS-147 - INSERT into global temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_147 AS BEGIN CREATE TABLE ##GlobalStage (TagID INT, TagName VARCHAR(50)); INSERT INTO ##GlobalStage (TagID, TagName) VALUES (1, 'GlobalA'), (2, 'GlobalB'); SELECT TagID, TagName FROM ##GlobalStage ORDER BY TagID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @tsql_specific
  Scenario: INS-148 - DECLARE and INSERT into table variable
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_148 AS BEGIN DECLARE @WorkQueue TABLE (EmployeeID INT, Salary DECIMAL(10,2)); INSERT INTO @WorkQueue (EmployeeID, Salary) SELECT EmployeeID, Salary FROM dbo.Employees WHERE Salary >= 75000; SELECT EmployeeID, Salary FROM @WorkQueue ORDER BY EmployeeID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @tsql_specific
  Scenario: INS-149 - INSERT into permanent table from table variable
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_149 AS BEGIN DECLARE @SeedTags TABLE (TagID INT, TagName VARCHAR(50)); INSERT INTO @SeedTags (TagID, TagName) VALUES (801, 'VarTag1'), (802, 'VarTag2'); INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM @SeedTags; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @tsql_specific
  Scenario: INS-150 - INSERT into permanent table from temporary table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_150 AS BEGIN CREATE TABLE #TempArchive (EmployeeID INT, Name VARCHAR(100), Department VARCHAR(50), Salary DECIMAL(10,2)); INSERT INTO #TempArchive SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = 20; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM #TempArchive; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @temp_objects @joins @tsql_specific
  Scenario: INS-151 - INSERT SELECT joining temp table with permanent table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_151 AS BEGIN CREATE TABLE #TargetDepts (DepartmentID INT); INSERT INTO #TargetDepts (DepartmentID) VALUES (10), (20); INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT e.EmployeeID, e.Name, e.Department, e.Salary FROM dbo.Employees e INNER JOIN #TargetDepts td ON e.DepartmentID = td.DepartmentID; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @temp_objects @output_clause @tsql_specific
  Scenario: INS-152 - INSERT with OUTPUT INTO table variable feeding audit INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_152 AS BEGIN DECLARE @InsertedOrders TABLE (ParentID INT, OrderCode VARCHAR(30)); INSERT INTO dbo.ParentOrders (OrderCode) OUTPUT INSERTED.ParentID, INSERTED.OrderCode INTO @InsertedOrders VALUES ('AUD-1'), ('AUD-2'); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT ParentID, 'INFO', 'Audited ' + OrderCode FROM @InsertedOrders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @temp_objects @output_clause @tsql_specific
  Scenario: INS-153 - INSERT with OUTPUT INTO temp table then DROP TABLE
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_153 AS BEGIN CREATE TABLE #NewItems (ItemID INT, ItemName VARCHAR(50)); INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal) OUTPUT INSERTED.ItemID, INSERTED.ItemName INTO #NewItems VALUES ('TempCap', 2, 12.00, 24.00); SELECT ItemID, ItemName FROM #NewItems; DROP TABLE #NewItems; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @temp_objects @tsql_specific
  Scenario: INS-154 - Nested block referencing temp table created earlier in procedure
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_154 AS BEGIN CREATE TABLE #ScopedIds (DeptID INT); INSERT INTO #ScopedIds VALUES (10); BEGIN INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT e.DepartmentID, SUM(e.Salary) FROM dbo.Employees e INNER JOIN #ScopedIds s ON e.DepartmentID = s.DeptID GROUP BY e.DepartmentID; END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
