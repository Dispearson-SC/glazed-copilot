"""Voice: the GPT-Live session adapter (fake HTTP transport), the plain-text delegation answer and the
/api/v1/voice routes."""
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from glazed_backend.adapters.driven.live_voice import DEFAULT_INSTRUCTIONS, LiveVoiceSession
from glazed_backend.adapters.driven.memory import InMemoryUsers
from glazed_backend.adapters.driving.app import Container, create_app
from glazed_backend.application.auth import ManageUsers, PasswordHasher, SessionTokens
from glazed_backend.application.voice import MAX_SDP_BYTES, MAX_SPOKEN_CHARS, VoiceDesk, plain_text
from glazed_backend.domain import Case, DomainError
from glazed_backend.ports.voice import VoiceError, VoiceUnavailable
from tests.fakes import (FakeClock, FakeCore, FakeMetrics, InMemoryAlerts, InMemoryBacktests, InMemoryCases,
                         InMemoryExecutions, InMemoryProposals, InMemoryTrace)

OFFER = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=setup:actpass\r\n"
ANSWER = "v=0\r\no=- 3 4 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=setup:active\r\n"
# The voice delegation names the case it answers on: a case of the store the seeded admin may read.
CASE = Case.new("S030", date(2026, 3, 10))


class FakeVoice:
    """A VoiceService that records the offers it was given."""

    def __init__(self, fail=None):
        self.offers, self.fail = [], fail

    def connect(self, sdp, context=None):
        if self.fail:
            raise self.fail
        self.offers.append((sdp, context))
        return ANSWER


class FakeCopilot:
    """The copilot seam: records the messages and answers a markdown reply."""

    def __init__(self, reply="Pide **doce** cajas de conchas."):
        self.asked, self.reply = [], reply

    def ask(self, text, case_id=None):
        self.asked.append((text, case_id))
        return self.reply


def client(voice="default", required=False, copilot=None, **kw):
    users = InMemoryUsers()
    h = PasswordHasher(n=2 ** 10)
    ManageUsers(users, h).upsert("a@glazed.demo", "A", "admin", [], "correct horse battery")
    desk = VoiceDesk(FakeVoice(), "gpt-live-1.1") if voice == "default" else voice
    cases = InMemoryCases()
    cases.add(CASE)
    c = Container(metrics=FakeMetrics({date(2026, 3, 11): []}), core=FakeCore(), cases=cases, alerts=InMemoryAlerts(),
                  proposals=InMemoryProposals(), executions=InMemoryExecutions(), backtests=InMemoryBacktests(),
                  trace=InMemoryTrace(), clock=FakeClock(), users=users, hasher=h, auth_required=required,
                  sessions=SessionTokens(b"s"), voice=desk, copilot=copilot or FakeCopilot(), **kw)
    return c, TestClient(create_app(c))


# --- adapter: the exact upstream request ---------------------------------------------------------------------------

def adapter(handler, **kw):
    return LiveVoiceSession("secret-key", client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def test_session_request_matches_the_documented_gpt_live_contract():
    seen = {}

    def handler(req):
        seen["url"], seen["auth"] = str(req.url), req.headers["authorization"]
        seen["body"] = req.read()
        return httpx.Response(200, text=ANSWER)
    assert adapter(handler).connect(OFFER) == ANSWER
    import json
    body = json.loads(seen["body"])
    assert seen["url"] == "https://api.openai.com/v1/live/sessions"
    assert seen["auth"] == "Bearer secret-key"
    assert body == {"session": {"model": "gpt-live-1.1", "instructions": DEFAULT_INSTRUCTIONS,
                                "delegation": {"type": "client"}},
                    "transport": {"type": "webrtc", "sdp": OFFER}}
    assert "secret-key" not in seen["body"].decode()


def test_base_url_model_and_instructions_come_from_the_environment():
    seen = {}

    def handler(req):
        import json
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.read())
        return httpx.Response(200, text=ANSWER)
    svc = adapter(handler, base_url="https://proxy.example/v1x/", model="gpt-live-test", instructions="Habla claro.")
    svc.connect(OFFER)
    assert seen["url"] == "https://proxy.example/v1x/v1/live/sessions"
    assert seen["body"]["session"]["model"] == "gpt-live-test"
    assert seen["body"]["session"]["instructions"] == "Habla claro."
    assert seen["body"]["session"]["delegation"] == {"type": "client"}


