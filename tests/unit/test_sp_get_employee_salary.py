"""Test IR extraction and PL/pgSQL generation for migration test procedures."""

from src.core.pipeline import MigrationPipeline


def test_sp_get_employee_salary_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_get_employee_salary
        @EmployeeID INT
    AS
    BEGIN
        DECLARE @Bonus DECIMAL(10,2);
        SET @Bonus = 5000;

        SELECT
            EmployeeID,
            EmployeeName,
            Salary + @Bonus AS TotalSalary
        FROM Employees
        WHERE EmployeeID = @EmployeeID;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")

    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"
    ir = result["ir"]

    # 1. Header
    assert ir["header"]["procedure_name"] == "sp_get_employee_salary"
    assert ir["header"]["schema"] == "dbo"
    assert ir["header"]["source_dialect"] == "mssql"
    assert ir["header"]["target_dialect"] == "postgres"

    # 2. Parameters (first parameter is the original input parameter)
    assert ir["parameters"][0]["name"] == "EmployeeID"
    assert ir["parameters"][0]["data_type"] == "INTEGER"
    assert ir["parameters"][0]["mode"] == "IN"

    # 3. Declarations (authoritative top-level)
    assert len(ir["declarations"]) == 1
    assert ir["declarations"][0]["name"] == "Bonus"
    assert ir["declarations"][0]["data_type"] in ("DECIMAL(10,2)", "NUMERIC(10,2)")

    # 4. Body statements
    block = ir["body"]["statements"][0]
    assert block["node_type"] == "BLOCK"
    statements = block["statements"]

    # No duplicate DECLARE statement in executable body
    node_types = [stmt["node_type"] for stmt in statements]
    assert "DECLARE" not in node_types
    assert node_types == ["ASSIGNMENT", "SELECT"]

    # 5. Structured Assignment
    assignment = statements[0]
    assert assignment["node_type"] == "ASSIGNMENT"
    assert assignment["target"] == "Bonus"
    assert assignment["operator"] == "="
    assert assignment["value"] == {
        "kind": "LITERAL",
        "value": "5000",
        "literal_type": "INTEGER",
    }
    assert assignment["source_sql"] == "SET @Bonus = 5000"

    # 6. SELECT and Clean Alias
    select_stmt = statements[1]
    assert select_stmt["node_type"] == "SELECT"
    columns = select_stmt["columns"]
    assert len(columns) == 3
    assert columns[0]["name"] == "EmployeeID"
    assert columns[1]["name"] == "EmployeeName"

    # Expression column with cleaned alias (no 'AS')
    assert columns[2]["kind"] == "EXPRESSION"
    assert columns[2]["source_text"] == "Salary + @Bonus"
    assert columns[2]["alias"] == "TotalSalary"

    # Table and WHERE
    assert select_stmt["from"]["name"] == "Employees"
    assert select_stmt["where"]["kind"] == "COMPARISON"
    assert select_stmt["where"]["operator"] == "="
    assert select_stmt["where"]["left"] == {"kind": "COLUMN", "name": "EmployeeID"}
    assert select_stmt["where"]["right"] == {"kind": "VARIABLE", "name": "EmployeeID"}

    # Verify generated PL/pgSQL
    sql_gen = result["converted_code"]
    assert "CREATE OR REPLACE PROCEDURE public.sp_get_employee_salary" in sql_gen
    assert "p_employeeid integer" in sql_gen.lower()
    assert "bonus numeric(10, 2);" in sql_gen.lower() or "bonus numeric(10,2);" in sql_gen.lower()
    assert "bonus := 5000;" in sql_gen
    assert "p_employeeid" in sql_gen
    assert "ComparisonExpression" not in sql_gen
    # Verify cursor is declared and opened with the exact same consistent name
    import re
    match = re.search(r"INOUT\s+(p__migration_result_\d+)\s+refcursor", sql_gen, re.IGNORECASE)
    assert match is not None, f"Expected refcursor parameter in generated SQL: {sql_gen}"
    cursor_var = match.group(1).lower()
    assert f"open {cursor_var} for" in sql_gen.lower()


