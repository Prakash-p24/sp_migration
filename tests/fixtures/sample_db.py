"""Deterministic in-memory SQLite database & schema metadata for offline SQL validation."""

import math
import sqlite3
from typing import Any


TABLE_SCHEMAS: dict[str, set[str]] = {
    "employees": {
        "employeeid",
        "Name",
        "firstname",
        "lastname",
        "department",
        "departmentid",
        "salary",
        "annualsalary",
        "bonus",
        "commission",
        "hiredate",
        "terminationdate",
        "managerid",
        "email",
        "phone",
        "mobile",
        "address",
        "city",
        "region",
        "state",
        "postalcode",
        "country",
        "status",
        "role",
        "notes",
        "actualhours",
        "budgetedhours",
        "performancerating",
    },
    "departments": {
        "departmentid",
        "departmentname",
        "name",
        "location",
        "managerid",
        "isactive",
    },
    "fulltimeemployees": {"employeeid", "Name", "department", "salary"},
    "parttimeemployees": {"employeeid", "Name", "department", "salary"},
    "customers": {
        "customerid",
        "customername",
        "city",
        "region",
        "state",
        "postalcode",
        "country",
        "address",
        "phone",
        "mobile",
        "totalspent",
        "status",
    },
    "suppliers": {"supplierid", "suppliername", "city", "country"},
    "orders": {
        "orderid",
        "ordernumber",
        "customerid",
        "employeeid",
        "orderdate",
        "shippeddate",
        "totalamount",
        "itemscount",
        "discount",
        "status",
    },
    "sales": {
        "saleid",
        "orderid",
        "employeeid",
        "productid",
        "region",
        "category",
        "quantity",
        "unitprice",
        "discount",
        "amount",
        "saledate",
    },
    "products": {"productid", "productname", "category", "price", "unitsinstock"},
    "accounts": {"accountid", "region", "balance"},
    "timesheets": {"timesheetid", "employeeid", "hoursworked"},
    "metrics": {"metricid", "baseval", "variance"},
    "regionaloffices": {"officeid", "city", "region"},
    "logs": {"logid", "accountid", "region"},
    "tablea": {"id", "primaryref", "secondaryref"},
    "tableb": {"id", "refid", "altrefid"},
    "warehouses": {"warehouseid", "city"},
    "inactivestores": {"storeid", "city"},
    "targetmarkets": {"marketid", "city"},
    "blacklistedcities": {"cityid", "city"},
    "billofmaterials": {"partid", "subpartid", "quantity"},
    "grades": {"gradeid", "score"},
    "reviews": {"reviewid", "rating"},
    "systemtable": {"order", "user", "group"},
    "staff-list": {"first name", "salary $"},
    "disciplinaryactions": {"actionid", "employeeid"},
    "invoices": {"invoiceid", "customerid"},
    "defaulters": {"defaulterid", "customerid"},
    "blacklist": {"blacklistid", "customerid"},
    "systemaccesslog": {"user", "group", "order"},
    "localtemp": {"employeeid", "Name", "salary"},
    "archiveemployees": {"employeeid", "Name", "department", "salary"},
    "deptpayroll": {"departmentid", "totalsalary"},
    "tags": {"tagid", "tagname"},
    "regiontargets": {"regioncode", "fiscalyear", "targetamount"},
    "categories": {"categoryid", "categoryname", "isactive"},
    "eventsteps": {"steporder", "stepname"},
    "supporttickets": {"ticketid", "title", "severity", "assignedteam", "notes"},
    "orderitems": {"orderitemid", "orderid", "productid", "quantity", "unitprice"},
    "orderauditlog": {"auditid", "orderid", "actiontaken"},
    "importbatches": {"batchid", "createdby", "region"},
    "importlogs": {"logid", "batchid", "loglevel", "message"},
    "tenantsettings": {"tenantid", "settingkey", "settingvalue", "issystem"},
    "featureflags": {"flagkey", "flagstate", "description"},
    "pricingtiers": {"tiercode", "minqty", "unitprice", "createdat"},
    "auditentries": {"entryid", "eventname", "details", "statuscode", "createdat"},
    "jobtickets": {"ticketid", "status", "createdat", "notes"},
    "billinginvoices": {"invoiceid", "customerid", "amount", "taxrate", "ispaid", "issuedate", "referencecode"},
    "localizedlabels": {"labelid", "locale", "displaytext"},
    "commentlogs": {"commentid", "authorcode", "commentbody"},
    "identityitems": {"itemid", "itemname", "qty", "unitprice", "totalval"},
    "parentorders": {"parentid", "ordercode", "createdat"},
    "childitems": {"childid", "parentid", "sku", "qty"},
    "employeesnapshots": {"employeeid", "Name", "department", "salary", "payband", "rankpos"},
    "temporalemployees": {"employeeid", "name", "department", "salary"},
    "datatypesandbox": {"rowid", "flagcol", "tinycol", "smallcol", "intcol", "bigcol", "deccol", "numcol", "moneycol", "floatcol", "realcol", "charcol", "varcharcol", "ncharcol", "nvarcharcol", "datecol", "timecol", "dtcol", "dt2col", "dtoffcol", "guidcol", "xmlcol", "bincol", "varbincol", "notes"},
}