def test_conversation_context_rides_in_the_instruction_never_in_the_transport():
    seen = {}

    def handler(req):
        import json
        seen["body"] = json.loads(req.read())
        return httpx.Response(200, text=ANSWER)
    adapter(handler).connect(OFFER, context="Gerente: ¿cuánto vendí ayer?\nCopiloto: Ayer vendiste 900 dólares.")
    session = seen["body"]["session"]
    assert "cuánto vendí ayer" in session["instructions"] and DEFAULT_INSTRUCTIONS in session["instructions"]
    assert set(seen["body"]["transport"]) == {"type", "sdp"}


def test_provider_failures_map_to_typed_errors_without_the_key():
    for status, exc in ((401, VoiceUnavailable), (402, VoiceUnavailable), (403, VoiceUnavailable),
                        (429, VoiceUnavailable), (500, VoiceError)):
        try:
            adapter(lambda r, s=status: httpx.Response(s, text="nope")).connect(OFFER)
            assert False, status
        except VoiceError as e:
            assert type(e) is exc and "secret-key" not in str(e)

    def boom(req):
        raise httpx.ReadTimeout("slow")
    for failure in (boom, lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))):
        try:
            adapter(failure).connect(OFFER)
            assert False
        except VoiceError as e:
            assert not isinstance(e, VoiceUnavailable) and "secret-key" not in str(e)
    try:
        adapter(lambda r: httpx.Response(200, text="   ")).connect(OFFER)
        assert False
    except VoiceError as e:
        assert not isinstance(e, VoiceUnavailable) and "secret-key" not in str(e)


# --- application: configuration, input validation, plain text -------------------------------------------------------

def test_config_shape():
    assert VoiceDesk(FakeVoice(), "gpt-live-1.1").config() == {"enabled": True, "mode": "live",
                                                               "model": "gpt-live-1.1", "max_seconds": 60}
    assert VoiceDesk(None, "gpt-live-1.1").config()["enabled"] is False
    assert VoiceDesk(FakeVoice(), "gpt-live-1.1", enabled=False).config()["enabled"] is False


def test_desk_validates_the_offer_and_clips_the_context():
    fv = FakeVoice()
    d = VoiceDesk(fv, "gpt-live-1.1", max_context_chars=20)
    assert d.session(OFFER) == ANSWER and fv.offers == [(OFFER.strip(), None)]
    d.session(OFFER, context="x" * 50)
    assert fv.offers[-1][1] == "x" * 20
    with pytest.raises(ValueError):
        d.session("   ")
    with pytest.raises(ValueError):
        d.session("v" * (MAX_SDP_BYTES + 1))
    assert len(fv.offers) == 2  # a rejected offer never reaches the provider


def test_the_reply_becomes_plain_text():
    assert plain_text("## Resumen\n\n- **Pide** 12 cajas de [Concha](http://x.io/a)\n- Usar `SKU-1`\n") == \
        "Resumen. Pide 12 cajas de Concha. Usar SKU-1."
    assert plain_text("| SKU | Qty |\n|---|---|\n| A | 3 |") == "SKU, Qty. A, 3."
    assert plain_text("```py\nprint(1)\n```") == "" and plain_text("") == ""
    assert plain_text("Hola. ¿Qué tal?") == "Hola. ¿Qué tal?"
    capped = plain_text("Frase corta numero uno. " * 1000)
    assert len(capped) <= MAX_SPOKEN_CHARS and capped.endswith("uno.")


# --- routes -------------------------------------------------------------------------------------------------------

def test_config_and_503_when_voice_is_off():
    _, cl = client(voice=None)
    assert cl.get("/api/v1/voice/config").json() == {"enabled": False, "mode": "live", "model": "", "max_seconds": 60}
    assert cl.post("/api/v1/voice/session", content=OFFER,
                   headers={"content-type": "application/sdp"}).status_code == 503
    assert cl.post("/api/v1/voice/delegate",
                   json={"delegation_id": "d1", "text": "hola", "case_id": CASE.case_id}).status_code == 503
    _, off = client(voice=VoiceDesk(FakeVoice(), "gpt-live-1.1", enabled=False))
    assert off.get("/api/v1/voice/config").json()["enabled"] is False
    assert off.post("/api/v1/voice/session", content=OFFER,
                    headers={"content-type": "application/sdp"}).status_code == 503


def test_config_when_enabled():
    _, cl = client()
    assert cl.get("/api/v1/voice/config").json() == {"enabled": True, "mode": "live", "model": "gpt-live-1.1",
                                                    "max_seconds": 60}


