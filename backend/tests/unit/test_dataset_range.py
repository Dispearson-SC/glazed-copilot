"""DuckDBMetrics.dataset_range: the min/max trading day of whatever dataset is loaded, or a clear error."""
from datetime import date

import duckdb
import pytest

from glazed_backend.adapters.driven.duckdb_metrics import DuckDBMetrics
from glazed_backend.domain import DatasetUnavailable


def _db(tmp_path, rows: list[tuple[str, str]]) -> str:
    """A minimal DuckDB holding just the trading fact table the range is read from."""
    path = str(tmp_path / "d.duckdb")
    con = duckdb.connect(path)
    con.execute("CREATE TABLE sales_daily (store_id VARCHAR, date DATE)")
    for store, day in rows:
        con.execute("INSERT INTO sales_daily VALUES (?, ?)", [store, day])
    con.close()
    return path


def test_dataset_range_is_the_min_and_max_trading_day(tmp_path):
    path = _db(tmp_path, [("S001", "2026-07-02"), ("S002", "2026-06-30"), ("S001", "2026-07-18")])
    assert DuckDBMetrics(path).dataset_range() == {"first_day": "2026-06-30", "last_day": "2026-07-18"}


def test_dataset_range_ignores_the_calendar_and_the_case_dates(tmp_path):
    """The range follows realised sales: a calendar day without trading never stretches the span."""
    path = _db(tmp_path, [("S001", "2026-01-05"), ("S001", "2026-01-06")])
    con = duckdb.connect(path)
    con.execute("CREATE TABLE calendar (date DATE)")
    con.execute("INSERT INTO calendar VALUES ('2025-12-01'), ('2026-12-31')")
    con.close()
    assert DuckDBMetrics(path).dataset_range()["first_day"] == "2026-01-05"
    assert DuckDBMetrics(path).dataset_range()["last_day"] == "2026-01-06"


def test_an_empty_dataset_raises_a_domain_error(tmp_path):
    with pytest.raises(DatasetUnavailable):
        DuckDBMetrics(_db(tmp_path, [])).dataset_range()


def test_a_database_without_the_fact_table_raises_a_domain_error(tmp_path):
    path = str(tmp_path / "empty.duckdb")
    duckdb.connect(path).close()
    with pytest.raises(DatasetUnavailable):
        DuckDBMetrics(path).dataset_range()


def test_the_default_demo_day_is_the_day_after_the_last_one(tmp_path):
    from glazed_backend.application import GetDataset
    path = _db(tmp_path, [("S001", "2026-07-17"), ("S001", "2026-07-18")])
    assert GetDataset(DuckDBMetrics(path)).execute() == {
        "first_day": "2026-07-17", "last_day": "2026-07-18", "default_sim_today": "2026-07-19"}


def test_the_default_demo_day_crosses_a_month_end():
    from glazed_backend.application import GetDataset

    class _M:
        def dataset_range(self):
            return {"first_day": "2025-10-01", "last_day": "2026-09-30"}

    assert GetDataset(_M()).execute()["default_sim_today"] == "2026-10-01"
    assert date.fromisoformat(GetDataset(_M()).execute()["last_day"]) == date(2026, 9, 30)