def test_while_statement_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_test_while AS
    BEGIN
        DECLARE @Count INT;
        SET @Count = 0;
        WHILE @Count < 10
        BEGIN
            SET @Count = @Count + 1;
        END
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 2
    assert statements[0]["node_type"] == "ASSIGNMENT"

    while_loop = statements[1]
    assert while_loop["node_type"] == "LOOP"
    assert while_loop["loop_type"] == "WHILE"
    assert while_loop["condition"]["kind"] == "COMPARISON"
    assert while_loop["condition"]["operator"] == "<"
    assert while_loop["condition"]["left"]["kind"] == "VARIABLE"
    assert while_loop["condition"]["left"]["name"] == "Count"
    assert while_loop["condition"]["right"]["kind"] == "LITERAL"
    assert while_loop["condition"]["right"]["value"] == "10"
    assert while_loop["condition"]["source_text"] == "@Count < 10"
    assert "condition_expression" not in while_loop

    inner_block = while_loop["statements"][0]
    assert inner_block["node_type"] == "BLOCK"
    assert inner_block["statements"][0]["node_type"] == "ASSIGNMENT"
    assert inner_block["statements"][0]["target"] == "Count"

    # Verify generated PL/pgSQL
    sql_gen = result["converted_code"]
    assert "WHILE count < 10 LOOP" in sql_gen
    assert "count := count + 1;" in sql_gen
    assert "END LOOP;" in sql_gen
    assert "ComparisonExpression" not in sql_gen


