#!/bin/sh
# Raw CSVs -> clean Parquet + glazed.duckdb -> holdout forecast.
#   RAW    directory with the 13 raw CSVs (default: the vendor/dataset-road2tech submodule)
#   CLEAN  output directory of the ETL stage (default: data/clean)
#   FC_OUT output directory of the forecast stage (default: data/forecast/out)
#   STAGE  all (default) | etl | forecast -- run only one stage (build_fixture.sh uses this)
# Outputs (git-ignored): data/clean/ and data/forecast/out/forecast.parquet
# Needs the packages in data/requirements.txt (the `data-build` docker service has them).
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
RAW=${RAW:-$HERE/../vendor/dataset-road2tech}
CLEAN=${CLEAN:-$HERE/clean}
FC_OUT=${FC_OUT:-$HERE/forecast/out}
STAGE=${STAGE:-all}
PY=${PY:-python3}

case "$STAGE" in
  all | etl | forecast) ;;
  *) echo "STAGE must be 'all', 'etl' or 'forecast' (got '$STAGE')" >&2; exit 2 ;;
esac

if [ "$STAGE" != forecast ] && [ ! -f "$RAW/sales_daily.csv" ]; then
  echo "raw CSVs not found in $RAW (run: git submodule update --init --recursive)" >&2
  exit 2
fi

if [ "$STAGE" != forecast ]; then
  echo "== 1/2 ETL: $RAW -> $CLEAN"
  (cd "$HERE/etl" && PYTHONPATH=. "$PY" -m glazed_etl --raw "$RAW" --out "$CLEAN")
fi

if [ "$STAGE" != etl ]; then
  echo "== 2/2 forecast: $CLEAN -> $FC_OUT"
  (cd "$HERE/forecast" && PYTHONPATH=. "$PY" -m forecast run --clean "$CLEAN" --out "$FC_OUT")
  # The backend reads forecast.parquet (GLAZED_FORECAST_PATH); the job writes forecast_holdout.parquet.
  mv "$FC_OUT/forecast_holdout.parquet" "$FC_OUT/forecast.parquet"
  echo "done: $CLEAN/glazed.duckdb and $FC_OUT/forecast.parquet"
fi
