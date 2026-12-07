# Deploying on Coolify

`infra/docker-compose.coolify.yml` is the Coolify deployment profile for this repository: a Docker Compose
resource that brings the whole stack up on a fresh server, where Coolify's own proxy terminates TLS and injects
the domain.

It is not a variant of `infra/docker-compose.yml` by accident. That file assumes a Traefik this repository does
not own (external `traefik` network, router and middleware labels, host ports bound to `127.0.0.1`) and it
bind-mounts `data/clean` and `vendor/dataset-road2tech`, neither of which exists after a fresh clone — the
dataset submodule's upstream repository is gone. The Coolify profile instead:

- joins no external network and publishes no host port; the `web` service only `expose`s port 80 for Coolify's proxy;
- carries no proxy labels and no `container_name`;
- keeps the derived data in the named volume `glazed_data`, filled on every deploy by the one-shot `data-build`
  service from the versioned `data/etl/tests/fixtures/raw_min` CSVs;
- gives every long-running service a healthcheck;
- reads every credential from the environment (Coolify secrets); no secret is written in the file.

## 1. Prerequisites

- A Coolify instance with at least one reachable Docker host, and a domain whose DNS you control.
- A server with roughly 4 vCPU / 8 GB RAM: the `data-build` step is capped by `DATA_BUILD_MEM` (default `6g`) and
  the Agent-Core build pulls a few hundred MB of Python wheels.
- The `agent-core` git submodule cloned. `core` and `core-peer-worker` are built from `../agent-core/Core`; if the
  submodule is empty, the build fails with a missing-context error such as
  `failed to compute cache key: "/src" not found` or `COPY pyproject.toml: not found`.
  Check before deploying:

  ```sh
  git submodule status                       # the agent-core line must NOT start with '-'
  ls agent-core/Core/pyproject.toml          # must exist
  ```

  If it starts with `-`, run `git submodule update --init agent-core` in the clone Coolify uses and redeploy, or
  make sure your Coolify source configuration clones with submodules enabled.
- The `vendor/dataset-road2tech` submodule is **dead** (its upstream returns 404) and is no longer needed. Do not
  source from it in this task's profile and do not worry that it is uninitialized; nothing in this compose file
  mounts it.

## 2. Create the resource

1. **New resource → Docker Compose** (empty, not a template), pointing at this repository and the branch you deploy.
2. **Base directory:** `/infra`.
3. **Docker Compose location:** `/docker-compose.coolify.yml` (relative to the base directory).

   Coolify runs Docker Compose in the *base directory*, not in the directory of the compose file, and resolves
   every relative path from there. The paths inside this file are relative to `infra/` (`../backend`,
   `../agent-core/Core`, `../data`, `./postgres-init.sql`, and `context: ..` for the web image), so the base
   directory must be `/infra`. With base directory `/` the first deploy fails with *"The build context "../data"
   of service "data-build" is outside the repository"*. Keep **Git submodules** enabled: the `core` image builds
   from the `agent-core` submodule.
4. Do not add proxy labels or an external network in the Coolify UI: this file relies on Coolify's generated proxy
   configuration.

## 3. Environment variables (Coolify secrets)

Create these under the resource's **Environment Variables**. Mark the credentials as secrets; do not put them in the
compose file.

| Variable | Required | Meaning |
|---|---|---|
| `POSTGRES_PASSWORD` | yes | Superuser password of the `db` service. Set it **before the first deploy** — it is baked into the `glazed_pgdata` volume on first start and changing it later does not change the existing cluster. |
| `COMMAND_CODE_API_KEY` | yes | Command Code Provider key: Agent-Core's reasoning and the backend intent classifier. Without it `core` refuses to start. |
| `GLAZED_VOICE_API_KEY` | yes for voice | OpenAI key for push-to-talk voice (`gpt-transcribe` + `gpt-realtime-2.1-mini`). Never name it `OPENAI_API_KEY` — see below. |
| `GLAZED_SESSION_SECRET` | yes when auth is on | Session signing secret, e.g. `openssl rand -hex 32`. Without it the backend generates a random one and every restart logs users out. |
| `BACKBOARD_API_KEY` | optional | Per-store experience memory. Without it recall is simply empty; nothing fails. |
| `GLAZED_ADMIN_EMAIL` / `GLAZED_ADMIN_PASSWORD` | optional | Bootstrap admin created or updated on every backend start. Simpler than the CLI path in step 6. |