def test_while_loop_with_counter_procedure():
    """Test #4: Counter procedure with WHILE loop, PRINT and counter increment."""
    sql = """
    CREATE PROCEDURE dbo.sp_count_up AS
    BEGIN
        DECLARE @Counter INT;
        SET @Counter = 1;
        WHILE @Counter <= 5
        BEGIN
            PRINT @Counter;
            SET @Counter = @Counter + 1;
        END
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 2

    # Assignment 1: Counter = 1
    assert statements[0]["node_type"] == "ASSIGNMENT"
    assert statements[0]["target"] == "Counter"
    assert statements[0]["value"]["kind"] == "LITERAL"
    assert statements[0]["value"]["value"] == "1"

    # WHILE loop: Counter <= 5
    while_loop = statements[1]
    assert while_loop["node_type"] == "LOOP"
    assert while_loop["condition"]["kind"] == "COMPARISON"
    assert while_loop["condition"]["operator"] == "<="
    assert while_loop["condition"]["left"]["kind"] == "VARIABLE"
    assert while_loop["condition"]["left"]["name"] == "Counter"
    assert while_loop["condition"]["right"]["kind"] == "LITERAL"
    assert while_loop["condition"]["right"]["value"] == "5"

    inner_stmts = while_loop["statements"][0]["statements"]
    assert inner_stmts[0]["node_type"] == "PRINT"
    assert inner_stmts[0]["expression"]["kind"] == "VARIABLE"
    assert inner_stmts[0]["expression"]["name"] == "Counter"

    assert inner_stmts[1]["node_type"] == "ASSIGNMENT"
    assert inner_stmts[1]["target"] == "Counter"
    assert inner_stmts[1]["value"]["kind"] == "BINARY"
    assert inner_stmts[1]["value"]["operator"] == "+"

    # Verify generated PL/pgSQL: clean syntax, no leaked python expressions
    sql_gen = result["converted_code"]
    assert "CREATE OR REPLACE PROCEDURE public.sp_count_up" in sql_gen
    assert "counter integer;" in sql_gen.lower()
    assert "counter := 1;" in sql_gen
    assert "WHILE counter <= 5 LOOP" in sql_gen
    assert "RAISE NOTICE '%', counter;" in sql_gen
    assert "counter := counter + 1;" in sql_gen
    assert "END LOOP;" in sql_gen
    assert "ComparisonExpression" not in sql_gen
    assert "VariableReference" not in sql_gen


def test_print_statement_and_if_condition_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_test_print_and_if
        @Msg VARCHAR(100),
        @Status INT
    AS
    BEGIN
        PRINT 'Starting execution';
        PRINT @Msg;

        IF @Status = 1
        BEGIN
            PRINT 'Status is active';
        END
        ELSE
        BEGIN
            PRINT 'Status is inactive';
        END
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 3

    # 1. PRINT string literal
    print1 = statements[0]
    assert print1["node_type"] == "PRINT"
    assert print1["expression"]["kind"] == "LITERAL"
    assert print1["expression"]["value"] == "Starting execution"
    assert print1["expression"]["literal_type"] == "STRING"

    # 2. PRINT variable
    print2 = statements[1]
    assert print2["node_type"] == "PRINT"
    assert print2["expression"]["kind"] == "VARIABLE"
    assert print2["expression"]["name"] == "Msg"

    # 3. IF statement with structured condition and nested PRINTs
    if_stmt = statements[2]
    assert if_stmt["node_type"] == "IF"
    assert if_stmt["condition"]["kind"] == "COMPARISON"
    assert if_stmt["condition"]["operator"] == "="
    assert if_stmt["condition"]["left"]["kind"] == "VARIABLE"
    assert if_stmt["condition"]["left"]["name"] == "Status"
    assert if_stmt["condition"]["right"]["kind"] == "LITERAL"
    assert if_stmt["condition"]["right"]["value"] == "1"
    assert "condition_expression" not in if_stmt

    then_block = if_stmt["statements"][0]
    assert then_block["node_type"] == "BLOCK"
    assert then_block["statements"][0]["node_type"] == "PRINT"
    assert then_block["statements"][0]["expression"]["value"] == "Status is active"

    else_block = if_stmt["else_statements"][0]
    assert else_block["node_type"] == "BLOCK"
    assert else_block["statements"][0]["node_type"] == "PRINT"
    assert else_block["statements"][0]["expression"]["value"] == "Status is inactive"

    # Verify generated PL/pgSQL
    sql_gen = result["converted_code"]
    assert "RAISE NOTICE '%', 'Starting execution';" in sql_gen
    assert "RAISE NOTICE '%', p_msg;" in sql_gen
    assert "IF p_status = 1 THEN" in sql_gen
    assert "RAISE NOTICE '%', 'Status is active';" in sql_gen
    assert "ELSE" in sql_gen
    assert "RAISE NOTICE '%', 'Status is inactive';" in sql_gen


def test_case_expression_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_test_case
        @Salary INT,
        @Bonus INT
    AS
    BEGIN
        DECLARE @Category VARCHAR(20);
        SET @Category = CASE
            WHEN @Salary >= 50000 THEN 'High'
            ELSE 'Low'
        END;

        DECLARE @Tier VARCHAR(20);
        SET @Tier = CASE
            WHEN @Salary >= 50000 THEN
                CASE
                    WHEN @Bonus > 1000 THEN 'Top Tier'
                    ELSE 'High'
                END
            ELSE 'Standard'
        END;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 2

    # 1. Searched CASE expression
    assignment1 = statements[0]
    assert assignment1["node_type"] == "ASSIGNMENT"
    assert assignment1["target"] == "Category"
    assert assignment1["operator"] == "="

    case_val = assignment1["value"]
    assert case_val["kind"] == "CASE"
    assert len(case_val["when_clauses"]) == 1

    when0 = case_val["when_clauses"][0]
    assert when0["condition"]["kind"] == "COMPARISON"
    assert when0["condition"]["operator"] == ">="
    assert when0["condition"]["left"]["kind"] == "VARIABLE"
    assert when0["condition"]["left"]["name"] == "Salary"
    assert when0["condition"]["right"]["kind"] == "LITERAL"
    assert when0["condition"]["right"]["value"] == "50000"
    assert when0["condition"]["right"]["literal_type"] == "INTEGER"

    assert when0["then"]["kind"] == "LITERAL"
    assert when0["then"]["value"] == "High"
    assert when0["then"]["literal_type"] == "STRING"

    assert case_val["else"]["kind"] == "LITERAL"
    assert case_val["else"]["value"] == "Low"
    assert case_val["else"]["literal_type"] == "STRING"

    # 2. Nested CASE expression
    assignment2 = statements[1]
    assert assignment2["target"] == "Tier"
    nested_case = assignment2["value"]
    assert nested_case["kind"] == "CASE"
    assert len(nested_case["when_clauses"]) == 1

    inner_case = nested_case["when_clauses"][0]["then"]
    assert inner_case["kind"] == "CASE"
    assert len(inner_case["when_clauses"]) == 1
    assert inner_case["when_clauses"][0]["condition"]["operator"] == ">"
    assert inner_case["when_clauses"][0]["condition"]["left"]["name"] == "Bonus"
    assert inner_case["when_clauses"][0]["then"]["value"] == "Top Tier"
    assert inner_case["else"]["value"] == "High"
    assert nested_case["else"]["value"] == "Standard"

    # Verify generated PL/pgSQL
    sql_gen = result["converted_code"]
    assert "CASE" in sql_gen
    assert "WHEN p_salary >= 50000 THEN 'High'" in sql_gen
    assert "ELSE 'Low'" in sql_gen
    assert "WHEN p_bonus > 1000 THEN 'Top Tier'" in sql_gen


def test_insert_with_variables_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_add_employee
        @EmployeeName VARCHAR(100),
        @Salary INT
    AS
    BEGIN
        INSERT INTO Employees (EmployeeName, Salary)
        VALUES (@EmployeeName, @Salary);
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 1

    insert_stmt = statements[0]
    assert insert_stmt["node_type"] == "INSERT"
    assert insert_stmt["table"] == "Employees"
    assert insert_stmt["columns"] == ["EmployeeName", "Salary"]
    assert insert_stmt["values"] == [
        {"kind": "VARIABLE", "name": "EmployeeName"},
        {"kind": "VARIABLE", "name": "Salary"},
    ]

    # Verify generated PL/pgSQL
    sql_gen = result["converted_code"]
    assert "insert into employees (employeename, salary)" in sql_gen.lower()
    assert "values (p_employeename, p_salary);" in sql_gen.lower()


def test_update_with_where_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_update_salary
        @EmployeeID INT,
        @NewSalary INT
    AS
    BEGIN
        UPDATE Employees
        SET Salary = @NewSalary
        WHERE EmployeeID = @EmployeeID;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 1

    update_stmt = statements[0]
    assert update_stmt["node_type"] == "UPDATE"
    assert update_stmt["table"] == "Employees"
    assert update_stmt["set"] == {
        "Salary": {
            "kind": "VARIABLE",
            "name": "NewSalary",
        }
    }
    assert "set_expressions" not in update_stmt
    assert "where_expression" not in update_stmt

    assert update_stmt["where"]["kind"] == "COMPARISON"
    assert update_stmt["where"]["operator"] == "="
    assert update_stmt["where"]["left"] == {
        "kind": "COLUMN",
        "name": "EmployeeID",
    }
    assert update_stmt["where"]["right"] == {
        "kind": "VARIABLE",
        "name": "EmployeeID",
    }

    # Verify generated PL/pgSQL: parameter collision resolved with p_ prefix
    sql_gen = result["converted_code"]
    assert "update employees" in sql_gen.lower()
    assert "set salary = p_newsalary" in sql_gen.lower()
    assert "where employeeid = p_employeeid;" in sql_gen.lower()
    assert "ComparisonExpression" not in sql_gen


def test_delete_with_where_ir():
    sql = """
    CREATE PROCEDURE dbo.sp_delete_emp
        @EmployeeID INT
    AS
    BEGIN
        DELETE FROM Employees
        WHERE EmployeeID = @EmployeeID;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    statements = result["ir"]["body"]["statements"][0]["statements"]
    assert len(statements) == 1

    delete_stmt = statements[0]
    assert delete_stmt["node_type"] == "DELETE"
    assert delete_stmt["table"] == "Employees"
    assert delete_stmt["where"]["kind"] == "COMPARISON"
    assert delete_stmt["where"]["operator"] == "="
    assert delete_stmt["where"]["left"] == {
        "kind": "COLUMN",
        "name": "EmployeeID",
    }
    assert delete_stmt["where"]["right"] == {
        "kind": "VARIABLE",
        "name": "EmployeeID",
    }

    # Verify generated PL/pgSQL: parameter collision resolved with p_ prefix, structured WHERE rendered
    sql_gen = result["converted_code"]
    assert "delete from employees" in sql_gen.lower()
    assert "where employeeid = p_employeeid;" in sql_gen.lower()
    assert "ComparisonExpression" not in sql_gen


