"""Pytest configuration for registering dynamic BDD feature markers."""

import itertools
import pytest

_TEST_MIGRATION_IDS = itertools.count(1)


def _noop_create_migration_history(source: str, target: str, source_code: str) -> int:
    return next(_TEST_MIGRATION_IDS)


def _noop_finish_migration_history(*args, **kwargs) -> None:
    return None


def disable_migration_history_audit():
    """Disable DB writes to `sp_migration_history` during test runs and return restore callback."""
    import src.core.pipeline as pipeline_mod
    import src.database.migration_history as history_mod

    orig_pipeline_create = pipeline_mod.create_migration_history
    orig_pipeline_finish = pipeline_mod.finish_migration_history
    orig_hist_create = history_mod.create_migration_history
    orig_hist_finish = history_mod.finish_migration_history

    if orig_pipeline_create is not _noop_create_migration_history:
        pipeline_mod.create_migration_history = _noop_create_migration_history
    if orig_pipeline_finish is not _noop_finish_migration_history:
        pipeline_mod.finish_migration_history = _noop_finish_migration_history
    if orig_hist_create is not _noop_create_migration_history:
        history_mod.create_migration_history = _noop_create_migration_history
    if orig_hist_finish is not _noop_finish_migration_history:
        history_mod.finish_migration_history = _noop_finish_migration_history

    def _restore() -> None:
        if orig_pipeline_create is not _noop_create_migration_history:
            pipeline_mod.create_migration_history = orig_pipeline_create
        if orig_pipeline_finish is not _noop_finish_migration_history:
            pipeline_mod.finish_migration_history = orig_pipeline_finish
        if orig_hist_create is not _noop_create_migration_history:
            history_mod.create_migration_history = orig_hist_create
        if orig_hist_finish is not _noop_finish_migration_history:
            history_mod.finish_migration_history = orig_hist_finish

    return _restore


@pytest.fixture(autouse=True, scope="session")
def _disable_audit_history_writes():
    """Prevent pytest runs from inserting audit rows into `sp_migration_history`."""
    restore = disable_migration_history_audit()
    try:
        yield
    finally:
        restore()


def pytest_configure(config):
    """Register `@tag` markers parsed from `tests/features/*.feature` files."""
    bdd_markers = [
        "basic: Basic SELECT scenarios",
        "literal: Literal projection scenarios",
        "parameterized: Parameterized procedure scenarios",
        "projection: Multi-column projection scenarios",
        "filtering: WHERE / LIKE / BETWEEN / IN filtering scenarios",
        "ordering: ORDER BY scenarios",
        "distinct: SELECT DISTINCT scenarios",
        "null_handling: NULL handling scenarios",
        "string_fn: String function scenarios",
        "math_fn: Math function scenarios",
        "datetime_fn: Date/time function scenarios",
        "pagination: TOP / LIMIT / OFFSET-FETCH pagination scenarios",
        "joins: JOIN scenarios",
        "subqueries: IN / EXISTS / scalar subquery scenarios",
        "set_ops: UNION / INTERSECT / EXCEPT scenarios",
        "aggregation: GROUP BY / HAVING / aggregate scenarios",
        "conditional: CASE WHEN / IIF scenarios",
        "window: Window function scenarios",
        "cte: Common Table Expression scenarios",
        "select_into: SELECT INTO table creation scenarios",
        "type_conversion: CAST / CONVERT scenarios",
        "tsql_specific: SQL Server specific SELECT features",
        "dml_select: INSERT / UPDATE / DELETE combined with SELECT scenarios",
        "insert_basic: Basic and single-row INSERT scenarios",
        "insert_multi: Multi-row and multi-statement INSERT scenarios",
        "insert_select: INSERT ... SELECT scenarios",
        "identity: Identity and sequence INSERT scenarios",
        "output_clause: INSERT OUTPUT clause scenarios",
        "constraints: Constraint and conflict-handling INSERT scenarios",
        "temp_objects: Temporary table and table-variable INSERT scenarios",
        "transactions: Transaction and error-handling INSERT scenarios",
        "datatypes: Data-type specific INSERT scenarios",
        "combined: Combined multi-feature business scenarios",
        "edge: Edge-case and boundary scenarios",
        "level1: Level 1 - Basic",
        "level2: Level 2 - Intermediate",
        "level3: Level 3 - Advanced",
        "level4: Level 4 - Expert",
    ]
    for marker in bdd_markers:
        config.addinivalue_line("markers", marker)
