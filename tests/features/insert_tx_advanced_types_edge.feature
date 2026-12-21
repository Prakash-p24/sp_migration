Feature: MSSQL INSERT Stored Procedures - Transactions, Advanced Features, Data Types, and Edge Cases
  BDD validation of Transactions/Error Handling (INS-155 to INS-168), Advanced SQL Server Features
  (INS-169 to INS-184), Data Types (INS-185 to INS-200), and Edge Cases (INS-201 to INS-210).

  @level2 @transactions
  Scenario: INS-155 - INSERT inside nested BEGIN END compound blocks
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_155 AS BEGIN BEGIN BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (501, 'NestedBlock'); END; END; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions
  Scenario: INS-156 - Multiple dependent INSERTs inside single transaction
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_156 @BatchID INT, @Region VARCHAR(30) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchID, 'tx_proc', @Region); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@BatchID, 'INFO', 'Atomic step 2'); COMMIT TRANSACTION; END;
      """
    And runtime parameters {"BatchID": 500, "Region": "EU"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions
  Scenario: INS-157 - Explicit BEGIN TRAN and COMMIT alias handling
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_157 AS BEGIN BEGIN TRAN; INSERT INTO dbo.Tags (TagID, TagName) VALUES (502, 'ExplicitCommit'); COMMIT TRAN; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-158 - Explicit ROLLBACK TRANSACTION on business rule failure
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_158 @Amount DECIMAL(12,2) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES (5201, 1, @Amount, 0.05, 0, '2025-03-01', 'INV-5201'); IF @Amount <= 0 BEGIN ROLLBACK TRANSACTION; RETURN; END; COMMIT TRANSACTION; END;
      """
    And runtime parameters {"Amount": -10.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-159 - Partial rollback using SAVE TRANSACTION savepoint
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_159 AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (503, 'KeepBeforeSavepoint'); SAVE TRANSACTION sp_step1; INSERT INTO dbo.Tags (TagID, TagName) VALUES (504, 'RollbackAfterSavepoint'); ROLLBACK TRANSACTION sp_step1; COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @tsql_specific
  Scenario: INS-160 - INSERT protected by BEGIN TRY BEGIN CATCH
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_160 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END TRY BEGIN CATCH INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@TagID, 'ERROR', 'Insert failed'); END CATCH; END;
      """
    And runtime parameters {"TagID": 505, "TagName": "TryCatchSafe"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-161 - TRY CATCH with TRANCOUNT rollback and THROW rethrow
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_161 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    And runtime parameters {"TagID": 506, "TagName": "RethrowCase"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-162 - TRY CATCH emitting custom error via RAISERROR
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_162 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRY INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END TRY BEGIN CATCH RAISERROR('Custom INSERT error for tag %d', 16, 1, @TagID); END CATCH; END;
      """
    And runtime parameters {"TagID": 507, "TagName": "RaiserrorTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-163 - SET XACT_ABORT ON transaction behavior around INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_163 AS BEGIN SET XACT_ABORT ON; BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (508, 'XactAbortA'); INSERT INTO dbo.Tags (TagID, TagName) VALUES (509, 'XactAbortB'); COMMIT TRANSACTION; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @transactions @conditional
  Scenario: INS-164 - Transaction wrapping conditional IF ELSE INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_164 @CreateDept BIT, @DeptID INT, @DeptName VARCHAR(50) AS BEGIN BEGIN TRANSACTION; IF @CreateDept = 1 INSERT INTO dbo.Departments (DepartmentID, DepartmentName, IsActive) VALUES (@DeptID, @DeptName, 1); ELSE INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (@DeptID, 'INFO', 'Skipped dept insert'); COMMIT TRANSACTION; END;
      """
    And runtime parameters {"CreateDept": 1, "DeptID": 95, "DeptName": "Labs"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @conditional @tsql_specific
  Scenario: INS-165 - Transaction wrapping WHILE loop INSERT batch
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_165 @CountLimit INT AS BEGIN DECLARE @n INT = 1; BEGIN TRANSACTION; WHILE @n <= @CountLimit BEGIN INSERT INTO dbo.Tags (TagID, TagName) VALUES (600 + @n, 'Batch_' + CAST(@n AS VARCHAR(10))); SET @n = @n + 1; END; COMMIT TRANSACTION; END;
      """
    And runtime parameters {"CountLimit": 3}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-166 - Nested TRY CATCH and nested BEGIN TRAN checks
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_166 AS BEGIN BEGIN TRY BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (510, 'OuterTx'); BEGIN TRY INSERT INTO dbo.EventSteps (StepOrder, StepName) VALUES (510, 'InnerTryStep'); END TRY BEGIN CATCH INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES (510, 'WARN', 'Inner caught'); END CATCH; COMMIT TRANSACTION; END TRY BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; THROW; END CATCH; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-167 - SET TRANSACTION ISOLATION LEVEL SERIALIZABLE around INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_167 @TagID INT, @TagName VARCHAR(50) AS BEGIN SET TRANSACTION ISOLATION LEVEL SERIALIZABLE; BEGIN TRANSACTION; IF NOT EXISTS (SELECT 1 FROM dbo.Tags WHERE TagID = @TagID) INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); COMMIT TRANSACTION; END;
      """
    And runtime parameters {"TagID": 511, "TagName": "SerializableTag"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @transactions @tsql_specific
  Scenario: INS-168 - Legacy @@ERROR non-zero check and ROLLBACK pattern
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_168 @TagID INT, @TagName VARCHAR(50) AS BEGIN BEGIN TRANSACTION; INSERT INTO dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); IF @@ERROR <> 0 BEGIN ROLLBACK TRANSACTION; RETURN; END; COMMIT TRANSACTION; END;
      """
    And runtime parameters {"TagID": 512, "TagName": "LegacyErrorCheck"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-169 - INSERT INTO table from stored procedure EXEC result set
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_169 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) EXEC dbo.sp_get_active_employees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific @parameterized
  Scenario: INS-170 - INSERT INTO table from parameterized EXEC call
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_170 @DeptID INT AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) EXEC dbo.sp_get_dept_employees @DepartmentID = @DeptID; END;
      """
    And runtime parameters {"DeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific @parameterized
  Scenario: INS-171 - INSERT INTO table from sp_executesql dynamic SQL
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_171 @DeptID INT AS BEGIN DECLARE @Sql NVARCHAR(500) = N'SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE DepartmentID = @d'; INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) EXEC sp_executesql @Sql, N'@d INT', @d = @DeptID; END;
      """
    And runtime parameters {"DeptID": 10}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-172 - INSERT using Table-Valued Parameter READONLY
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_172 @Items dbo.TagInputType READONLY AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM @Items; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @tsql_specific @insert_select
  Scenario: INS-173 - INSERT SELECT from VALUES table value constructor in FROM
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_173 AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT v.IdVal, v.NameVal FROM (VALUES (701, 'TVC_One'), (702, 'TVC_Two')) AS v(IdVal, NameVal); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-174 - INSERT shredding XML via nodes and value methods
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_174 @Payload XML AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT x.n.value('@id', 'INT'), x.n.value('.', 'VARCHAR(50)') FROM @Payload.nodes('/tags/tag') AS x(n); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-175 - INSERT parsing JSON array via OPENJSON WITH schema
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_175 @JsonDoc NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENJSON(@JsonDoc) WITH (TagID INT '$.id', TagName VARCHAR(50) '$.name'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-176 - INSERT using sp_xml_preparedocument and OPENXML
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_176 @XmlText NVARCHAR(MAX) AS BEGIN DECLARE @DocHandle INT; EXEC sp_xml_preparedocument @DocHandle OUTPUT, @XmlText; INSERT INTO dbo.Tags (TagID, TagName) SELECT TagID, TagName FROM OPENXML(@DocHandle, '/tags/tag', 1) WITH (TagID INT '@id', TagName VARCHAR(50) '@name'); EXEC sp_xml_removedocument @DocHandle; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific @joins
  Scenario: INS-177 - INSERT SELECT using CROSS APPLY table-valued expression
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_177 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT o.OrderID + 3000, o.OrderID, latest.CustomerName FROM dbo.Orders o CROSS APPLY (SELECT TOP 1 c.CustomerName FROM dbo.Customers c WHERE c.CustomerID = o.CustomerID ORDER BY c.CustomerID) latest; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific @joins
  Scenario: INS-178 - INSERT SELECT using OUTER APPLY optional match
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_178 AS BEGIN INSERT INTO dbo.OrderAuditLog (AuditID, OrderID, ActionTaken) SELECT e.EmployeeID + 4000, COALESCE(lastOrd.OrderID, 0), e.Name FROM dbo.Employees e OUTER APPLY (SELECT TOP 1 o.OrderID FROM dbo.Orders o WHERE o.EmployeeID = e.EmployeeID ORDER BY o.OrderDate DESC) lastOrd; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-179 - INSERT with table hints TABLOCK and source NOLOCK
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_179 AS BEGIN INSERT INTO dbo.ArchiveEmployees WITH (TABLOCK) (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WITH (NOLOCK) WHERE DepartmentID = 10; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-180 - INSERT into partitioned table with PARTITION function audit
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_180 @RowDate DATE, @Amount DECIMAL(12,2) AS BEGIN INSERT INTO dbo.SalesPartitioned (SaleDate, Amount) VALUES (@RowDate, @Amount); INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) VALUES ($PARTITION.pf_SalesByYear(@RowDate), 'INFO', 'Partition routed'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-181 - INSERT into system-versioned temporal table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_181 @EmpID INT, @EmpName VARCHAR(100), @Dept VARCHAR(50), @Salary DECIMAL(10,2) AS BEGIN INSERT INTO dbo.TemporalEmployees (EmployeeID, Name, Department, Salary) VALUES (@EmpID, @EmpName, @Dept, @Salary); SELECT EmployeeID, Salary FROM dbo.TemporalEmployees FOR SYSTEM_TIME ALL WHERE EmployeeID = @EmpID; END;
      """
    And runtime parameters {"EmpID": 77, "EmpName": "TemporalUser", "Dept": "Eng", "Salary": 80000.0}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @tsql_specific
  Scenario: INS-182 - INSERT into trigger-enabled table inspecting inserted state
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_182 @OrderCode VARCHAR(30) AS BEGIN INSERT INTO dbo.ParentOrders (OrderCode) VALUES (@OrderCode); SELECT ParentID, OrderCode FROM dbo.ParentOrders WHERE OrderCode = @OrderCode; END;
      """
    And runtime parameters {"OrderCode": "TRG-CHECK-1"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-183 - INSERT targeting remote linked server 4-part table
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_183 @TagID INT, @TagName VARCHAR(50) AS BEGIN INSERT INTO LinkedPgServer.RemoteDB.dbo.Tags (TagID, TagName) VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 790, "TagName": "RemoteSync"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @tsql_specific
  Scenario: INS-184 - INSERT targeting database synonym
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_184 @TagID INT, @TagName VARCHAR(50) AS BEGIN INSERT INTO dbo.syn_GlobalTags (TagID, TagName) VALUES (@TagID, @TagName); END;
      """
    And runtime parameters {"TagID": 791, "TagName": "SynonymTarget"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-185 - INSERT with BIT literals and BIT parameter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_185 @FlagParam BIT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, FlagCol) VALUES (185, @FlagParam), (1850, 0), (1851, 1); END;
      """
    And runtime parameters {"FlagParam": 1}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-186 - INSERT covering TINYINT SMALLINT INT and BIGINT bounds
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_186 @Tiny TINYINT, @Small SMALLINT, @IntVal INT, @Big BIGINT AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, TinyCol, SmallCol, IntCol, BigCol) VALUES (186, @Tiny, @Small, @IntVal, @Big); END;
      """
    And runtime parameters {"Tiny": 255, "Small": 32767, "IntVal": 2147483647, "Big": 9223372036854775807}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-187 - INSERT with high-scale DECIMAL and NUMERIC
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_187 @DecVal DECIMAL(18,6), @NumVal NUMERIC(12,2) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, NumCol) VALUES (187, @DecVal, @NumVal); END;
      """
    And runtime parameters {"DecVal": 123456.789012, "NumVal": 98765.43}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes @tsql_specific
  Scenario: INS-188 - INSERT with MONEY and SMALLMONEY values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_188 @PayAmount MONEY, @Fee SMALLMONEY AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, MoneyCol, DecCol) VALUES (188, @PayAmount, @Fee); END;
      """
    And runtime parameters {"PayAmount": 12500.75, "Fee": 19.99}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-189 - INSERT with FLOAT and REAL scientific literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_189 @FloatVal FLOAT, @RealVal REAL AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, FloatCol, RealCol) VALUES (189, @FloatVal, @RealVal); END;
      """
    And runtime parameters {"FloatVal": 3.1415926535, "RealVal": 2.71828}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-190 - INSERT with fixed-length CHAR and NCHAR values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_190 @CharCode CHAR(5), @NcharCode NCHAR(4) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, CharCol, NcharCol) VALUES (190, @CharCode, @NcharCode); END;
      """
    And runtime parameters {"CharCode": "AB   ", "NcharCode": "Z1  "}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-191 - INSERT with VARCHAR and VARCHAR MAX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_191 @ShortStr VARCHAR(50), @LongStr VARCHAR(MAX) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, VarcharCol, Notes) VALUES (191, @ShortStr, @LongStr); END;
      """
    And runtime parameters {"ShortStr": "StandardVar", "LongStr": "Unbounded text payload mapped to TEXT"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes
  Scenario: INS-192 - INSERT with NVARCHAR and NVARCHAR MAX
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_192 @UniShort NVARCHAR(50), @UniLong NVARCHAR(MAX) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, NvarcharCol, Notes) VALUES (192, @UniShort, @UniLong); END;
      """
    And runtime parameters {"UniShort": "Café", "UniLong": "Résumé and multilingual content"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes @datetime_fn
  Scenario: INS-193 - INSERT with DATE and fractional TIME
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_193 @DateVal DATE, @TimeVal TIME(7) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DateCol, TimeCol) VALUES (193, @DateVal, @TimeVal); END;
      """
    And runtime parameters {"DateVal": "2025-07-04", "TimeVal": "14:30:15.123456"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @datatypes @datetime_fn @tsql_specific
  Scenario: INS-194 - INSERT with DATETIME and SMALLDATETIME values
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_194 @DtVal DATETIME, @SmallDt SMALLDATETIME AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DtCol, Notes) VALUES (194, @DtVal, CAST(@SmallDt AS VARCHAR(30))); END;
      """
    And runtime parameters {"DtVal": "2025-06-15 08:45:30", "SmallDt": "2025-06-15 08:45:00"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @datetime_fn @tsql_specific
  Scenario: INS-195 - INSERT with DATETIME2 and DATETIMEOFFSET
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_195 @Dt2Val DATETIME2(7), @DtOff DATETIMEOFFSET(7) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, Dt2Col, DtoffCol) VALUES (195, @Dt2Val, @DtOff); END;
      """
    And runtime parameters {"Dt2Val": "2025-08-20 11:22:33.123456", "DtOff": "2025-08-20 11:22:33.123456+05:30"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @tsql_specific
  Scenario: INS-196 - INSERT with UNIQUEIDENTIFIER and NEWID
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_196 @ExplicitGuid UNIQUEIDENTIFIER AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, GuidCol) VALUES (196, @ExplicitGuid), (1960, NEWID()); END;
      """
    And runtime parameters {"ExplicitGuid": "123e4567-e89b-12d3-a456-426614174000"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @tsql_specific
  Scenario: INS-197 - INSERT with typed XML column value
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_197 @XmlPayload XML AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, XmlCol) VALUES (197, @XmlPayload); END;
      """
    And runtime parameters {"XmlPayload": "<event id='1'>ok</event>"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @datatypes @tsql_specific
  Scenario: INS-198 - INSERT with BINARY and VARBINARY hex literals
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_198 @BinParam VARBINARY(MAX) AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, BinCol, VarbinCol) VALUES (198, 0x01020304, @BinParam); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datatypes @tsql_specific
  Scenario: INS-199 - INSERT with SQL_VARIANT while omitting ROWVERSION
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_199 @VarVal SQL_VARIANT AS BEGIN INSERT INTO dbo.VersionedVariantTable (RowID, VariantPayload) VALUES (199, @VarVal); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @datatypes @tsql_specific
  Scenario: INS-200 - INSERT with HIERARCHYID GEOGRAPHY and GEOMETRY types
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_200 AS BEGIN INSERT INTO dbo.SpatialNodes (NodeID, OrgPath, GeoPoint, GeomShape) VALUES (200, hierarchyid::Parse('/1/2/'), geography::Point(37.7749, -122.4194, 4326), geometry::STGeomFromText('POINT(10 20)', 0)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge @insert_select
  Scenario: INS-201 - INSERT SELECT preserving duplicate source rows
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_201 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.FullTimeEmployees UNION ALL SELECT EmployeeID, Name, Department, Salary FROM dbo.PartTimeEmployees; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge @insert_select
  Scenario: INS-202 - INSERT SELECT yielding zero rows on empty filter
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_202 AS BEGIN INSERT INTO dbo.ArchiveEmployees (EmployeeID, Name, Department, Salary) SELECT EmployeeID, Name, Department, Salary FROM dbo.Employees WHERE 1 = 0; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge @null_handling @math_fn
  Scenario: INS-203 - INSERT with NULL-producing arithmetic and string expressions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_203 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, Notes) VALUES (203, 100.0 / NULLIF(0, 0), 'prefix-' + NULL); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge @type_conversion
  Scenario: INS-204 - INSERT relying on implicit type conversions
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_204 AS BEGIN INSERT INTO dbo.BillingInvoices (InvoiceID, CustomerID, Amount, TaxRate, IsPaid, IssueDate, ReferenceCode) VALUES ('5301', '1', 250, 0.05, 1, '2025-04-01', 998877); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge @type_conversion
  Scenario: INS-205 - INSERT testing precision scale rounding and string length boundary
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_205 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, DecCol, VarcharCol) VALUES (205, CAST(123.456789 AS DECIMAL(10,2)), LEFT('BOUNDARY_LONG_STRING_VALUE', 10)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge @string_fn
  Scenario: INS-206 - INSERT with very long string exceeding 8000 characters
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_206 AS BEGIN INSERT INTO dbo.DataTypeSandbox (RowID, Notes) VALUES (206, REPLICATE(CAST('A' AS VARCHAR(MAX)), 8500)); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level2 @edge @string_fn
  Scenario: INS-207 - INSERT with embedded quotes backslashes and SQL comment markers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_207 AS BEGIN INSERT INTO dbo.CommentLogs (CommentID, AuthorCode, CommentBody) VALUES (390, 'O''Reilly\Admin', 'Line1 -- not comment; /* keep literal */'); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level3 @edge @tsql_specific
  Scenario: INS-208 - INSERT into reserved keyword and space-containing quoted identifiers
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_208 AS BEGIN INSERT INTO dbo.[SystemTable] ([Order], [User], [Group]) VALUES (99, 'svc_user', 'admins'); INSERT INTO dbo.[Staff-List] ([First Name], [Salary $]) VALUES ('Marie', 82000.0); END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @combined @cte @window @joins
  Scenario: INS-209 - Combined multi-CTE JOIN window and nested CASE INSERT
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_209 AS BEGIN WITH DeptAvg AS (SELECT DepartmentID, AVG(Salary) AS AvgSal FROM dbo.Employees GROUP BY DepartmentID), RankedStaff AS (SELECT e.EmployeeID, e.Name, d.DepartmentName, e.Salary, da.AvgSal, ROW_NUMBER() OVER (PARTITION BY e.DepartmentID ORDER BY e.Salary DESC) AS DeptRank FROM dbo.Employees e INNER JOIN dbo.Departments d ON e.DepartmentID = d.DepartmentID INNER JOIN DeptAvg da ON e.DepartmentID = da.DepartmentID) INSERT INTO dbo.EmployeeSnapshots (EmployeeID, Name, Department, Salary, PayBand, RankPos) SELECT EmployeeID, Name, DepartmentName, Salary, CASE WHEN Salary >= AvgSal THEN CASE WHEN DeptRank = 1 THEN 'TopAboveAvg' ELSE 'AboveAvg' END ELSE 'BelowAvg' END, DeptRank FROM RankedStaff; END;
      """
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result

  @level4 @combined @insert_multi @transactions
  Scenario: INS-210 - Multi-target staging fact and audit INSERT pipeline
    Given the MSSQL stored procedure:
      """sql
      CREATE PROCEDURE dbo.sp_ins_210 @BatchID INT, @Region VARCHAR(30) AS BEGIN INSERT INTO dbo.ImportBatches (BatchID, CreatedBy, Region) VALUES (@BatchID, 'pipeline_sp', @Region); INSERT INTO dbo.DeptPayroll (DepartmentID, TotalSalary) SELECT DepartmentID, SUM(Salary) FROM dbo.Employees GROUP BY DepartmentID; INSERT INTO dbo.ImportLogs (BatchID, LogLevel, Message) SELECT @BatchID, 'INFO', 'Loaded ' + CAST(COUNT(*) AS VARCHAR(10)) + ' departments' FROM dbo.DeptPayroll; END;
      """
    And runtime parameters {"BatchID": 999, "Region": "GLOBAL"}
    When migrated from mssql to postgres
    Then the converted procedure passes PL/pgSQL structure and scope validation
    And the target SQL AST satisfies the source semantic contract
    And in-memory execution matches the source query result
