# Data pipeline

Turns raw CSVs (the organizers' `../vendor/dataset-road2tech` submodule, or the synthetic `demo_data/` generator used
for the demo) into the derived data the service reads. Nothing here is versioned except code: `clean/` and
`forecast/out/` are git-ignored and rebuilt by `make data`.

```
demo_data (synthetic)   --glazed_etl-->    data/clean/*.parquet + glazed.duckdb (+ dq_log.csv, validation.json)
   or vendor/dataset-road2tech/*.csv
data/clean/*.parquet --forecast run--> data/forecast/out/forecast.parquet (+ metrics_*.csv, run_meta.json)
```

| Path | Content |
|---|---|
| `etl/glazed_etl/` | cleaning ETL (DuckDB). Builds the typed Parquet tables and `glazed.duckdb` (tables plus views `v_sales_enriched`, `v_demand_sales`, `v_store_day`, `v_inventory_waste`, `v_store_day_weather`). |
| `forecast/forecast/` | holdout forecast job. Trains on the first 80% of the span and scores the rest with three models (`glm_poisson`, `ma28_weekday`, `seasonal_naive`); the backend reads only `glm_poisson` (`GLAZED_FORECAST_MODEL`). |
| `docs/` | `data_quality.md` (what the ETL fixes or flags) and `analisis_estado.md` (baseline analysis seeded into the experience memory). |
| `build.sh` | runs both stages; used by the `data-build` container and by `make data-local`. |
| `build_fixture.sh` | same two stages on the `etl/tests/fixtures/raw_min` CSVs, no dataset needed (see *Fixture build*). |
| `demo_data/` | deterministic synthetic dataset generator (standard library only) that writes the 14 raw CSVs for the demo (see *Demo dataset*). |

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
the UI renders), never for the real demo. For the demo, generate the 12-month synthetic dataset with
`demo_data` (see *Demo dataset*) and build that; `make data` on the organizers' submodule is the path
for the real artifacts.

## Demo dataset (synthetic)

`demo_data/` generates the raw CSVs of a plausible 12-month history for the school demo, so the data is
always current and the person presenting can open any store and any day. It is standard-library only
(no numpy/pandas/duckdb), so it runs anywhere the data image runs.

```sh
cd data
python -m demo_data --out /tmp/raw                       # defaults: today (Mexico City) - 1 day, 365 days, 12 stores
python -m demo_data --out /tmp/raw --end 2026-12-05      # pin the last day of the history
python -m demo_data --out /tmp/raw --seed 7 --days 90    # another deterministic variant / a shorter history
```

| Option | Default | Meaning |
|---|---|---|
| `--out DIR` | (required) | directory that receives the 14 raw CSVs |
| `--end YYYY-MM-DD` | today in Mexico City minus 1 day | last closed day of the history (`DEMO_END_DATE`) |
| `--seed N` | `2026` | deterministic seed: same arguments, byte-identical CSVs (`DEMO_SEED`) |
| `--days N` | `365` | length of the history, i.e. 12 months |
| `--stores N` | `12` | number of stores, 1-12; tests use fewer to stay fast |

The same end date and seed always produce the same bytes. The window ends on the last closed day, so
**every deploy refreshes the data**: the Coolify `data-build` step runs the generator before `build.sh` and
the demo always ends on the day before it was deployed (the deploy wiring itself is `infra/`, not this
directory).

What it produces:

- **12 stores** (`S001`..`S012`) on 10 Mexican sites (airport, malls, a university, a hospital, a metro
  station, an office tower; CDMX, Guadalajara, Monterrey, Puebla, Mérida), with their own traffic level,
  weekday profile and opening hours. One store opened recently inside the window, one has a short temporary
  closure (`store_closures`).
- **30 SKUs** in Spanish (`Dona glaseada`, `Concha de vainilla`, `Café americano`, `Sándwich de pavo y
  queso`, `Tamal verde`, ...), 5 suppliers, prices in **USD** (`dona glaseada 1.80`, `café 2.50`).
- **Mexican calendar**: holidays (Año Nuevo, Día de Reyes, Semana Santa, 16 de septiembre, Día de Muertos,
  Buen Fin, 12 de diciembre, Navidad) and school breaks, with the derived columns the ETL validates.
- **Weather** per site and day, **18 promotions** (at least three per department, plus one running at the
  end of the window), **purchase orders** with lead times, and **inventory** with lot carry-over, so
  `closing = opening + received - sold - expired - damaged` holds on every row.
- **Planted demo stories** in the last 14-56 days: stockout-prone SKUs, overstock with real waste,
  an unreceived purchase order past its expected date, a surplus store next to one in deficit (transfer),
  and the alert-9 integrity pair (one SKU written as `SKU100007` with more than $10,000 of sales next to
  unknown `SKU-7xxxxx` codes in the raw layer). Under-ordering stories stay active through the last day so their
  stockout risk shows "today"; the transfer pair is orange juice (Tue/Fri supplier) between the two Plaza Satélite
  stores.
- **Open orders at the end.** The order placed on the last day for the next delivery is written as an open
  `In transit` line, as in a real export taken that evening. Without it the backend would see only the closing
  stock and flag a next-day stockout on about half of every store's products. Measured on a local stack: 10-20
  issues per store (about 4 stockout risks, plus waste, expiring stock, a misleading promotion and the integrity
  pair; one transfer and one late delivery).

The generator is written so the cleaning ETL finds nothing to repair: it passes `validation.json` with
every check green (sales reconcile with the store KPIs on 100% of store-days) and leaves enough non-censored
training days for the forecast stage. `python -m pytest -q demo_data/tests` (needs `requirements-dev.txt`)
checks the headers, determinism, the reconciliation and the planted stories.

## Tests

```sh
pip install -r data/requirements-dev.txt
cd data/etl      && python -m pytest -q
cd data/forecast && python -m pytest -q
cd data          && python -m pytest -q demo_data/tests
```

The ETL tests use small CSV fixtures (`etl/tests/fixtures/raw_min`, `etl/tests/helpers.py`); they do not need the dataset.
