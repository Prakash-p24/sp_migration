def test_project_scaffold_imports():
    """Basic smoke test for the project package layout."""
    import src.parsers.base_parser  # noqa: F401
    import src.ir.procedure  # noqa: F401


def test_main_is_the_migration_service_without_auth_routes():
    from src.main import app

    assert app.title == "Stored Procedure Migration"

    paths = {
        getattr(route, "path", None)
        for route in app.routes
        if getattr(route, "path", None) is not None
    }
    assert "/health_check" in paths
    assert not paths.intersection({"/login", "/register", "/auth"})


def test_migration_api_response_structure():
    """Verify that POST /api/v1/migrations returns standard enveloped response."""
    from fastapi.testclient import TestClient
    from src.main import app

    client = TestClient(app)
    sql = """
    CREATE PROCEDURE dbo.sp_simple_test AS
    BEGIN
        PRINT 'Hello World';
    END;
    """
    response = client.post(
        "/api/v1/migrations",
        json={"source": "mssql", "target": "postgres", "source_code": sql},
    )
    assert response.status_code == 200
    res_json = response.json()
    assert res_json["status_code"] == 200
    assert res_json["message"] == "Stored procedure converted successfully."
    assert set(res_json.keys()) == {"status_code", "message", "data"}
    assert res_json["data"]["source"] == "mssql"
    assert res_json["data"]["target"] == "postgres"
    assert "CREATE OR REPLACE PROCEDURE public.sp_simple_test" in res_json["data"]["converted_code"]
    assert "RAISE NOTICE '%', 'Hello World';" in res_json["data"]["converted_code"]