def test_single_value_select_scalar_inout():
    """Single value scalar expression without FROM maps to INOUT parameter and SELECT ... INTO."""
    sql = """
    CREATE PROCEDURE dbo.sp_test_single_scalar AS
    BEGIN
        SELECT 1;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    sql_gen = result["converted_code"]
    # Verify INOUT parameter used, no cursor
    assert "inout p_result integer" in sql_gen.lower()
    assert "select 1 into p_result;" in sql_gen.lower()
    assert "refcursor" not in sql_gen.lower()
    assert "open " not in sql_gen.lower()


def test_single_value_select_with_table_and_where():
    """Single column SELECT from table with WHERE maps to INOUT parameter, no cursor."""
    sql = """
    CREATE PROCEDURE dbo.sp_get_employee_name
        @EmployeeID INT
    AS
    BEGIN
        SELECT EmployeeName FROM Employees WHERE EmployeeID = @EmployeeID;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    sql_gen = result["converted_code"]
    assert "in p_employeeid integer" in sql_gen.lower()
    assert "inout p_employeename text" in sql_gen.lower() or "inout p_employeename varchar" in sql_gen.lower()
    assert "select employeename into p_employeename" in sql_gen.lower()
    assert "from public.employees" in sql_gen.lower()
    assert "where employeeid = p_employeeid;" in sql_gen.lower()
    assert "refcursor" not in sql_gen.lower()