Then, for a public install, set these too (defaults shown):

| Variable | Default here | Why |
|---|---|---|
| `GLAZED_AUTH_REQUIRED` | `false` | **This profile carries the repository default, it is not flipped for you.** With `false`, `/api/v1/*` is open to anyone who finds the domain. Set it to `true` and create a user (step 6) or set the admin bootstrap variables. |
| `GLAZED_COOKIE_SECURE` | `true` | Coolify terminates HTTPS, so the session cookie must be `Secure`. Set `false` only if you serve the app over plain HTTP. |
| `GLAZED_DEMO_LOGIN` | `false` | Passwordless user picker. Never enable it on a real deployment. |
| `GLAZED_CORS_ORIGINS` | empty | The app is same-origin through nginx, so no CORS entry is needed. |

### One key, two names

The Command Code provider is OpenAI-compatible, so the same credential travels under two names:

- `COMMAND_CODE_API_KEY` — read by the **backend** (intent classifier), which calls the provider directly.
- `OPENAI_API_KEY` — the name **Agent-Core** resolves through litellm (`OPENAI_API_BASE` +
  `OPENAI_API_KEY`), so the compose file wires `OPENAI_API_KEY: ${COMMAND_CODE_API_KEY:-}` there.

In practice: set `COMMAND_CODE_API_KEY` once and Agent-Core picks it up automatically. You do **not** create a
second copy of the Command Code key.

Voice uses its **own** key and its own namespace: `GLAZED_VOICE_API_KEY` (with `GLAZED_VOICE_API_BASE`, default
`https://api.openai.com`) is the OpenAI credential for push-to-talk: `gpt-transcribe` turns the recording into text
and `gpt-realtime-2.1-mini` reads the reply aloud. It is deliberately not called `OPENAI_API_KEY`: that name
already means *the Command Code key* on the `core` service, and a variable carrying two different credentials on
two services of one deployment is the kind of trap that costs an afternoon. If you skip it, the app still boots,
`GET /api/v1/voice/config` reports voice disabled and only voice is unavailable.

### The litellm base seam (read this before changing endpoints)

Agent-Core never hard-codes a base URL: it asks litellm, and `OpenAIGPTConfig.get_api_base()` resolves, in this
order, `OPENAI_BASE_URL` -> `OPENAI_API_BASE` -> `https://api.openai.com/v1`. This profile always sets
`OPENAI_API_BASE` (with the Command Code URL as its default), so the third step can never fire.

Two ways to break that, both silent:

- **Never set `OPENAI_BASE_URL`** on this stack. It is read *before* `OPENAI_API_BASE`, so one stale value in the
  host or Coolify environment redirects every model call - and it carries the Command Code key with it.
- **Never run the `core` image without `OPENAI_API_BASE`.** litellm would then fall back to `api.openai.com`,
  take the Command Code credential with it, and the only symptom is a 401 that reads like a bad key.

To prove the resolution on the built image, before trusting a deployment:

```sh
docker run --rm --network none -e OPENAI_API_BASE=https://api.commandcode.ai/provider/v1 \
  -e OPENAI_API_KEY=sk-fake <core-image> \
  python -c "from agent_core.adapters.driven.llm_litellm.models import model_for; \
              m=model_for('openai/deepseek/deepseek-v4.1-flash', None); \
              print(m.client.base_url, m.model_name)"
```

It must print the `commandcode.ai` base and `deepseek/deepseek-v4.1-flash`. If it prints an `openai.com` base,
stop and fix the environment before sending real traffic.

Optional, all with working defaults: `COMMAND_CODE_API_BASE`
(`https://api.commandcode.ai/provider/v1`), `COMMAND_CODE_MODEL` (`deepseek/deepseek-v4.1-flash`),
`VITE_DEFAULT_SIM_TODAY` (build-time fallback demo date, used only when `GET /api/v1/dataset` does not answer; the app normally opens on the day after the last day of the loaded data), `DATA_BUILD_MEM` (`6g`), `GLAZED_ORDER_POLICY` (`margin`),
`GLAZED_WASTE_PENALTY` (`0`), `GLAZED_PROMO_SUGGESTIONS` (`true`), `GLAZED_FORECAST_PATH`
(`/forecast/forecast.parquet`), `GLAZED_CORE_URL` (fixed at `http://core:8000` inside the file),
`GLAZED_VOICE` (`true`), `GLAZED_VOICE_API_BASE` (`https://api.openai.com`), `GLAZED_STT_MODEL` (`gpt-transcribe`),
`GLAZED_TTS_MODEL` (`gpt-realtime-2.1-mini`), `GLAZED_TTS_VOICE` (`marin`).

