@insert_select
Feature: Extra MSSQL INSERT Scenarios - String, Math, Date, Conditional, and Conversion Functions

  @level2 @string_fn
  Scenario: INS-246 - INSERT SELECT with LEN and UPPER string transformations
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_246 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT EmployeeID, UPPER(Name) + '_' + CAST(LEN(Name) AS VARCHAR(10)) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-247 - INSERT SELECT with LOWER and TRIM normalization
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_247 AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) SELECT CustomerID, LOWER(Country), TRIM(Address) FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-248 - INSERT SELECT with LTRIM and RTRIM whitespace cleaning
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_248 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT CustomerID, 'INFO', LTRIM(RTRIM(Address)) FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-249 - INSERT SELECT with LEFT and RIGHT substring slicing
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_249 AS BEGIN INSERT INTO dbo.PricingTiers (TierCode, MinQty, UnitPrice, CreatedAt) SELECT LEFT(ProductName, 3) + '_' + CAST(ProductID AS VARCHAR(5)), UnitsInStock, Price, RIGHT(ProductName, 3) FROM dbo.Products; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-250 - INSERT SELECT with SUBSTRING positional slice
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_250 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT DepartmentID, SUBSTRING(DepartmentName, 1, 4) FROM dbo.Departments; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-251 - INSERT SELECT with REPLACE email domain normalization
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_251 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT EmployeeID, Role, REPLACE(Email, '@domain.com', '@corp.local') FROM dbo.Employees WHERE Email IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-252 - INSERT SELECT with CHARINDEX locating delimiter index
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_252 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT EmployeeID, 'INFO', LEFT(Email, CHARINDEX('@', Email) - 1) FROM dbo.Employees WHERE Email IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-253 - INSERT SELECT with CONCAT multi-value assembly
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_253 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID, OrderID, CONCAT(OrderNumber, ':', Status) FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @string_fn
  Scenario: INS-254 - INSERT SELECT with CONCAT_WS separator formatting
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_254 AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) SELECT 'KEY_' + CAST(EmployeeID AS VARCHAR(5)), 1, CONCAT_WS(' - ', Name, Department, City) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-255 - INSERT with REPLICATE fixed banner padding
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_255 @Code VARCHAR(20) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (901, REPLICATE('*', 3) + @Code); END;
      """
    And runtime parameters {"Code": "ALERT"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-256 - INSERT with STUFF text overlay masking
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_256 AS BEGIN INSERT INTO dbo.LocalizedLabels (LabelID, Locale, DisplayText) SELECT CustomerID, 'en-US', STUFF(CustomerName, 2, 2, '**') FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-257 - INSERT SELECT with 3-arg CHARINDEX start offset lookup
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_257 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT EmployeeID, 'INFO', CAST(CHARINDEX('a', Name, 2) AS VARCHAR(10)) FROM dbo.Employees WHERE Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-258 - INSERT SELECT with ISNUMERIC zip code validation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_258 AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) SELECT 'ZIP_' + CAST(CustomerID AS VARCHAR(5)), ISNUMERIC(PostalCode), CustomerName FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-259 - INSERT SELECT with ABS normalizing negative balances
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_259 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) SELECT AccountID + 6000, AccountID, ABS(Balance), 0.05, 0, '2025-01-01', Region FROM dbo.Accounts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-260 - INSERT SELECT with ROUND fractional tax math
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_260 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) SELECT OrderID + 7000, CustomerID, ROUND(TotalAmount * 1.075, 2), 0.075, 1, OrderDate, OrderNumber FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-261 - INSERT SELECT with CEILING and FLOOR hours normalization
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_261 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT TimeSheetID + 9500, 101, 1, CAST(CEILING(HoursWorked) AS INT), FLOOR(HoursWorked) FROM dbo.TimeSheets; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @math_fn
  Scenario: INS-262 - INSERT SELECT with POWER and SQRT analytical formulas
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_262 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT MetricID + 9600, 101, 2, CAST(POWER(BaseVal, 2) AS INT), SQRT(Variance) FROM dbo.Metrics; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @math_fn @tsql_specific
  Scenario: INS-263 - INSERT SELECT with SIGN and modulo parity calculation
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_263 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT AccountID, 'INFO', CAST(SIGN(Balance) AS VARCHAR(5)) + ':' + CAST(AccountID % 2 AS VARCHAR(5)) FROM dbo.Accounts; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-264 - INSERT with explicit CAST numeric and decimal precision
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_264 @QtyInput VARCHAR(10), @RateInput VARCHAR(10) AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) VALUES (9701, 101, 1, CAST(@QtyInput AS INT), CAST(@RateInput AS DECIMAL(10,2))); END;
      """
    And runtime parameters {"QtyInput": "4", "RateInput": "125.50"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @datetime @tsql_specific
  Scenario: INS-265 - INSERT SELECT with CONVERT formatted dates
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_265 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details, StatusCode) SELECT OrderID + 2000, 'ORDER_SYNC', CONVERT(VARCHAR(10), CAST(OrderDate AS DATE), 120), Status FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime @tsql_specific
  Scenario: INS-266 - INSERT SELECT truncating HireDate with DATETRUNC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_266 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT EmployeeID, 'INFO', CAST(DATETRUNC(MONTH, CAST(HireDate AS DATE)) AS VARCHAR(20)) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime @tsql_specific
  Scenario: INS-267 - INSERT with DATEADD calculating net-30 due date
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_267 @InvoiceID INT, @CustomerID INT, @BaseDate DATE AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvoiceID, @CustomerID, 400.00, 0.08, 0, CAST(DATEADD(DAY, 30, @BaseDate) AS VARCHAR(20)), 'NET30'); END;
      """
    And runtime parameters {"InvoiceID": 8801, "CustomerID": 1, "BaseDate": "2025-01-15"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime @tsql_specific
  Scenario: INS-268 - INSERT SELECT with DATEDIFF measuring order shipping days
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_268 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT OrderID + 8000, OrderID, CAST(DATEDIFF(DAY, CAST(OrderDate AS DATE), CAST(ShippedDate AS DATE)) AS VARCHAR(10)) FROM dbo.Orders WHERE ShippedDate IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime @tsql_specific
  Scenario: INS-269 - INSERT with EOMONTH month-end billing anchor
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_269 @InvoiceID INT, @AnchorDate DATE AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvoiceID, 1, 250.00, 0.05, 0, CAST(EOMONTH(@AnchorDate) AS VARCHAR(20)), 'EOM'); END;
      """
    And runtime parameters {"InvoiceID": 8802, "AnchorDate": "2025-02-10"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datetime @tsql_specific
  Scenario: INS-270 - INSERT with DATEFROMPARTS constructing billing issue date
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_270 @InvoiceID INT, @Yr INT, @Mo INT, @Dy INT AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (@InvoiceID, 2, 750.00, 0.06, 0, CAST(DATEFROMPARTS(@Yr, @Mo, @Dy) AS VARCHAR(20)), 'PARTS'); END;
      """
    And runtime parameters {"InvoiceID": 8803, "Yr": 2025, "Mo": 6, "Dy": 15}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: INS-271 - INSERT SELECT with searched CASE pay band mapping
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_271 AS BEGIN INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, COALESCE(Name, 'Staff'), Department, Salary, CASE WHEN Salary >= 90000 THEN 'EXEC' WHEN Salary >= 65000 THEN 'MID' ELSE 'ENTRY' END, 1 FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @conditional
  Scenario: INS-272 - INSERT SELECT with simple CASE mapping rating codes
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_272 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) SELECT ReviewID + 50, 'REV', CASE Rating WHEN 5 THEN 'Excellent' WHEN 3 THEN 'Average' ELSE 'Other' END FROM dbo.Reviews; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-273 - INSERT SELECT with COALESCE fallback chain on contact fields
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_273 AS BEGIN INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT CustomerID, 'INFO', COALESCE(Phone, Mobile, 'NO-PHONE') FROM dbo.Customers; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-274 - INSERT SELECT with ISNULL null-safe compensation sum
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_274 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, COALESCE(Name, 'Unknown'), Department, Salary + ISNULL(Bonus, 0) FROM dbo.Employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @null_handling
  Scenario: INS-275 - INSERT SELECT with NULLIF safe division guard
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_275 AS BEGIN INSERT INTO dbo.OrderItems (OrderItemID, OrderID, ProductID, Quantity, UnitPrice) SELECT OrderID + 9800, OrderID, 1, ItemsCount, COALESCE(TotalAmount / NULLIF(ItemsCount, 0), 0.0) FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @tsql_specific
  Scenario: INS-276 - INSERT SELECT with IIF inline threshold flag
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_276 AS BEGIN INSERT INTO dbo.FeatureFlags (FlagKey, FlagState, Description) SELECT 'STOCK_' + CAST(ProductID AS VARCHAR(5)), IIF(UnitsInStock > 0, 1, 0), ProductName FROM dbo.Products; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @conditional @tsql_specific
  Scenario: INS-277 - INSERT SELECT with CHOOSE positional label selection
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_277 AS BEGIN INSERT INTO dbo.Categories (CategoryID, CategoryName, IsActive) SELECT ReviewID + 300, CHOOSE(Rating, 'One', 'Two', 'Three', 'Four', 'Five'), 1 FROM dbo.Reviews WHERE Rating BETWEEN 1 AND 5; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-278 - INSERT SELECT with LIKE prefix pattern predicate
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_278 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT ProductID + 400, ProductName FROM dbo.Products WHERE ProductName LIKE 'Pro%'; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @insert_select
  Scenario: INS-279 - INSERT SELECT with BETWEEN and IS NOT NULL compound filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_279 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE Salary BETWEEN 55000 AND 90000 AND Name IS NOT NULL; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @string_fn @tsql_specific
  Scenario: INS-280 - INSERT with FORMAT numeric label string
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_280 AS BEGIN INSERT INTO dbo.AuditEntries (EntryID, EventName, Details, StatusCode) SELECT OrderID + 4000, 'INVOICE_FMT', FORMAT(TotalAmount, 'N2'), 'OK' FROM dbo.Orders; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
