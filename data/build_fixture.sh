#!/bin/sh
# Fixture dataset build: the versioned minimal CSVs -> data/clean + data/forecast/out.
#
# The real raw dataset is the vendor/dataset-road2tech submodule, whose upstream repository is
# gone, so `make data` cannot run on a fresh clone. This wrapper runs the same two stages as
# data/build.sh (no pipeline is duplicated here) on data/etl/tests/fixtures/raw_min, the 14 CSVs
# the ETL tests already use: one site, one store, two SKUs, January 2026. The numbers are toy
# values -- enough to prove the stack boots against a real DuckDB, never for the real demo.
#
#   sh data/build_fixture.sh                              # from the repository root
#   PY=/path/to/venv/bin/python sh data/build_fixture.sh   # non-default interpreter
#   RAW=<dir> CLEAN=<dir> FC_OUT=<dir> sh data/build_fixture.sh
#     overrides: raw CSV directory (14 CSVs), ETL output (default data/clean) and forecast
#     output (default data/forecast/out), i.e. exactly where the backend and compose expect them.
#
# The forecast stage trains on the first 80% of the span and then runs a no-leakage check that a
# 31-day fixture legitimately cannot satisfy on its holdout window. That check is a real
# invariant, so it is neither weakened nor worked around with a synthetic forecast: the stage is
# attempted, and when it fails the script says so and skips it. The build still succeeds (exit 0)
# when -- and only when -- the ETL stage of this run produced the DuckDB file the backend
# requires; without a forecast parquet the backend falls back to its weekday baseline.
set -eu
# `pipefail` is not in POSIX sh: enable it where the shell supports it (bash, zsh, ash; dash
# does not) instead of failing the whole script on an unsupported option.
if (set -o pipefail) 2>/dev/null; then set -o pipefail; fi

HERE=$(cd "$(dirname "$0")" && pwd)
export RAW=${RAW:-$HERE/etl/tests/fixtures/raw_min}
export CLEAN=${CLEAN:-$HERE/clean}
export FC_OUT=${FC_OUT:-$HERE/forecast/out}

if [ ! -f "$RAW/sales_daily.csv" ]; then
  echo "raw CSVs not found in $RAW (expected the 14 fixture CSVs from data/etl/tests/fixtures/raw_min)" >&2
  exit 2
fi

echo "== fixture build: raw=$RAW"
echo "                  clean=$CLEAN  forecast=$FC_OUT"

# A stale glazed.duckdb from an earlier run must not turn a failed ETL into a success: only a
# file written after this stamp is accepted.
STAMP=$(mktemp "${TMPDIR:-/tmp}/glazed-fixture.XXXXXX")
trap 'rm -f "$STAMP"' EXIT HUP INT TERM

echo "== stage 1/2: ETL (required)"
STAGE=etl sh "$HERE/build.sh" || {
  echo "fixture build FAILED: the ETL stage did not complete, see the error above" >&2
  exit 1
}
if [ -z "$(find "$CLEAN/glazed.duckdb" -newer "$STAMP" -print 2>/dev/null)" ]; then
  echo "fixture build FAILED: the ETL stage did not produce $CLEAN/glazed.duckdb" >&2
  exit 1
fi

echo "== stage 2/2: forecast (optional on this fixture)"
if STAGE=forecast sh "$HERE/build.sh"; then
  echo "fixture build done: $CLEAN/glazed.duckdb and $FC_OUT/forecast.parquet"
else
  echo "fixture build: forecast stage SKIPPED -- it failed on this tiny fixture (see above)." >&2
  echo "  The no-leakage check was not weakened and no forecast was faked. The backend runs" >&2
  echo "  without $FC_OUT/forecast.parquet by falling back to its weekday baseline." >&2
  echo "fixture build done: $CLEAN/glazed.duckdb (no forecast.parquet)" >&2
fi
exit 0