def test_session_accepts_a_raw_sdp_body_and_returns_the_answer_as_sdp():
    c, cl = client()
    r = cl.post("/api/v1/voice/session", content=OFFER, headers={"content-type": "application/sdp"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/sdp")
    assert r.text == ANSWER
    assert c.voice.service.offers == [(OFFER.strip(), None)]
    r = cl.post("/api/v1/voice/session", content=OFFER, headers={"content-type": "text/plain; charset=utf-8"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/sdp")


def test_session_accepts_a_json_offer_with_context():
    c, cl = client()
    r = cl.post("/api/v1/voice/session", json={"sdp": OFFER, "context": "Gerente: hola"})
    assert r.status_code == 200 and r.text == ANSWER
    assert c.voice.service.offers == [(OFFER.strip(), "Gerente: hola")]


def test_session_rejects_an_empty_or_oversized_offer():
    c, cl = client()
    assert cl.post("/api/v1/voice/session", content=b"", headers={"content-type": "application/sdp"}).status_code == 400
    assert cl.post("/api/v1/voice/session", json={"sdp": ""}).status_code == 400
    assert cl.post("/api/v1/voice/session", json={"context": "x"}).status_code == 400
    big = "v" * (MAX_SDP_BYTES + 1)
    assert cl.post("/api/v1/voice/session", content=big, headers={"content-type": "application/sdp"}).status_code == 400
    assert cl.post("/api/v1/voice/session", json={"sdp": big}).status_code == 400
    assert c.voice.service.offers == []  # nothing reached the provider


def test_provider_errors_surface_as_502_and_503():
    assert client(voice=VoiceDesk(FakeVoice(VoiceError("down")), "m"))[1].post(
        "/api/v1/voice/session", content=OFFER, headers={"content-type": "application/sdp"}).status_code == 502
    assert client(voice=VoiceDesk(FakeVoice(VoiceUnavailable("quota")), "m"))[1].post(
        "/api/v1/voice/session", content=OFFER, headers={"content-type": "application/sdp"}).status_code == 503


def test_delegate_runs_one_turn_and_returns_plain_text_with_the_same_delegation_id():
    copilot = FakeCopilot()
    _, cl = client(copilot=copilot)
    body = {"delegation_id": "dlg-1", "text": "¿cuánto pido hoy?", "case_id": CASE.case_id,
            "transcript": [{"role": "user", "text": "hola"}, {"role": "assistant", "text": "¿Qué necesitas?"}]}
    r = cl.post("/api/v1/voice/delegate", json=body)
    assert r.status_code == 200
    assert r.json() == {"delegation_id": "dlg-1", "content": "Pide doce cajas de conchas."}
    assert len(copilot.asked) == 1
    sent, case_id = copilot.asked[0]
    assert case_id == CASE.case_id
    assert "Gerente: hola" in sent and "Copiloto: ¿Qué necesitas?" in sent and "Gerente: ¿cuánto pido hoy?" in sent


def test_delegate_requires_a_delegation_id_and_never_answers_with_markdown():
    _, cl = client()
    assert cl.post("/api/v1/voice/delegate", json={"text": "hola", "case_id": CASE.case_id}).status_code == 422
    assert cl.post("/api/v1/voice/delegate",
                   json={"delegation_id": "  ", "case_id": CASE.case_id}).status_code == 400
    _, md = client(copilot=FakeCopilot("## Pedido\n- **12** cajas de `CONCHA`\n"))
    out = md.post("/api/v1/voice/delegate",
                  json={"delegation_id": "d2", "text": "hola", "case_id": CASE.case_id}).json()
    assert out == {"delegation_id": "d2", "content": "Pedido. 12 cajas de CONCHA."}


def test_the_delegation_runs_a_real_turn_through_the_copilot_seam():
    """No fake copilot: the bridge drives the text chat's own AskAgent/GetTurn over the injected Core."""
    from glazed_backend.adapters.driven.memory import InMemoryTurns
    from glazed_backend.application import StartCase
    from glazed_backend.application.voice import CopilotTurn, LiveDelegation
    cases, core, clock, turns = InMemoryCases(), FakeCore(), FakeClock(), InMemoryTurns()
    case = StartCase(cases).execute(store_id="S030", sim_today=date(2026, 3, 10))
    turn = CopilotTurn(cases, core, None, clock, turns, poll_s=0.0)
    out = LiveDelegation(turn).execute("dlg-9", [{"role": "user", "text": "hola"}], "¿cuánto pido hoy?",
                                       case.case_id)
    assert out["delegation_id"] == "dlg-9"
    assert core.sent[0][2] == "[canal: voz] Gerente: hola\nGerente: ¿cuánto pido hoy?\n" \
        "Responde en español, en una o dos frases cortas y sin markdown."
    assert out["content"].startswith("echo: Gerente: hola") and "canal" not in out["content"]
    assert len(core.sent) == 1  # exactly one turn, no second reasoning path
    # an unknown case is a request error, never the spoken fallback that a failed TURN gets
    with pytest.raises(DomainError):
        LiveDelegation(turn).execute("dlg-10", [{"role": "user", "text": "hola"}], "hola", "no-such-case")
    assert len(core.sent) == 1


def test_delegate_survives_a_failing_turn_with_a_spoken_fallback():
    class Broken(FakeCopilot):
        def ask(self, text, case_id=None):
            raise RuntimeError("core down")
    _, cl = client(copilot=Broken())
    r = cl.post("/api/v1/voice/delegate", json={"delegation_id": "d3", "text": "hola", "case_id": CASE.case_id})
    assert r.status_code == 200
    assert r.json()["delegation_id"] == "d3" and "no pude" in r.json()["content"].lower()


def test_a_delegate_without_a_case_is_rejected_before_any_turn():
    """Voice must name the case it answers on: without one there is no store to check, so the request is refused."""
    copilot = FakeCopilot()
    _, cl = client(copilot=copilot)
    r = cl.post("/api/v1/voice/delegate", json={"delegation_id": "d4", "text": "hola"})
    assert r.status_code == 422
    assert cl.post("/api/v1/voice/delegate",
                   json={"delegation_id": "d5", "text": "hola", "case_id": ""}).status_code == 422
    assert copilot.asked == []  # no case, no turn


def test_a_delegate_on_an_unknown_case_answers_404_and_starts_no_turn():
    copilot = FakeCopilot()
    _, cl = client(copilot=copilot)
    r = cl.post("/api/v1/voice/delegate", json={"delegation_id": "d6", "text": "hola", "case_id": "ghost"})
    assert r.status_code == 404
    assert copilot.asked == []


def test_a_delegate_on_another_store_answers_403_and_starts_no_turn():
    """The guard: a user restricted to other stores cannot talk to the copilot about this case."""
    copilot = FakeCopilot()
    c, cl = client(required=True, copilot=copilot)
    ManageUsers(c.users, c.hasher).upsert("m01@glazed.demo", "M", "manager", ["S001"], "correct horse battery")
    body = {"delegation_id": "d7", "text": "hola", "case_id": CASE.case_id}
    assert cl.post("/api/v1/auth/login", json={"email": "m01@glazed.demo", "password": "correct horse battery"
                                               }).status_code == 200
    assert cl.post("/api/v1/voice/delegate", json=body).status_code == 403
    assert copilot.asked == []  # the turn never started
    # a user allowed on that store gets the answer
    assert cl.post("/api/v1/auth/login", json={"email": "a@glazed.demo", "password": "correct horse battery"
                                               }).status_code == 200
    assert cl.post("/api/v1/voice/delegate", json={**body, "delegation_id": "d8"}).status_code == 200
    assert [case_id for _, case_id in copilot.asked] == [CASE.case_id]


def test_auth_guard_applies_to_voice_routes():
    _, cl = client(required=True)
    assert cl.get("/api/v1/voice/config").status_code == 401
    assert cl.post("/api/v1/voice/session", content=OFFER,
                   headers={"content-type": "application/sdp"}).status_code == 401
    assert cl.post("/api/v1/voice/delegate",
                   json={"delegation_id": "d1", "case_id": CASE.case_id}).status_code == 401
    assert cl.post("/api/v1/auth/login", json={"email": "a@glazed.demo", "password": "correct horse battery"}).status_code == 200
    assert cl.get("/api/v1/voice/config").status_code == 200


def test_voice_wiring_uses_its_own_namespace_and_is_off_without_a_key():
    """The deployment seam: voice reads GLAZED_LIVE_* and never the OpenAI-compatible names the LLM service carries,
    and an empty key leaves every voice route answering 503 instead of half-working."""
    from glazed_backend.adapters.driving.app import build_voice

    off = build_voice({})
    assert (off.enabled, off.config()["mode"], off.service) == (False, "live", None)

    on = build_voice({"GLAZED_LIVE_API_KEY": "sk-live", "GLAZED_LIVE_MODEL": "gpt-live-9"})
    assert on.enabled is True and on.config()["model"] == "gpt-live-9"
    assert on.service.base_url == "https://api.openai.com"

    # the LLM credential's variable name must never switch voice on: it belongs to Command Code on the core service.
    assert build_voice({"OPENAI_API_KEY": "command-code-key"}).enabled is False
    assert build_voice({"GLAZED_LIVE_API_KEY": "sk", "GLAZED_VOICE": "off"}).enabled is False
