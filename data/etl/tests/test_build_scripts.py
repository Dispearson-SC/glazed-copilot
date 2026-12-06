"""S5: the fixture build, and the inertness of the shared `data/build.sh`.

`data/build.sh` is not ours alone: `make data`, `make data-local` and the `data-build` container command all run it.
These tests drive it with a stub interpreter, so they assert its argv, exit codes and messages without needing
duckdb, pandas or the 14 real CSVs — and they fail if the new CLEAN/FC_OUT/STAGE overrides ever change a default.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
BUILD, FIXTURE = ROOT / "data" / "build.sh", ROOT / "data" / "build_fixture.sh"
RAW_MIN = ROOT / "data" / "etl" / "tests" / "fixtures" / "raw_min"
pytestmark = [
    pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh"),
    # The stub interpreter is a shebang script handed to build.sh as `"$PY"`. Windows cannot exec that as a
    # program, so the stub never runs and every assertion here would be measuring the harness, not the script.
    pytest.mark.skipif(os.name == "nt", reason="the stub interpreter needs a POSIX exec; run this on Linux/macOS"),
]
STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
case " $* " in *" -m glazed_etl "*) s=etl ;; *" -m forecast "*) s=fc ;; *) exit 9 ;; esac
out=""; prev=""
for a in "$@"; do [ "$prev" = "--out" ] && out="$a"; prev="$a"; done
[ "${STUB_ETL_EXIT:-0}" = 0 ] || exit "$STUB_ETL_EXIT"
case "$s" in
  etl) [ "${STUB_ETL_WRITE:-1}" = 1 ] && { mkdir -p "$out"; : > "$out/glazed.duckdb"; } ;;
  fc)  [ "${STUB_ETL_EXIT:-0}" = 1 ] && exit 1
       [ "${STUB_FC_EXIT:-0}" = 0 ] || exit "$STUB_FC_EXIT"
       [ "${STUB_FC_WRITE:-1}" = 1 ] && { mkdir -p "$out"; : > "$out/forecast_holdout.parquet"; } ;;
esac
"""


def run(script, tmp_path, **extra):
    stub = tmp_path / "stub-python"
    stub.write_text(STUB)
    stub.chmod(0o755)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path),
           "TMPDIR": str(tmp_path), "PY": str(stub), "STUB_LOG": str(tmp_path / "calls.log")}
    env.update(extra)
    p = subprocess.run(["sh", str(script)], env=env, cwd=str(ROOT), capture_output=True, text=True)
    log = tmp_path / "calls.log"
    return p, (log.read_text() if log.exists() else "")


def test_build_sh_defaults_unchanged(tmp_path):
    """S5: with none of the new variables set, the ETL stage lands exactly where it always did."""
    p, calls = run(BUILD, tmp_path, RAW=str(RAW_MIN), STUB_ETL_EXIT="1")
    assert p.returncode == 1
    assert f"== 1/2 ETL: {RAW_MIN} -> {ROOT / 'data' / 'clean'}" in p.stdout
    assert calls.splitlines() == [f"-m glazed_etl --raw {RAW_MIN} --out {ROOT / 'data' / 'clean'}"]


def test_build_sh_default_forecast_paths(tmp_path):
    """S5: the forecast stage keeps its default output directory too."""
    p, calls = run(BUILD, tmp_path, RAW=str(RAW_MIN), STUB_ETL_WRITE="0", STUB_FC_WRITE="0")
    assert p.returncode == 1  # renaming a parquet that was never written must fail
    assert f"== 2/2 forecast: {ROOT / 'data' / 'clean'} -> {ROOT / 'data' / 'forecast' / 'out'}" in p.stdout
    assert calls.splitlines()[1] == (f"-m forecast run --clean {ROOT / 'data' / 'clean'}"
                                     f" --out {ROOT / 'data' / 'forecast' / 'out'}")


def test_build_sh_rejects_unknown_stage(tmp_path):
    p, _ = run(BUILD, tmp_path, RAW=str(RAW_MIN), STAGE="bogus")
    assert p.returncode == 2 and "STAGE must be 'all', 'etl' or 'forecast'" in p.stderr


def test_fixture_rejects_missing_raw(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    p, calls = run(FIXTURE, tmp_path, RAW=str(empty))
    assert p.returncode == 2 and "expected the 14 fixture CSVs" in p.stderr and calls == ""


def test_fixture_fails_when_etl_fails(tmp_path):
    p, _ = run(FIXTURE, tmp_path, CLEAN=str(tmp_path / "clean"), FC_OUT=str(tmp_path / "fc"),
               STUB_ETL_EXIT="1")
    assert p.returncode == 1 and "the ETL stage did not complete" in p.stderr


def test_fixture_rejects_stale_duckdb(tmp_path):
    """S5: a leftover artifact must not mask an ETL that wrote nothing this run."""
    clean = tmp_path / "clean"
    clean.mkdir()
    stale = clean / "glazed.duckdb"
    stale.write_text("stale")
    os.utime(stale, (1, 1))
    p, _ = run(FIXTURE, tmp_path, CLEAN=str(clean), FC_OUT=str(tmp_path / "fc"), STUB_ETL_WRITE="0")
    assert p.returncode == 1 and "did not produce" in p.stderr


def test_fixture_exits_zero_when_only_forecast_fails(tmp_path):
    """S5: the forecast is skipped on this fixture, not weakened and not faked."""
    clean, fc = tmp_path / "clean", tmp_path / "fc"
    p, _ = run(FIXTURE, tmp_path, CLEAN=str(clean), FC_OUT=str(fc), STUB_FC_EXIT="1")
    assert p.returncode == 0
    assert "forecast stage SKIPPED" in p.stderr and (clean / "glazed.duckdb").exists()
    assert not (fc / "forecast.parquet").exists()
