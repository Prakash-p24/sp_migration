Feature: MSSQL INSERT Stored Procedures - Basic, Multi-Row, and Parameterized
  BDD validation of Basic INSERT (INS-001 to INS-012), Multiple-row INSERT
  (INS-013 to INS-022), and Parameter-based INSERT (INS-023 to INS-034).

  @level1 @insert_basic
  Scenario: INS-001 - INSERT with explicit column list
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_001 AS BEGIN INSERT INTO dbo.Departments (DepartmentID, DepartmentName, Location, IsActive) VALUES (50, 'Research', 'Seattle', 1); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic
  Scenario: INS-002 - INSERT without column list positional values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_002 AS BEGIN INSERT INTO dbo.Suppliers VALUES (10, 'Nordic Components', 'Oslo', 'Norway'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic
  Scenario: INS-003 - INSERT specifying all table columns reordered
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_003 AS BEGIN INSERT INTO dbo.Suppliers (Country, City, SupplierName, SupplierID) VALUES ('Japan', 'Tokyo', 'Kuroda Robotics', 11); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic
  Scenario: INS-004 - INSERT with partial column list omitting nullable columns
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_004 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName) VALUES (1001, 'USER_LOGIN'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @null_handling
  Scenario: INS-005 - INSERT with explicit NULL literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_005 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details, StatusCode) VALUES (1002, 'FILE_UPLOAD', NULL, NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic
  Scenario: INS-006 - INSERT using DEFAULT keyword inside VALUES
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_006 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode, CreatedAt) VALUES (1003, 'PASSWORD_RESET', DEFAULT, DEFAULT); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic
  Scenario: INS-007 - INSERT using DEFAULT VALUES syntax
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_007 AS BEGIN INSERT INTO dbo.JobTickets DEFAULT VALUES; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @datatypes
  Scenario: INS-008 - INSERT with mixed literal data types
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_008 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (5001, 1, 1499.95, 0.0825, 1, '2025-02-14', 'INV-2025-5001'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @datatypes
  Scenario: INS-009 - INSERT with Unicode N-prefixed string literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_009 AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) VALUES (201, N'ja-JP', N'注文確認'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @edge
  Scenario: INS-010 - INSERT distinguishing empty string vs whitespace string
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_010 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (301, '', '   '); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @tsql_specific
  Scenario: INS-011 - INSERT omitting optional INTO keyword
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_011 AS BEGIN INSERT dbo.Tags (TagID, TagName) VALUES (1, 'Priority'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_basic @tsql_specific
  Scenario: INS-012 - Schema-qualified INSERT with SET NOCOUNT ON
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_012 AS BEGIN SET NOCOUNT ON; INSERT INTO dbo.RegionTargets (RegionCode, FiscalYear, TargetAmount) VALUES ('EMEA', 2025, 2500000.00); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_multi
  Scenario: INS-013 - Multi-row INSERT with single VALUES clause
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_013 AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) VALUES (101, 'Compute', 1), (102, 'Storage', 1), (103, 'Networking', 1), (104, 'Legacy', 0); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @insert_multi
  Scenario: INS-014 - Multiple separate INSERT statements into same table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_014 AS BEGIN INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (1, 'ValidateInput'); INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (2, 'ComputeTotals'); INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (3, 'PublishSummary'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi
  Scenario: INS-015 - Multiple INSERT statements with different partial column lists
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_015 AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity) VALUES (701, 'Login timeout', 'HIGH'); INSERT INTO dbo.SupportTickets (TicketID, Title, AssignedTeam, Notes) VALUES (702, 'UI alignment', 'Frontend', 'Minor CSS offset'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi
  Scenario: INS-016 - Multiple INSERT statements targeting different tables
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_016 AS BEGIN INSERT INTO dbo.Orders (OrderID, OrderNumber, CustomerID, OrderDate, TotalAmount, Status) VALUES (901, 'ORD-901', 1, '2025-02-15', 300.00, 'Created'); INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (9001, 901, 2, 6, 50.00); INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) VALUES (50001, 901, 'ORDER_CREATED'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi @parameterized
  Scenario: INS-017 - Multiple INSERT statements reusing shared input parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_017 @BatchID INT, @CreatedBy VARCHAR(50), @Region VARCHAR(30) AS BEGIN INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchID, @CreatedBy, @Region); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchID, 'INFO', 'Initialized batch for ' + @Region + ' by ' + @CreatedBy); END;
      """
    And runtime parameters {"BatchID": 42, "CreatedBy": "svc_etl", "Region": "US-EAST"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi @parameterized
  Scenario: INS-018 - Multi-row VALUES mixing literals and procedure parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_018 @TenantID INT, @DefaultCurrency CHAR(3) AS BEGIN INSERT INTO dbo.TenantSettings (TenantID, SettingKey, SettingValue, IsSystem) VALUES (@TenantID, 'CURRENCY', @DefaultCurrency, 1), (@TenantID, 'TIMEZONE', 'UTC', 1), (@TenantID, 'MAX_RETRIES', '3', 0); END;
      """
    And runtime parameters {"TenantID": 88, "DefaultCurrency": "EUR"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi @null_handling
  Scenario: INS-019 - Multi-row VALUES mixing DEFAULT and NULL across rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_019 AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) VALUES ('BETA_SEARCH', DEFAULT, 'Default state'), ('DARK_MODE', 1, NULL), ('AUDIT_EXPORT', 0, DEFAULT); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_multi @parameterized
  Scenario: INS-020 - Multi-row VALUES with per-row expressions and constants
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_020 @BasePrice DECIMAL(10,2), @DiscountPct DECIMAL(5,2) AS BEGIN INSERT INTO dbo.PricingTiers (TierCode, MinQty, UnitPrice, CreatedAt) VALUES ('STANDARD', 1, @BasePrice, GETDATE()), ('SILVER', 10, ROUND(@BasePrice * (1 - @DiscountPct / 100.0), 2), DATEADD(DAY, 1, GETDATE())), ('GOLD', 50, ROUND(@BasePrice * (1 - (@DiscountPct * 2) / 100.0), 2), DATEADD(DAY, 1, GETDATE())); END;
      """
    And runtime parameters {"BasePrice": 100.0, "DiscountPct": 10.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_multi @tsql_specific
  Scenario: INS-021 - Sequential INSERTs gated by ROWCOUNT check
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_021 @TagID INT, @TagName VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); IF @@ROWCOUNT = 1 BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@TagID, 'INFO', 'Tag inserted'); END; END;
      """
    And runtime parameters {"TagID": 55, "TagName": "Urgent"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @insert_multi @tsql_specific
  Scenario: INS-022 - Batch-limited INSERT SELECT with SET ROWCOUNT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_022 AS BEGIN SET ROWCOUNT 2; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees ORDER BY EmployeeID; SET ROWCOUNT 0; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level1 @parameterized @insert_basic
  Scenario: INS-023 - INSERT using required input parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_023 @TagID INT, @TagName VARCHAR(50) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 12, "TagName": "Finance"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @null_handling
  Scenario: INS-024 - INSERT using optional parameters defaulting to NULL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_024 @EntryID INT, @EventName VARCHAR(50), @Details VARCHAR(200) = NULL AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details) VALUES (@EntryID, @EventName, @Details); END;
      """
    And runtime parameters {"EntryID": 2001, "EventName": "PING", "Details": null}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized
  Scenario: INS-025 - INSERT using parameters with non-NULL default values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_025 @TicketID INT, @Title VARCHAR(100), @Severity VARCHAR(20) = 'LOW', @AssignedTeam VARCHAR(50) = 'Support' AS BEGIN INSERT INTO dbo.SupportTickets (TicketID, Title, Severity, AssignedTeam) VALUES (@TicketID, @Title, @Severity, @AssignedTeam); END;
      """
    And runtime parameters {"TicketID": 801, "Title": "Printer jam", "Severity": "LOW", "AssignedTeam": "Support"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @math_fn @string_fn
  Scenario: INS-026 - INSERT with arithmetic and string expressions over parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_026 @ItemID INT, @ItemName VARCHAR(50), @Qty INT, @UnitPrice DECIMAL(10,2) AS BEGIN INSERT INTO dbo.IdentityItems (ItemName, Qty, UnitPrice, TotalVal) VALUES ('SKU-' + UPPER(@ItemName), @Qty, @UnitPrice, @Qty * @UnitPrice); END;
      """
    And runtime parameters {"ItemID": 1, "ItemName": "cable", "Qty": 5, "UnitPrice": 12.5}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @null_handling
  Scenario: INS-027 - INSERT applying COALESCE fallback on nullable parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_027 @EntryID INT, @EventName VARCHAR(50), @StatusCode VARCHAR(20) = NULL AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, StatusCode) VALUES (@EntryID, @EventName, COALESCE(@StatusCode, 'AUTO_OK')); END;
      """
    And runtime parameters {"EntryID": 2002, "EventName": "SYNC", "StatusCode": null}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @parameterized @tsql_specific
  Scenario: INS-028 - INSERT returning inserted row count via OUTPUT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_028 @DepartmentID INT, @InsertedCount INT OUTPUT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @DepartmentID; SET @InsertedCount = @@ROWCOUNT; END;
      """
    And runtime parameters {"DepartmentID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @parameterized @identity
  Scenario: INS-029 - INSERT returning generated identity via OUTPUT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_029 @OrderCode VARCHAR(30), @NewParentID INT OUTPUT AS BEGIN INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SET @NewParentID = SCOPE_IDENTITY(); END;
      """
    And runtime parameters {"OrderCode": "PO-777"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @datatypes
  Scenario: INS-030 - INSERT using BIT parameter mapped to boolean semantics
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_030 @DepartmentID INT, @DeptName VARCHAR(50), @IsActive BIT AS BEGIN INSERT INTO dbo.Departments (DepartmentID, DepartmentName, IsActive) VALUES (@DepartmentID, @DeptName, @IsActive); END;
      """
    And runtime parameters {"DepartmentID": 60, "DeptName": "Security", "IsActive": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @datatypes
  Scenario: INS-031 - INSERT using DECIMAL and NVARCHAR parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_031 @LabelID INT, @Locale NVARCHAR(20), @Amount DECIMAL(12,4) AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) VALUES (@LabelID, @Locale, CAST(@Amount AS NVARCHAR(40))); END;
      """
    And runtime parameters {"LabelID": 301, "Locale": "fr-FR", "Amount": 1234.5678}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized @datatypes
  Scenario: INS-032 - INSERT using DATETIME2 and UNIQUEIDENTIFIER parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_032 @RowID INT, @GuidVal UNIQUEIDENTIFIER, @EventTs DATETIME2 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, GuidCol, Dt2Col) VALUES (@RowID, @GuidVal, @EventTs); END;
      """
    And runtime parameters {"RowID": 10, "GuidVal": "550e8400-e29b-41d4-a716-446655440000", "EventTs": "2025-03-01 10:15:30"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @parameterized @insert_select
  Scenario: INS-033 - INSERT SELECT using parameterized TOP count
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_033 @BatchSize INT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT TOP (@BatchSize) EmployeeID, Name, Department, Salary FROM dbo.Employees ORDER BY Salary DESC; END;
      """
    And runtime parameters {"BatchSize": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @parameterized
  Scenario: INS-034 - INSERT using local DECLARE variable computed from parameters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_034 @DeptID INT, @BonusRate DECIMAL(5,2) AS BEGIN DECLARE @Multiplier DECIMAL(6,2); SET @Multiplier = 1.00 + @BonusRate; INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) * @Multiplier FROM dbo.Employees WHERE DepartmentID = @DeptID GROUP BY DepartmentID; END;
      """
    And runtime parameters {"DeptID": 10, "BonusRate": 0.15}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
