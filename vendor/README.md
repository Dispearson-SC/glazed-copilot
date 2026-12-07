# Vendored data

## dataset-road2tech (local drop-in, not versioned)

The raw challenge dataset (SOFTEK Road To Tech 2026, "Tienda Inteligente para Retail") was pinned here as a git
submodule pointing at the organizers' repository, https://github.com/ams-innovation/dataset-hacktahton-road2tech.
That repository no longer exists (HTTP 404), and a dead submodule breaks every `git clone --recursive` (Coolify
included), so the submodule was removed.

`vendor/dataset-road2tech/` is still the default raw directory of `data/build.sh` and of the `data-build` service in
`infra/docker-compose.yml`. If you have the 14 raw CSVs, copy them there by hand (the directory is git-ignored: the
dataset belongs to its organizers) and run `make data`.

Without them, `make data-fixture` (or `sh data/build_fixture.sh`) builds the derived data from the versioned test
fixtures in `data/etl/tests/fixtures/raw_min`: enough to boot the stack and validate a deployment, with toy numbers.
The Coolify profile (`infra/docker-compose.coolify.yml`) always uses those fixtures.

The cleaned tables, the DuckDB file and the forecast parquet are derived artifacts; they are not versioned. Point the
backend at the raw layer with `GLAZED_RAW_PATH` when running the integrity detectors.