Known limitation of this profile: the backend's database role `glazed_app` is created by
`infra/postgres-init.sql` with the literal password `glazed_dev`, which `GLAZED_DATABASE_URL` in the compose file
matches. It is not a Coolify secret today. The `db` service publishes no host port, so only containers on the stack
network can reach it, but rotating it means editing both files — do that on a real deployment.

## Try the Coolify profile on a workstation first

The same compose file runs locally with any Docker engine (Docker Desktop, or a WSL2 runtime such as Kiri). Coolify
owns routing and TLS, so the profile publishes no port; `infra/docker-compose.coolify.local.yml` adds one:

```sh
docker compose -f infra/docker-compose.coolify.yml -f infra/docker-compose.coolify.local.yml \
  --env-file .env up -d --build
```

Open `http://localhost:8080` (`GLAZED_WEB_PORT`). Over plain HTTP set `GLAZED_COOKIE_SECURE=false` in `.env`.
Agent-Core runs a preflight before it serves: without `COMMAND_CODE_API_KEY` the `core` container exits with
`[FAIL] OPENAI_API_KEY missing`. That is intended — it refuses to start rather than fail on the first turn.

## 4. Domain and TLS

- Open the **`web`** service in the Coolify UI and set its domain (e.g. `https://glazed.example.com`). That is the only
  service that should get one: `db`, `backend` and `core` are internal to the stack network and publish no port.
- Coolify injects its own Traefik (or Caddy) labels and puts `web` on the proxy network. The compose file deliberately
  carries no `traefik.*` labels and joins no external network, so there is nothing to configure by hand and nothing to
  duplicate: the old Traefik profile in `infra/docker-compose.yml` is not involved.
- nginx inside the container serves the PWA and proxies `/api/` to `backend:8080` by Docker DNS; `/internal/` returns
  404 and is never public.
- Enable Coolify's TLS/Let's Encrypt for that domain. With HTTPS on, keep `GLAZED_COOKIE_SECURE=true`.

## 5. The data volume and `data-build`

`glazed_data` is a named volume. `data-build` writes into it, and the backend mounts it read-only twice: at `/data`
(`glazed.duckdb` plus the Parquet tables) and at `/forecast` (`forecast.parquet`).

On every deploy Compose runs two one-shot services before the backend starts (`backend` waits on both with
`service_completed_successfully`):

- `db-init` creates the backend's `glazed_app` role, database and schema if they are missing. It is idempotent, so it
  is safe on every deploy and also repairs a database volume first initialised without them.
- `data-build` runs the fixture build from its image: `data/Dockerfile` bakes the scripts, the ETL/forecast packages
  and the 14 versioned CSVs (`RAW=/work/data/etl/tests/fixtures/raw_min`), always the version of the deployed commit.
  It writes into `glazed_data` mounted at `/out` (`CLEAN=/out`, `FC_OUT=/out`), so `glazed.duckdb` and
  `forecast.parquet` land at the volume root, and it copies the raw CSVs to `raw/` for the backend's integrity
  detectors (`GLAZED_RAW_PATH=/data/raw`).

