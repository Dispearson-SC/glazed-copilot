"""The forecast origin follows the forecast file when GLAZED_FORECAST_ORIGIN does not pin it.

The demo dataset is regenerated on every deploy and ends yesterday, so the holdout's training cutoff moves with it: a
literal 2026-07-19 would reject the file forecast (its origin is in the future of an older case) and accept it for a
case after the real cutoff, which silently shows scores the model never produced.
"""
from datetime import date, timedelta

import duckdb
from glazed_backend.adapters.driven.forecast import HOLDOUT_ORIGIN, FileForecast, derive_origin
from glazed_backend.adapters.driving.app import build_forecasters

COLS = ["store_id VARCHAR", "sku VARCHAR", "date DATE", "forecast DOUBLE", "p10 DOUBLE", "p90 DOUBLE",
        "actual DOUBLE", "censored BOOLEAN", "model VARCHAR"]


def write_parquet(path, rows):
    con = duckdb.connect()
    values = ", ".join("(" + ", ".join(repr(v) if isinstance(v, str) else str(v) for v in r) + ")" for r in rows)
    con.execute(f"CREATE TABLE t ({', '.join(COLS)})")
    con.execute(f"INSERT INTO t VALUES {values}")
    con.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    con.close()


def forecast_file(tmp_path, first_holdout: str = "2026-07-20"):
    """The job's holdout block: rows start the day after the training cutoff."""
    f = tmp_path / "forecast.parquet"
    second = (date.fromisoformat(first_holdout) + timedelta(days=1)).isoformat()
    write_parquet(f, [("S030", "A", first_holdout, 5.0, 3.0, 8.0, 4.0, False, "glm_poisson"),
                      ("S030", "A", second, 6.0, 3.0, 9.0, 5.0, False, "glm_poisson")])
    return f


def test_the_origin_is_the_day_before_the_holdout_starts(tmp_path):
    f = forecast_file(tmp_path)
    assert derive_origin(str(f)) == date(2026, 7, 19)
    assert derive_origin(str(forecast_file(tmp_path, "2026-11-25"))) == date(2026, 11, 24)


def test_a_missing_or_unreadable_file_falls_back_to_the_literal_origin(tmp_path):
    assert derive_origin(str(tmp_path / "nope.parquet")) == HOLDOUT_ORIGIN
    broken = tmp_path / "broken.parquet"
    broken.write_bytes(b"not parquet")
    assert derive_origin(str(broken)) == HOLDOUT_ORIGIN


def test_the_origin_is_read_once_at_construction(tmp_path):
    """One read at startup, not one per request: the file of a deploy never changes under a running backend."""
    f = forecast_file(tmp_path)
    ff = FileForecast(str(f))
    assert ff.origin == date(2026, 7, 19)
    forecast_file(tmp_path, "2026-12-02")  # the same path, a later cutoff
    res = ff.forecast("S030", date(2026, 8, 1), None, date(2026, 7, 20), date(2026, 7, 21), [])
    assert res.origin == date(2026, 7, 19)  # the in-memory value, not a re-read


def test_the_composition_root_derives_the_origin_from_the_file(tmp_path):
    chain = build_forecasters({"GLAZED_FORECAST_PATH": str(forecast_file(tmp_path, "2026-11-25"))})
    assert chain[0].origin == date(2026, 11, 24)


def test_the_env_override_still_wins(tmp_path):
    env = {"GLAZED_FORECAST_PATH": str(forecast_file(tmp_path)), "GLAZED_FORECAST_ORIGIN": "2026-01-05"}
    assert build_forecasters(env)[0].origin == date(2026, 1, 5)


def test_the_explicit_constructor_argument_still_wins(tmp_path):
    """PRESERVE: FileForecast(path, origin=...) keeps meaning what it meant before this change."""
    f = forecast_file(tmp_path)
    res = FileForecast(str(f), origin=date(2026, 1, 5)).forecast(
        "S030", date(2026, 7, 25), None, date(2026, 7, 20), date(2026, 7, 20), [])
    assert res.origin == date(2026, 1, 5)


def test_the_fallback_chain_is_unchanged(tmp_path):
    """PRESERVE: the baseline still follows the file model, and a missing file leaves only the baseline."""
    from glazed_backend.adapters.driven.forecast import BaselineForecast
    chain = build_forecasters({"GLAZED_FORECAST_PATH": str(forecast_file(tmp_path))})
    assert [type(x) for x in chain] == [FileForecast, BaselineForecast]
    assert [type(x) for x in build_forecasters({"GLAZED_FORECAST_PATH": str(tmp_path / "gone.parquet")})] == [BaselineForecast]