SEED_SQL = """
CREATE TABLE Employees (
    EmployeeID INTEGER PRIMARY KEY,
    Name TEXT,
    FirstName TEXT,
    LastName TEXT,
    Department TEXT,
    DepartmentID INTEGER,
    Salary REAL,
    AnnualSalary REAL,
    Bonus REAL,
    Commission REAL,
    HireDate TEXT,
    TerminationDate TEXT,
    ManagerID INTEGER,
    Email TEXT,
    Phone TEXT,
    Mobile TEXT,
    Address TEXT,
    City TEXT,
    Region TEXT,
    State TEXT,
    PostalCode TEXT,
    Country TEXT,
    Status TEXT,
    Role TEXT,
    Notes TEXT,
    ActualHours REAL,
    BudgetedHours REAL,
    PerformanceRating REAL
);

INSERT INTO Employees VALUES
    (1, 'John Doe', 'John', 'Doe', 'Engineering', 10, 75000.0, 75000.0, 5000.0, 0.0, '2020-01-15', NULL, NULL, 'john@domain.com', '555-0101', '555-9101', '1 Main St', 'New York', 'East', 'NY', '10001', 'USA', 'Active', 'Senior', 'Top performer', 40.0, 40.0, 4.5),
    (2, 'Jane Smith', 'Jane', 'Smith', 'Sales', 20, 85000.0, 85000.0, NULL, 1200.0, '2021-03-10', NULL, 1, 'jane@domain.com', '555-0102', NULL, '2 Oak Ave', 'London', 'West', 'LDN', 'EC1A', 'UK', 'Active', 'Lead', NULL, 42.0, 40.0, 4.8),
    (3, 'Alice Brown', 'Alice', 'Brown', 'Engineering', 10, 95000.0, 95000.0, 8000.0, 0.0, '2019-07-01', NULL, 1, 'alice@domain.com', '555-0103', '555-9103', '3 Pine Rd', 'New York', 'East', 'NY', '10002', 'USA', 'Active', 'Principal', 'Architect', 45.0, 40.0, 5.0),
    (4, 'Bob Lee', 'Bob', 'Lee', 'Sales', 20, 45000.0, 45000.0, NULL, 500.0, '2022-05-20', '2023-12-31', 2, 'bob@other.com', NULL, '555-9104', '4 Elm St', 'Berlin', 'West', 'BE', '10115', 'Germany', 'Inactive', 'Junior', '', 38.0, 40.0, 3.2),
    (5, NULL, NULL, 'Unknown', 'Support', 30, 40000.0, 40000.0, 0.0, NULL, '2023-02-11', NULL, 2, NULL, NULL, NULL, NULL, 'Chicago', 'East', 'IL', '60601', 'USA', 'Active', 'Staff', NULL, 40.0, 40.0, 3.8),
    (6, 'Tie User', 'Tie', 'User', 'Engineering', 10, 75000.0, 75000.0, 2000.0, 0.0, '2021-11-05', NULL, 3, 'tie@domain.com', '555-0106', '555-9106', '6 Cedar Ln', 'New York', 'East', 'NY', '10003', 'USA', 'Active', 'Engineer', 'Solid', 40.0, 40.0, 4.1),
    (7, 'Charlie Ray', 'Charlie', 'Ray', 'Engineering', 10, 62000.0, 62000.0, 1500.0, 0.0, '2022-01-10', NULL, 3, 'charlie@domain.com', '555-0107', NULL, '7 Maple Dr', 'Boston', 'East', 'MA', '02101', 'USA', 'Active', 'Engineer', 'Good', 40.0, 40.0, 4.0),
    (8, 'Dana White', 'Dana', 'White', 'Engineering', 10, 58000.0, 58000.0, 1000.0, 0.0, '2022-08-18', NULL, 3, 'dana@domain.com', '555-0108', NULL, '8 Birch Ct', 'Austin', 'West', 'TX', '73301', 'USA', 'Active', 'Engineer', NULL, 40.0, 40.0, 3.9),
    (9, 'Evan Fox', 'Evan', 'Fox', 'Engineering', 10, 54000.0, 54000.0, 500.0, 0.0, '2023-04-01', NULL, 3, 'evan@domain.com', '555-0109', NULL, '9 Spruce Way', 'Seattle', 'West', 'WA', '98101', 'USA', 'Active', 'Engineer', 'New', 40.0, 40.0, 3.7);

CREATE TABLE Departments (
    DepartmentID INTEGER PRIMARY KEY,
    DepartmentName TEXT,
    Name TEXT,
    Location TEXT,
    ManagerID INTEGER,
    IsActive INTEGER
);

INSERT INTO Departments VALUES
    (10, 'Engineering', 'Engineering', 'New York', 1, 1),
    (20, 'Sales', 'Sales', 'London', 2, 1),
    (30, 'Support', 'Support', 'New York', 2, 1),
    (40, 'Legal', 'Legal', 'Chicago', NULL, 0);

CREATE TABLE FullTimeEmployees (
    EmployeeID INTEGER,
    Name TEXT,
    Department TEXT,
    Salary REAL
);

INSERT INTO FullTimeEmployees VALUES
    (1, 'John Doe', 'Engineering', 75000.0),
    (2, 'Jane Smith', 'Sales', 85000.0);

CREATE TABLE PartTimeEmployees (
    EmployeeID INTEGER,
    Name TEXT,
    Department TEXT,
    Salary REAL
);

INSERT INTO PartTimeEmployees VALUES
    (2, 'Jane Smith', 'Sales', 85000.0),
    (10, 'Sam Temp', 'Support', 30000.0);

CREATE TABLE Customers (
    CustomerID INTEGER PRIMARY KEY,
    CustomerName TEXT,
    City TEXT,
    Region TEXT,
    State TEXT,
    PostalCode TEXT,
    Country TEXT,
    Address TEXT,
    Phone TEXT,
    Mobile TEXT,
    TotalSpent REAL,
    Status TEXT
);

INSERT INTO Customers VALUES
    (1, 'Acme Corp', 'New York', 'East', 'NY', '10001', 'USA', '  10 Broadway ', '212-555-1001', '917-555-1001', 5000.0, 'Active'),
    (2, 'Beta Ltd', 'London', 'West', 'LDN', '20002', 'UK', '22 Baker St  ', NULL, '44-555-2002', 3200.0, 'Active'),
    (3, 'Gamma Inc', 'New York', 'East', 'NY', '10005', 'USA', ' 30 Wall St', '212-555-3003', NULL, 1500.0, 'Inactive'),
    (4, 'Delta Co', 'Berlin', 'West', 'BE', '10115', 'Germany', '40 Unter den Linden', NULL, NULL, 7800.0, 'Active');

CREATE TABLE Suppliers (
    SupplierID INTEGER PRIMARY KEY,
    SupplierName TEXT,
    City TEXT,
    Country TEXT
);

INSERT INTO Suppliers VALUES
    (1, 'SupplyOne', 'New York', 'USA'),
    (2, 'SupplyTwo', 'Paris', 'France');

CREATE TABLE Orders (
    OrderID INTEGER PRIMARY KEY,
    OrderNumber TEXT,
    CustomerID INTEGER,
    EmployeeID INTEGER,
    OrderDate TEXT,
    ShippedDate TEXT,
    TotalAmount REAL,
    ItemsCount INTEGER,
    Discount REAL,
    Status TEXT
);

INSERT INTO Orders VALUES
    (101, 'ORD-101', 1, 1, '2024-01-10', '2024-01-12', 1200.0, 4, 0.05, 'Completed'),
    (102, 'ORD-102', 2, 2, '2024-02-15', NULL, 500.0, 0, 0.0, 'Pending'),
    (103, 'ORD-103', 1, 3, '2024-03-20', '2024-03-22', 1750.0, 3, 0.10, 'Shipped');

CREATE TABLE Products (
    ProductID INTEGER PRIMARY KEY,
    ProductName TEXT,
    Category TEXT,
    Price REAL,
    UnitsInStock INTEGER
);

INSERT INTO Products VALUES
    (1, 'Pro Laptop', 'Hardware', 1500.0, 25),
    (2, 'Pro Mouse', 'Hardware', 50.0, 5),
    (3, 'Office Suite', 'Software', 300.0, 0);

CREATE TABLE Sales (
    SaleID INTEGER PRIMARY KEY,
    OrderID INTEGER,
    EmployeeID INTEGER,
    ProductID INTEGER,
    Region TEXT,
    Category TEXT,
    Quantity INTEGER,
    UnitPrice REAL,
    Discount REAL,
    Amount REAL,
    SaleDate TEXT
);

INSERT INTO Sales VALUES
    (1, 101, 1, 1, 'North', 'Hardware', 120, 10.0, 0.05, 1200.0, '2024-01-05'),
    (2, 102, 2, 3, 'North', 'Software', 40, 20.0, 0.0, 800.0, '2024-01-06'),
    (3, 103, 3, 1, 'South', 'Hardware', 150, 10.0, 0.10, 1500.0, '2024-01-07'),
    (4, 103, 2, 2, 'South', 'Hardware', 60, 10.0, 0.0, 600.0, '2024-01-08');

CREATE TABLE Accounts (AccountID INTEGER PRIMARY KEY, Region TEXT, Balance REAL);
INSERT INTO Accounts VALUES (1, 'North', -250.5), (2, 'South', 1200.0);

CREATE TABLE TimeSheets (TimeSheetID INTEGER PRIMARY KEY, EmployeeID INTEGER, HoursWorked REAL);
INSERT INTO TimeSheets VALUES (1, 1, 37.4), (2, 2, 41.8);

CREATE TABLE Metrics (MetricID INTEGER PRIMARY KEY, BaseVal REAL, Variance REAL);
INSERT INTO Metrics VALUES (1, 5.0, 16.0), (2, 10.0, 25.0);

CREATE TABLE RegionalOffices (OfficeID INTEGER PRIMARY KEY, City TEXT, Region TEXT);
INSERT INTO RegionalOffices VALUES (1, 'New York', 'East'), (2, 'Seattle', 'West');

CREATE TABLE Logs (LogID INTEGER PRIMARY KEY, AccountID INTEGER, Region TEXT);
INSERT INTO Logs VALUES (10, 1, 'North'), (20, 2, 'West');

CREATE TABLE TableA (ID INTEGER PRIMARY KEY, PrimaryRef INTEGER, SecondaryRef INTEGER);
INSERT INTO TableA VALUES (1, 100, 200), (2, 300, 400);

CREATE TABLE TableB (ID INTEGER PRIMARY KEY, RefID INTEGER, AltRefID INTEGER);
INSERT INTO TableB VALUES (10, 100, 999), (20, 888, 400);

CREATE TABLE Warehouses (WarehouseID INTEGER PRIMARY KEY, City TEXT);
INSERT INTO Warehouses VALUES (1, 'Berlin'), (2, 'Paris');

CREATE TABLE InactiveStores (StoreID INTEGER PRIMARY KEY, City TEXT);
INSERT INTO InactiveStores VALUES (1, 'Paris');

CREATE TABLE TargetMarkets (MarketID INTEGER PRIMARY KEY, City TEXT);
INSERT INTO TargetMarkets VALUES (1, 'New York'), (2, 'London');

CREATE TABLE BlacklistedCities (CityID INTEGER PRIMARY KEY, City TEXT);
INSERT INTO BlacklistedCities VALUES (1, 'Paris');

CREATE TABLE BillOfMaterials (PartID INTEGER, SubPartID INTEGER, Quantity INTEGER);
INSERT INTO BillOfMaterials VALUES (1, 2, 3), (2, 3, 4);

CREATE TABLE Grades (GradeID INTEGER PRIMARY KEY, Score INTEGER);
INSERT INTO Grades VALUES (1, 95), (2, 82), (3, 74), (4, 55);

CREATE TABLE Reviews (ReviewID INTEGER PRIMARY KEY, Rating INTEGER);
INSERT INTO Reviews VALUES (1, 5), (2, 3);

CREATE TABLE SystemTable ("Order" INTEGER, "User" TEXT, "Group" TEXT);
INSERT INTO SystemTable VALUES (1, 'admin', 'wheel');

CREATE TABLE "Staff-List" ("First Name" TEXT, "Salary $" REAL);
INSERT INTO "Staff-List" VALUES ('John', 75000.0);

CREATE TABLE DisciplinaryActions (ActionID INTEGER PRIMARY KEY, EmployeeID INTEGER);
INSERT INTO DisciplinaryActions VALUES (1, 4);

CREATE TABLE Invoices (InvoiceID INTEGER PRIMARY KEY, CustomerID INTEGER);
INSERT INTO Invoices VALUES (1, 2), (2, 3);

CREATE TABLE Defaulters (DefaulterID INTEGER PRIMARY KEY, CustomerID INTEGER);
INSERT INTO Defaulters VALUES (1, 3);

CREATE TABLE Blacklist (BlacklistID INTEGER PRIMARY KEY, CustomerID INTEGER);
INSERT INTO Blacklist VALUES (1, 4);

CREATE TABLE SystemAccessLog ("User" TEXT, "Group" TEXT, "Order" INTEGER);
INSERT INTO SystemAccessLog VALUES ('alice', 'ops', 1);

CREATE TABLE LocalTemp (EmployeeID INTEGER, Name TEXT, Salary REAL);
INSERT INTO LocalTemp VALUES (1, 'John Doe', 75000.0);

CREATE TABLE ArchiveEmployees (EmployeeID INTEGER, Name TEXT, Department TEXT, Salary REAL);

CREATE TABLE DeptPayroll (DepartmentID INTEGER, TotalSalary REAL);

CREATE TABLE Tags (TagID INTEGER PRIMARY KEY, TagName TEXT NOT NULL);
CREATE TABLE RegionTargets (RegionCode TEXT, FiscalYear INTEGER, TargetAmount REAL, PRIMARY KEY (RegionCode, FiscalYear));
CREATE TABLE Categories (CategoryID INTEGER PRIMARY KEY, CategoryName TEXT NOT NULL, IsActive INTEGER NOT NULL);
CREATE TABLE EventSteps (StepOrder INTEGER PRIMARY KEY, StepName TEXT NOT NULL);
CREATE TABLE SupportTickets (TicketID INTEGER PRIMARY KEY, Title TEXT NOT NULL, Severity TEXT NOT NULL DEFAULT 'MEDIUM', AssignedTeam TEXT NOT NULL DEFAULT 'Triage', Notes TEXT);
CREATE TABLE OrderItems (OrderItemID INTEGER PRIMARY KEY, OrderID INTEGER, ProductID INTEGER, Quantity INTEGER, UnitPrice REAL);
CREATE TABLE OrderAuditLog (AuditID INTEGER PRIMARY KEY, OrderID INTEGER, ActionTaken TEXT);
CREATE TABLE ImportBatches (BatchID INTEGER PRIMARY KEY, CreatedBy TEXT, Region TEXT);
CREATE TABLE ImportLogs (LogID INTEGER PRIMARY KEY AUTOINCREMENT, BatchID INTEGER, LogLevel TEXT, Message TEXT);
CREATE TABLE TenantSettings (TenantID INTEGER, SettingKey TEXT, SettingValue TEXT, IsSystem INTEGER, PRIMARY KEY (TenantID, SettingKey));
CREATE TABLE FeatureFlags (FlagKey TEXT PRIMARY KEY, FlagState INTEGER NOT NULL DEFAULT 0, Description TEXT DEFAULT 'No description');
CREATE TABLE PricingTiers (TierCode TEXT PRIMARY KEY, MinQty INTEGER NOT NULL, UnitPrice REAL NOT NULL, CreatedAt TEXT NOT NULL);
CREATE TABLE AuditEntries (EntryID INTEGER PRIMARY KEY, EventName TEXT NOT NULL, Details TEXT, StatusCode TEXT DEFAULT 'PENDING', CreatedAt TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE JobTickets (TicketID INTEGER PRIMARY KEY AUTOINCREMENT, Status TEXT NOT NULL DEFAULT 'OPEN', CreatedAt TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, Notes TEXT);
CREATE TABLE BillingInvoices (InvoiceID INTEGER PRIMARY KEY, CustomerID INTEGER, Amount REAL, TaxRate REAL, IsPaid INTEGER, IssueDate TEXT, ReferenceCode TEXT);
CREATE TABLE LocalizedLabels (LabelID INTEGER PRIMARY KEY, Locale TEXT, DisplayText TEXT);
CREATE TABLE CommentLogs (CommentID INTEGER PRIMARY KEY, AuthorCode TEXT, CommentBody TEXT NOT NULL);
CREATE TABLE IdentityItems (ItemID INTEGER PRIMARY KEY AUTOINCREMENT, ItemName TEXT, Qty INTEGER, UnitPrice REAL, TotalVal REAL);
CREATE TABLE ParentOrders (ParentID INTEGER PRIMARY KEY AUTOINCREMENT, OrderCode TEXT, CreatedAt TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE ChildItems (ChildID INTEGER PRIMARY KEY AUTOINCREMENT, ParentID INTEGER, Sku TEXT, Qty INTEGER);
CREATE TABLE EmployeeSnapshots (EmployeeID INTEGER, Name TEXT, Department TEXT, Salary REAL, PayBand TEXT, RankPos INTEGER);
CREATE TABLE TemporalEmployees (EmployeeID INTEGER PRIMARY KEY, Name TEXT, Department TEXT, Salary REAL);
INSERT INTO TemporalEmployees VALUES
    (1, 'John Doe', 'Engineering', 75000.0),
    (2, 'Jane Smith', 'Sales', 85000.0),
    (3, 'Alice Brown', 'Engineering', 95000.0);
CREATE TABLE DataTypeSandbox (RowID INTEGER PRIMARY KEY, FlagCol INTEGER, TinyCol INTEGER, SmallCol INTEGER, IntCol INTEGER, BigCol INTEGER, DecCol REAL, NumCol REAL, MoneyCol REAL, FloatCol REAL, RealCol REAL, CharCol TEXT, VarcharCol TEXT, NcharCol TEXT, NvarcharCol TEXT, DateCol TEXT, TimeCol TEXT, DtCol TEXT, Dt2Col TEXT, DtoffCol TEXT, GuidCol TEXT, XmlCol TEXT, BinCol TEXT, VarbinCol TEXT, Notes TEXT);
"""