def test_single_value_select_aggregate():
    """Single aggregate SELECT COUNT(*) maps to INOUT parameter, no cursor."""
    sql = """
    CREATE PROCEDURE dbo.sp_get_employee_count AS
    BEGIN
        SELECT COUNT(*) FROM Employees;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    sql_gen = result["converted_code"]
    assert "inout p_result integer" in sql_gen.lower()
    assert "select count(*) into p_result" in sql_gen.lower()
    assert "from public.employees;" in sql_gen.lower()
    assert "refcursor" not in sql_gen.lower()


def test_single_value_select_expression_with_local_var():
    """Single expression with alias and local variable maps to INOUT parameter."""
    sql = """
    CREATE PROCEDURE dbo.sp_get_total_salary
        @EmployeeID INT
    AS
    BEGIN
        DECLARE @Bonus DECIMAL(10,2);
        SET @Bonus = 5000;
        SELECT Salary + @Bonus AS TotalSalary FROM Employees WHERE EmployeeID = @EmployeeID;
    END;
    """
    pipeline = MigrationPipeline()
    result = pipeline.run(sql, "mssql", "postgres")
    assert result["status"] == "completed"
    assert result["validation"]["status"] == "passed"

    sql_gen = result["converted_code"]
    assert "in p_employeeid integer" in sql_gen.lower()
    assert "inout p_totalsalary numeric(10,2)" in sql_gen.lower() or "inout p_totalsalary numeric" in sql_gen.lower()
    assert "bonus numeric(10,2);" in sql_gen.lower() or "bonus numeric(10, 2);" in sql_gen.lower()
    assert "bonus := 5000;" in sql_gen
    assert "select salary + bonus into p_totalsalary" in sql_gen.lower()
    assert "from public.employees" in sql_gen.lower()
    assert "where employeeid = p_employeeid;" in sql_gen.lower()
    assert "refcursor" not in sql_gen.lower()

