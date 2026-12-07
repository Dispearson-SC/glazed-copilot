"""GET /api/v1/dataset: the span of the loaded data, so the app's dates follow the data instead of a literal."""
from datetime import date

from fastapi.testclient import TestClient

from glazed_backend.adapters.driving.app import Container, create_app
from glazed_backend.application.auth import ManageUsers, PasswordHasher, SessionTokens
from glazed_backend.adapters.driven.memory import InMemoryUsers
from tests.fakes import (FakeClock, FakeCore, FakeMetrics, InMemoryAlerts, InMemoryBacktests, InMemoryCases,
                         InMemoryExecutions, InMemoryProposals, InMemoryTrace)

FAST = PasswordHasher(n=2 ** 10)
PW = "correct horse battery"


def client_for(metrics: FakeMetrics, **kw) -> TestClient:
    c = Container(metrics=metrics, core=FakeCore(), cases=InMemoryCases(), alerts=InMemoryAlerts(),
                  proposals=InMemoryProposals(), executions=InMemoryExecutions(), backtests=InMemoryBacktests(),
                  trace=InMemoryTrace(), clock=FakeClock(), **kw)
    return TestClient(create_app(c))


def test_dataset_reports_the_loaded_span_and_the_day_after_it():
    client = client_for(FakeMetrics())
    r = client.get("/api/v1/dataset")
    assert r.status_code == 200, r.text
    assert r.json() == {"first_day": "2025-10-01", "last_day": "2026-07-18", "default_sim_today": "2026-07-19"}


def test_dataset_without_data_answers_a_clear_error_not_a_traceback():
    m = FakeMetrics()
    m.span = None  # an empty database
    r = client_for(m).get("/api/v1/dataset")
    assert r.status_code == 503
    assert "no trading data" in r.json()["detail"]


def test_dataset_follows_the_stores_route_auth_behaviour():
    users = InMemoryUsers()
    ManageUsers(users, FAST).upsert("m30@glazed.demo", "Manager 30", "manager", ["S030"], PW)
    m = FakeMetrics()
    c = Container(metrics=m, core=FakeCore(), cases=InMemoryCases(), alerts=InMemoryAlerts(),
                  proposals=InMemoryProposals(), executions=InMemoryExecutions(), backtests=InMemoryBacktests(),
                  trace=InMemoryTrace(), clock=FakeClock(), users=users, hasher=FAST, auth_required=True,
                  sessions=SessionTokens(b"test-secret"))
    client = TestClient(create_app(c))
    assert client.get("/api/v1/dataset").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "m30@glazed.demo", "password": PW}).status_code == 200
    assert client.get("/api/v1/stores").status_code == 200  # PRESERVE: the sibling route is unchanged
    r = client.get("/api/v1/dataset")
    assert r.status_code == 200 and r.json()["default_sim_today"] == "2026-07-19"


def test_dataset_is_not_store_scoped():
    """The demo clock is a dataset fact, not a store one: a single-store manager still reads the whole span."""
    users = InMemoryUsers()
    ManageUsers(users, FAST).upsert("m30@glazed.demo", "Manager 30", "manager", ["S030"], PW)
    c = Container(metrics=FakeMetrics(), core=FakeCore(), cases=InMemoryCases(), alerts=InMemoryAlerts(),
                  proposals=InMemoryProposals(), executions=InMemoryExecutions(), backtests=InMemoryBacktests(),
                  trace=InMemoryTrace(), clock=FakeClock(), users=users, hasher=FAST, auth_required=True,
                  sessions=SessionTokens(b"test-secret"))
    client = TestClient(create_app(c))
    client.post("/api/v1/auth/login", json={"email": "m30@glazed.demo", "password": PW})
    body = client.get("/api/v1/dataset").json()
    assert body["first_day"] == "2025-10-01" and date.fromisoformat(body["last_day"]) < date.fromisoformat(
        body["default_sim_today"])