**This profile mounts no repository file.** Coolify does not keep the checkout on the server after the build: a bind
mount of a repo directory arrives empty, and a bind mount of a repo file arrives as a directory (coollabsio/coolify
#5169, #8107). That is why the data pipeline is baked into an image and the database bootstrap is a service instead of
`infra/postgres-init.sql` mounted into `docker-entrypoint-initdb.d` (which the Traefik profile still does).

What happens if the fixture build fails:

- **ETL stage fails** (or does not produce `glazed.duckdb`) — the script exits non-zero, `data-build` is marked failed,
  the backend is never started, and the deploy fails loudly. This is intentional: without a DuckDB file
  `build_container` raises `GLAZED_DUCKDB_PATH must point to glazed.duckdb` and the backend would crash-loop anyway.
- **Forecast stage fails** — this is expected on the fixture (its no-leakage check cannot be satisfied by a 31-day
  span). The script says so, still exits 0, and the backend starts without `/forecast/forecast.parquet`; it falls back
  to its weekday baseline forecast. This is not an error in the deployment.

Re-running the build is safe: the ETL stage rewrites `glazed.duckdb` from scratch. Nothing deletes the volume unless you
delete the resource (or the volume) explicitly.

## 6. First-deploy checklist

1. **Deployment log.** `data-build` runs first and prints `fixture build done: …`; then the images are built; then the
   containers start. Any failure is visible in the deploy output — read it before touching the UI.
2. **Service health** (Coolify shows a green dot per service, or run `docker compose -f
   infra/docker-compose.coolify.yml ps` on the host from the deployment directory):
   - `db` — healthy (`pg_isready`);
   - `core` — healthy (TCP connect to `:8000`);
   - `backend` — healthy; this one takes up to ~90 s on first start (schema migration, briefing warm-up, Agent-Core
     handshake);
   - `web` — healthy (BusyBox `wget` fetch of the SPA shell);
   - `core-peer-worker` — running, no healthcheck: it is a queue worker with no listening port, so a failed start shows
     up in its logs instead.
3. **Health through the public domain.** The route is `/api/v1/health` (unauthenticated):

   ```sh
   curl -s https://glazed.example.com/api/v1/health
   # {"status":"ok","storage":"postgres","core":"configured","auth_required":false,"demo_login":false}
   ```

   `"core":"configured"` means `GLAZED_CORE_URL` reached the stack; `"storage":"postgres"` means the database is live.
4. **The PWA** loads at the same domain and its API calls go through nginx (`/api/…`), so there is no second hostname to
   configure.
5. **First admin user**, if you did not set `GLAZED_ADMIN_EMAIL`/`GLAZED_ADMIN_PASSWORD`. Passwords are read from stdin,
   never from an argument:

   ```sh
   printf '%s' 'a-strong-password' | python -m glazed_backend.scripts.users add \
     --email admin@example.com --name "Admin" --role admin --stores S001 --password-stdin
   python -m glazed_backend.scripts.users list
   ```

   Run it inside the backend container: open the **backend** service in Coolify and use its terminal, or from the host
   `docker exec -it <backend-container> python -m glazed_backend.scripts.users list` (Coolify appends a suffix to
   container names; find it with `docker ps`). The working directory is already `/app`, so no wrapper is needed and there
   is no `make` target to use here. The store id in the fixture data is `S001`.
6. **Auth.** With `GLAZED_AUTH_REQUIRED=true`, log in with that user; without it, the API is open and the UI shows no
   login. Decide deliberately — see step 3.

## 7. Limits: this dataset proves the deployment, not the product

The fixtures in `data/etl/tests/fixtures/raw_min` are a test fixture: one site, one store (`S001`), two products in the
master plus one deliberately unknown SKU (`SKU-700001`), January 2026, **6 rows in `sales_daily.csv`** (one of them a
duplicate, one deliberately messy: `01/06/2026`, lower-case store and SKU) and **1 row in `inventory_daily.csv`**.

So:

- Every number in the UI — sales, margins, waste, alerts, forecasts — is computed from a handful of toy rows. Treat it
  as meaningless. A green deploy proves the pipeline (CSV → Parquet → DuckDB → backend → UI) is wired correctly, not
  that the analytics are correct.
- The raw-layer integrity detector (alert 9) does run against the fixtures that data-build copies to `/data/raw`, and it has exactly one
  thing to say: `SKU-700001` appears in `sales_daily.csv` but in none of the two products in the product master, so it
  is reported as an orphan. That is the detector working, not a data-quality finding about a business.
- The forecast is absent on purpose (the no-leakage check cannot pass on 31 days), so the backend runs on its weekday
  baseline.
- To run the real thing, supply the real raw CSVs and load them into the `glazed_data` volume: put the 14 CSVs in a
  directory reachable from the host, then either run the ETL with `RAW=<dir>`/`CLEAN=/out` against that volume (a
  `data-build`-style one-off container with the volume mounted read-write), or disable/replace the `data-build` service
  once the volume is populated and keep `GLAZED_DUCKDB_PATH` pointing at the volume's `glazed.duckdb`. The upstream
  dataset submodule this repository used to ship is gone, so that data has to come from somewhere else.