def _fn_left(s: Any, n: Any) -> str | None:
    return None if s is None or n is None else str(s)[: int(n)]


def _fn_right(s: Any, n: Any) -> str | None:
    if s is None or n is None:
        return None
    val = int(n)
    return "" if val <= 0 else str(s)[-val:]


def _fn_ceiling(x: Any) -> int | None:
    return None if x is None else math.ceil(float(x))


def _fn_floor(x: Any) -> int | None:
    return None if x is None else math.floor(float(x))


def _fn_power(x: Any, y: Any) -> float | None:
    return None if x is None or y is None else math.pow(float(x), float(y))


def _fn_sqrt(x: Any) -> float | None:
    return None if x is None else math.sqrt(float(x))


def _fn_concat_ws(sep: Any, *args: Any) -> str:
    s = "" if sep is None else str(sep)
    return s.join(str(a) for a in args if a is not None)


def _fn_age(a: Any, b: Any) -> float | None:
    return None if a is None or b is None else 1.0


def _fn_repeat(s: Any, n: Any) -> str | None:
    if s is None or n is None:
        return None
    return str(s) * max(0, int(n))


def _fn_date_from_parts(year: Any, month: Any, day: Any) -> str | None:
    if year is None or month is None or day is None:
        return None
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def create_memory_db() -> sqlite3.Connection:
    """Create and seed a fresh in-memory SQLite database with PG/SQL helper functions."""
    con = sqlite3.connect(":memory:")
    con.create_function("LEFT", 2, _fn_left)
    con.create_function("RIGHT", 2, _fn_right)
    con.create_function("CEILING", 1, _fn_ceiling)
    con.create_function("FLOOR", 1, _fn_floor)
    con.create_function("POWER", 2, _fn_power)
    con.create_function("SQRT", 1, _fn_sqrt)
    con.create_function("CONCAT_WS", -1, _fn_concat_ws)
    con.create_function("AGE", 2, _fn_age)
    con.create_function("REPEAT", 2, _fn_repeat)
    con.create_function("REPLICATE", 2, _fn_repeat)
    con.create_function("DATE_FROM_PARTS", 3, _fn_date_from_parts)
    con.create_function("MAKE_DATE", 3, _fn_date_from_parts)
    con.executescript(SEED_SQL)
    return con


def execute_query_on_db(
    con: sqlite3.Connection,
    sql_statements: list[str],
    created_table: str | None = None,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Execute SQL statements on in-memory DB and return (columns, rows)."""
    last_cols: list[str] = []
    last_rows: list[tuple[Any, ...]] = []

    for stmt in sql_statements:
        cur = con.execute(stmt)
        if cur.description:
            last_cols = [d[0].lower() for d in cur.description]
            last_rows = cur.fetchall()

    if created_table:
        cur = con.execute(f"SELECT * FROM {created_table}")
        if cur.description:
            last_cols = [d[0].lower() for d in cur.description]
            last_rows = cur.fetchall()

    return last_cols, last_rows
