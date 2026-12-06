# Data pipeline

Turns the organizers' raw CSVs (`../vendor/dataset-road2tech`, a git submodule) into the derived data the service reads.
Nothing here is versioned except code: `clean/` and `forecast/out/` are git-ignored and rebuilt by `make data`.

```
vendor/dataset-road2tech/*.csv --glazed_etl--> data/clean/*.parquet + glazed.duckdb (+ dq_log.csv, validation.json)
data/clean/*.parquet --forecast run--> data/forecast/out/forecast.parquet (+ metrics_*.csv, run_meta.json)
```

| Path | Content |
|---|---|
| `etl/glazed_etl/` | cleaning ETL (DuckDB). Builds the typed Parquet tables and `glazed.duckdb` (tables plus views `v_sales_enriched`, `v_demand_sales`, `v_store_day`, `v_inventory_waste`, `v_store_day_weather`). |
| `forecast/forecast/` | holdout forecast job. Trains on the first 80% of the span and scores the rest with three models (`glm_poisson`, `ma28_weekday`, `seasonal_naive`); the backend reads only `glm_poisson` (`GLAZED_FORECAST_MODEL`). |
| `docs/` | `data_quality.md` (what the ETL fixes or flags) and `analisis_estado.md` (baseline analysis seeded into the experience memory). |
| `build.sh` | runs both stages; used by the `data-build` container and by `make data-local`. |
| `build_fixture.sh` | same two stages on the `etl/tests/fixtures/raw_min` CSVs, no dataset needed (see *Fixture build*). |

## Build

```sh
make data          # from the repository root: one-shot python:3.12 container, outputs land in data/
make data-local    # same without Docker: pip install -r data/requirements.txt first
```

Expect a few minutes (ETL about 12 s, forecast about 3.5 min) and about 3 GB of RAM.
The ETL exits non-zero if a validation check fails; the forecast exits non-zero if its no-leakage check fails.

## Fixture build (no raw dataset needed)

The upstream dataset submodule is gone, so a fresh clone cannot run `make data`. To still get
working artifacts — the backend refuses to start without `clean/glazed.duckdb` — build from the
minimal fixtures the ETL tests use:

```sh
pip install -r data/requirements.txt          # or PY=/path/to/venv/bin/python
sh data/build_fixture.sh                      # from the repository root
```

`build_fixture.sh` is a thin wrapper over `build.sh`: raw CSVs default to `etl/tests/fixtures/raw_min`
(14 CSVs, one site, one store, two SKUs, January 2026) and the outputs default to `data/clean` and
`data/forecast/out`, where the backend and `infra/docker-compose.yml` already look for them.
Override with `RAW`, `CLEAN`, `FC_OUT` and `PY` environment variables.

The fixture's calendar spans 31 days, but its sales and inventory facts cover only a couple of them — far too
little for the holdout forecast. The script therefore attempts the forecast stage and, when it fails, says so and
exits 0 as long as this run produced `data/clean/glazed.duckdb`. The failure is reported, never swallowed: the
stage's own error is printed above the skip notice, and the no-leakage check is neither weakened nor faked. If that
stage fails for some other reason, read the error — the skip notice assumes the fixture is the cause. Without
`forecast.parquet` the backend falls back to its weekday baseline — supported and acceptable.

These are toy numbers: the fixture build exists to validate a deploy (DuckDB opens, the API starts,
the UI renders), never for the real demo. Once a raw dataset is available, `make data` is the real
path and produces the real artifacts.

## Tests

```sh
pip install -r data/requirements-dev.txt
cd data/etl      && python -m pytest -q
cd data/forecast && python -m pytest -q
```

The ETL tests use small CSV fixtures (`etl/tests/fixtures/raw_min`, `etl/tests/helpers.py`); they do not need the dataset.
