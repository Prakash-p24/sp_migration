from unittest.mock import patch

import pytest

from src.converters.mssql_to_postgres.procedure_converter import (
    MSSQLProcedureConverter,
)
from src.database.metadata_reader import ProcedureMappings
from src.generators.postgres_generator import (
    PostgreSQLGenerationError,
    PostgreSQLGenerator,
)
from src.parsers.mssql_parser import MSSQLParser
from src.visitors.mssql_ir_visitor import MSSQLIRVisitor
from scripts.seed_mssql_postgres import MAPPINGS
from tests.integration.test_select_bdd_suite import load_all_bdd_scenarios


_XACT_SCENARIOS = {
    scn["id"]: scn["sql"]
    for scn in load_all_bdd_scenarios(pattern="xact_state_diagnostics.feature")
}

_XACT_STATE_REASON = (
    "XACT_STATE() tri-state transaction status cannot be safely translated "
    "outside a pure CATCH rollback guard in PostgreSQL."
)
_MAPPINGS = ProcedureMappings(
    data_types={"INT": "INTEGER", "INTEGER": "INTEGER"},
    function_handlers={"XACT_STATE": "xact_state_handler"},
    function_handler_options={
        "XACT_STATE": {"unsupported_outside_guard_reason": _XACT_STATE_REASON}
    },
    syntax={"TRY...CATCH": "BEGIN...EXCEPTION"},
    syntax_metadata={"TRY...CATCH": {"handler_name": "try_catch_handler"}},
)


def _convert(source_sql):
    source_ir = MSSQLIRVisitor().visit(MSSQLParser().parse(source_sql))[0]
    with patch(
        "src.converters.mssql_to_postgres.procedure_converter.load_procedure_mappings",
        return_value=_MAPPINGS,
    ):
        return MSSQLProcedureConverter().convert(source_ir)


@pytest.mark.parametrize(
    "scenario_id",
    ["XACT-001", "XACT-002", "XACT-003", "XACT-004"],
)
def test_non_guard_xact_state_is_reported_without_fake_value(scenario_id):
    converted = _convert(_XACT_SCENARIOS[scenario_id])

    assert any(
        warning.get("reason_code") == "XACT_STATE_UNSUPPORTED"
        for warning in converted.metadata["warnings"]
    )
    assert not any(
        warning.get("code") == "FUNCTION_SEMANTIC_TRANSLATION_FAILED"
        and "XACT_STATE" in warning.get("reason", "")
        for warning in converted.metadata["warnings"]
    )
    with pytest.raises(PostgreSQLGenerationError, match="XACT_STATE"):
        PostgreSQLGenerator().generate(converted)


@pytest.mark.parametrize(
    "scenario_id",
    ["XACT-005", "XACT-006"],
)
def test_catch_xact_state_diagnostic_handled_explicitly_without_null_or_fake_value(scenario_id):
    converted = _convert(_XACT_SCENARIOS[scenario_id])

    assert any(
        warning.get("code") == "XACT_STATE_SEMANTIC_DIFFERENCE"
        for warning in converted.metadata["warnings"]
    )
    assert not any(
        warning.get("reason_code") == "XACT_STATE_UNSUPPORTED"
        for warning in converted.metadata["warnings"]
    )
    pg_sql = PostgreSQLGenerator().generate(converted)
    assert "NULL::INTEGER" not in pg_sql and "CAST(NULL AS INT)" not in pg_sql
    assert "UNSUPPORTED_IN_POSTGRESQL" in pg_sql
    assert "ROLLBACK;" not in pg_sql


def test_pure_catch_xact_state_rollback_guard_is_removed():
    converted = _convert(_XACT_SCENARIOS["XACT-007"])

    assert not any(
        warning.get("reason_code") == "XACT_STATE_UNSUPPORTED"
        for warning in converted.metadata["warnings"]
    )
    pg_sql = PostgreSQLGenerator().generate(converted)
    assert "XACT_STATE" not in pg_sql
    assert "ROLLBACK;" not in pg_sql


def test_xact_state_function_mapping_is_registered_without_a_fake_value():
    function_mapping = next(
        row
        for row in MAPPINGS
        if row[0] == "FUNCTION" and row[1] == "XACT_STATE()"
    )

    assert function_mapping[4] == "xact_state_handler"
    assert (
        "unsupported_outside_guard_reason"
        in function_mapping[6]["handler_options"]
    )
    assert "target_value" not in function_mapping[6]["handler_options"]
