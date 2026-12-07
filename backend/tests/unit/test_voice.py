"""Voice: speakable-text conversion, the replay cache, the OpenAI adapter (fake HTTP + fake socket) and the
/api/v1/voice routes."""
import base64
import json
import struct
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from glazed_backend.adapters.driven.memory import InMemoryUsers
from glazed_backend.adapters.driven.openai_voice import (DEFAULT_STT_MODEL, DEFAULT_TTS_MODEL, DEFAULT_VOICE,
                                                        TTS_INSTRUCTIONS, OpenAIVoice)
from glazed_backend.adapters.driving.app import Container, create_app
from glazed_backend.application.auth import ManageUsers, PasswordHasher, SessionTokens
from glazed_backend.application.voice import (MAX_AUDIO_BYTES, MAX_SPEAK_CHARS, VoiceDesk, chunk_text, speakable_text)
from glazed_backend.ports.voice import VoiceError, VoiceUnavailable
from tests.fakes import (FakeClock, FakeCore, FakeMetrics, InMemoryAlerts, InMemoryBacktests, InMemoryCases,
                         InMemoryExecutions, InMemoryProposals, InMemoryTrace)

PCM = b"\x01\x00\x02\x00"  # two 16-bit little-endian samples


class FakeVoice:
    """A VoiceService that records what it was given and returns raw PCM."""

    def __init__(self, fail=None):
        self.speaks, self.heard, self.fail = [], [], fail

    def transcribe(self, audio, mime, language="es"):
        if self.fail:
            raise self.fail
        self.heard.append((len(audio), mime, language))
        return "  cuanto pido hoy  "

    def speak(self, text):
        if self.fail:
            raise self.fail
        self.speaks.append(text)
        return PCM


def client(voice="default", required=False, **kw):
    users = InMemoryUsers()
    h = PasswordHasher(n=2 ** 10)
    ManageUsers(users, h).upsert("a@glazed.demo", "A", "admin", [], "correct horse battery")
    desk = VoiceDesk(FakeVoice(), "Spanish_Test", "speech-test") if voice == "default" else voice
    c = Container(metrics=FakeMetrics({date(2026, 3, 11): []}), core=FakeCore(), cases=InMemoryCases(), alerts=InMemoryAlerts(),
                  proposals=InMemoryProposals(), executions=InMemoryExecutions(), backtests=InMemoryBacktests(),
                  trace=InMemoryTrace(), clock=FakeClock(), users=users, hasher=h, auth_required=required,
                  sessions=SessionTokens(b"s"), voice=desk, **kw)
    return c, TestClient(create_app(c))


def audio(n=100):
    return {"audio": ("rec.webm", b"x" * n, "audio/webm;codecs=opus")}


def parse_wav(data):
    """(riff size, format, channels, rate, bits, data size) from a canonical 44-byte RIFF/WAVE header."""
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE" and data[12:16] == b"fmt " and data[36:40] == b"data"
    riff, = struct.unpack("<I", data[4:8])
    fmt_size, fmt, channels, rate, _byte_rate, _align, bits = struct.unpack("<IHHIIHH", data[16:36])
    size, = struct.unpack("<I", data[40:44])
    assert fmt_size == 16
    return {"riff": riff, "fmt": fmt, "channels": channels, "rate": rate, "bits": bits, "size": size}


# --- speakable text -------------------------------------------------------------------------------------------

def test_markdown_is_stripped():
    md = ("## Resumen\n\n- **Pedir** 12 cajas de [Concha](http://x.io/a)\n- Usar `SKU-1`\n\n"
          "| SKU | Qty |\n|---|---|\n| A | 3 |\n\n```py\nprint(1)\n```\n> nota _importante_ https://a.b/c\n")
    out = speakable_text(md)
    for bad in ("#", "*", "`", "|", "](", "http", "print", "---"):
        assert bad not in out
    assert "Pedir 12 cajas de Concha" in out and "SKU, Qty" in out and "nota importante" in out
    assert "  " not in out


def test_money_is_made_speakable_and_plain_text_is_kept():
    assert speakable_text("Ganas $1,234.50 y pierdes $40") == "Ganas 1234 dólares con 50 centavos y pierdes 40 dólares."
    assert speakable_text("Hola. ¿Qué tal?") == "Hola. ¿Qué tal?"
    assert speakable_text("") == "" and speakable_text("```x```") == ""


def test_long_text_is_capped_at_a_sentence_boundary():
    out = speakable_text("Frase corta numero uno. " * 100)
    assert len(out) <= 900 and out.endswith("uno.")
    nospace = speakable_text("palabra " * 300)
    assert len(nospace) <= 901 and nospace.endswith(".")


def test_chunking_never_exceeds_the_provider_call():
    text = speakable_text(" ".join(f"Frase numero {i} de la respuesta." for i in range(100)), 10 ** 9)
    chunks = chunk_text(text)
    assert len(chunks) > 3 and " ".join(chunks) == text and all(len(c) <= MAX_SPEAK_CHARS for c in chunks)


# --- WAV join -------------------------------------------------------------------------------------------------

def test_chunks_are_joined_as_pcm_under_one_wav_header():
    """The provider returns raw 24 kHz PCM16 per chunk: the whole reply is ONE wav file, not a stack of wav files."""
    class Tone(FakeVoice):
        def __init__(self):
            super().__init__()
            self.pcm = []

        def speak(self, text):
            self.speaks.append(text)
            self.pcm.append(bytes([len(self.pcm) + 1]) * (len(self.pcm) + 1))  # distinguishable PCM per chunk
            return self.pcm[-1]

    fv = Tone()
    text = " ".join(f"Frase numero {i} de la respuesta." for i in range(100))  # long enough to be split
    out = VoiceDesk(fv, "v", "m").speak(text)
    assert len(fv.speaks) > 3
    pcm = b"".join(fv.pcm)
    head = parse_wav(out)
    assert head == {"riff": 36 + len(pcm), "fmt": 1, "channels": 1, "rate": 24000, "bits": 16, "size": len(pcm)}
    assert out[44:] == pcm  # the PCM of every chunk, in order, after the single header
    assert out.count(b"RIFF") == 1 and out.count(b"data") == 1


def test_a_single_chunk_is_also_a_playable_wav():
    _, cl = client()
    r = cl.post("/api/v1/voice/speak", json={"text": "Hola mundo."})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    body, head = r.content, parse_wav(r.content)
    assert head["rate"] == 24000 and head["bits"] == 16 and head["channels"] == 1
    assert head["size"] == len(PCM) and body[44:] == PCM


# --- desk: cache ---------------------------------------------------------------------------------------------

def test_replay_hits_the_cache_and_lru_evicts():
    fv = FakeVoice()
    d = VoiceDesk(fv, "v", "m", cache_size=2)
    assert d.speak("**uno**") == d.speak("uno.") == d.speak("uno.")
    assert len(fv.speaks) == 1
    d.speak("dos"); d.speak("tres")
    d.speak("uno")
    assert len(fv.speaks) == 4  # "uno" was evicted
    assert VoiceDesk(fv, "other", "m").enabled


# --- STT adapter (fake HTTP transport) -------------------------------------------------------------------------

def adapter(handler, **kw):
    return OpenAIVoice("secret-key", client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def test_stt_sends_the_documented_multipart_upload():
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), auth=req.headers["authorization"], body=req.read(),
                    ctype=req.headers["content-type"])
        return httpx.Response(200, json={"text": "cuanto pido hoy", "usage": {"type": "tokens"}})
    assert adapter(handler).transcribe(b"abc", "audio/webm;codecs=opus", "es") == "cuanto pido hoy"
    assert seen["url"] == "https://api.openai.com/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer secret-key" and seen["ctype"].startswith("multipart/form-data")
    body = seen["body"]
    assert b'name="file"; filename="audio.webm"' in body  # the extension identifies the format
    assert b'name="model"' in body and DEFAULT_STT_MODEL.encode() in body
    assert b'name="language"' in body and b"\r\nes\r\n" in body
    assert b'name="response_format"' in body and b"json" in body
    assert b"secret-key" not in body


@pytest.mark.parametrize("mime,ext", [("audio/webm;codecs=opus", "webm"), ("audio/mp4", "m4a"), ("audio/mpeg", "mp3"),
                                      ("audio/wav", "wav"), ("audio/ogg", "ogg"), ("audio/flac", "flac"),
                                      ("audio/x-m4a", "m4a"), ("", "webm")])
def test_stt_upload_filename_matches_the_browser_format(mime, ext):
    seen = {}

    def handler(req):
        seen["body"] = req.read()
        return httpx.Response(200, json={"text": "hola"})
    adapter(handler).transcribe(b"abc", mime, "es")
    assert f'filename="audio.{ext}"'.encode() in seen["body"]


def test_stt_base_url_model_and_language_come_from_the_configuration():
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), body=req.read())
        return httpx.Response(200, json={"text": "hola"})
    svc = adapter(handler, base_url="https://proxy.example/openai/", stt_model="gpt-transcribe-x")
    svc.transcribe(b"a", "audio/webm", "pt")
    assert seen["url"] == "https://proxy.example/openai/v1/audio/transcriptions"
    assert b"gpt-transcribe-x" in seen["body"] and b"\r\npt\r\n" in seen["body"]


def test_provider_failures_map_to_typed_errors_without_the_key():
    for status, exc in ((401, VoiceUnavailable), (402, VoiceUnavailable), (403, VoiceUnavailable), (429, VoiceUnavailable),
                        (500, VoiceError), (400, VoiceError)):
        try:
            adapter(lambda r, s=status: httpx.Response(s, json={"error": {"message": "secret-key rejected"}})
                    ).transcribe(b"a", "audio/webm")
            assert False, status
        except VoiceError as e:
            assert type(e) is exc and "secret-key" not in str(e)

    def boom(req):
        raise httpx.ReadTimeout("slow")
    for failure in (boom, lambda r: (_ for _ in ()).throw(httpx.ConnectError("down"))):
        try:
            adapter(failure).transcribe(b"a", "audio/webm")
            assert False
        except VoiceError as e:
            assert not isinstance(e, VoiceUnavailable) and "secret-key" not in str(e)
    try:
        adapter(lambda r: httpx.Response(200, json={"nope": 1})).transcribe(b"a", "audio/webm")
        assert False
    except VoiceError as e:
        assert not isinstance(e, VoiceUnavailable)


# --- TTS adapter (fake socket) ---------------------------------------------------------------------------------

class FakeSocket:
    """A websockets.sync.client connection: records what the adapter sends and replays scripted server events."""

    def __init__(self, events, fail_recv=None):
        self.sent, self.events, self.closed, self.fail_recv = [], list(events), False, fail_recv

    def send(self, data):
        self.sent.append(json.loads(data))

    def recv(self, timeout=None):
        if self.fail_recv:
            raise self.fail_recv
        if not self.events:
            raise AssertionError("the adapter asked for an event nobody scripted")
        return json.dumps(self.events.pop(0))

    def close(self):
        self.closed = True


def audio_events(pcm=PCM * 3, transcript="Pide 1000 dólares."):
    delta = base64.b64encode(pcm).decode()
    return [{"type": "session.created", "session": {}},
            {"type": "response.created", "response": {"status": "in_progress"}},
            {"type": "response.output_audio.delta", "delta": delta[:8]},
            {"type": "response.output_audio.delta", "delta": delta[8:]},
            {"type": "response.output_audio_transcript.delta", "delta": transcript[:6]},
            {"type": "response.output_audio_transcript.delta", "delta": transcript[6:]},
            {"type": "response.output_audio_transcript.done", "transcript": transcript},
            {"type": "response.output_audio.done"},
            {"type": "response.done", "response": {"status": "completed"}}]


class SocketFactory:
    """The injected connect function: remembers the URL/headers and hands out the scripted socket."""

    def __init__(self, socket):
        self.socket, self.calls = socket, []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return self.socket


def tts(events=None, **kw):
    sock = FakeSocket(events if events is not None else audio_events(), **{k: v for k, v in kw.items() if k == "fail_recv"})
    factory = SocketFactory(sock)
    return OpenAIVoice("secret-key", connect=factory, **{k: v for k, v in kw.items() if k != "fail_recv"}), sock, factory


def test_tts_opens_one_short_lived_realtime_connection_and_sends_the_documented_sequence():
    svc, sock, factory = tts()
    assert svc.speak("Pide 1000 dólares.") == PCM * 3
    (url, kw), = factory.calls
    assert url == f"wss://api.openai.com/v1/realtime?model={DEFAULT_TTS_MODEL}"
    assert kw["additional_headers"] == {"Authorization": "Bearer secret-key"}
    assert sock.closed is True  # one connection per synthesis, never a conversation
    update, item, create = sock.sent
    assert update == {"type": "session.update",
                      "session": {"type": "realtime", "output_modalities": ["audio"], "instructions": TTS_INSTRUCTIONS,
                                  "audio": {"output": {"format": {"type": "audio/pcm", "rate": 24000},
                                                       "voice": DEFAULT_VOICE}}}}
    assert item == {"type": "conversation.item.create",
                    "item": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": "Pide 1000 dólares."}]}}
    assert create == {"type": "response.create"}
    assert "secret-key" not in json.dumps(sock.sent)


def test_the_tts_prompt_is_a_verbatim_reader():
    """A text-to-speech reader, not an assistant: it must not answer the message it reads."""
    assert "texto a voz" in TTS_INSTRUCTIONS and "español" in TTS_INSTRUCTIONS
    for rule in ("palabra por palabra", "No añadas", "No respondas"):
        assert rule in TTS_INSTRUCTIONS


def test_tts_returns_the_decoded_pcm_of_every_delta():
    svc, _, _ = tts()
    assert svc.speak("Pide 1000 dólares.") == PCM * 3


def test_the_transcript_done_event_replaces_the_streamed_text():
    """`transcript.delta` is a partial; `transcript.done` carries the full transcript the guard must read."""
    events = audio_events()
    events[4] = {"type": "response.output_audio_transcript.delta", "delta": "Pide 100 cajas."}
    events[5] = {"type": "response.output_audio_transcript.delta", "delta": ""}
    svc, _, _ = tts(events)
    assert svc.speak("Pide 1000 dólares.") == PCM * 3  # the wrong deltas are replaced by the final transcript


def test_realtime_url_derives_the_scheme_from_the_http_base():
    assert OpenAIVoice("k", base_url="http://localhost:8080").realtime_url() == "ws://localhost:8080/v1/realtime?model=" + DEFAULT_TTS_MODEL
    assert OpenAIVoice("k", base_url="https://proxy.example/openai", tts_model="gpt-x").realtime_url() == \
        "wss://proxy.example/openai/v1/realtime?model=gpt-x"


def test_an_unfinished_response_is_a_failure():
    events = [{"type": "response.output_audio.delta", "delta": base64.b64encode(PCM).decode()},
              {"type": "response.done", "response": {"status": "failed"}}]
    try:
        tts(events)[0].speak("hola")
        assert False
    except VoiceError as e:
        assert "failed" in str(e)


def test_an_empty_response_is_a_failure():
    try:
        tts([{"type": "response.done", "response": {"status": "completed"}}])[0].speak("hola")
        assert False
    except VoiceError as e:
        assert "unusable audio" in str(e)


@pytest.mark.parametrize("code,exc", [("invalid_api_key", VoiceUnavailable), ("insufficient_quota", VoiceUnavailable),
                                      ("rate_limit_exceeded", VoiceUnavailable), ("invalid_value", VoiceError)])
def test_an_error_event_is_a_typed_failure(code, exc):
    events = [{"type": "error", "error": {"type": "invalid_request_error", "code": code, "message": "secret-key nope"}}]
    try:
        tts(events)[0].speak("hola")
        assert False
    except VoiceError as e:
        assert type(e) is exc and "secret-key" not in str(e) and code in str(e)


def test_a_handshake_rejection_is_a_typed_failure_without_the_key():
    class Rejected(Exception):
        def __init__(self, status):
            self.response = type("R", (), {"status_code": status})()

    def refuse(status):
        def connect(url, **kw):
            raise Rejected(status)
        return connect

    for status, exc in ((401, VoiceUnavailable), (403, VoiceUnavailable), (429, VoiceUnavailable), (500, VoiceError)):
        try:
            OpenAIVoice("secret-key", connect=refuse(status)).speak("x")
            assert False
        except VoiceError as e:
            assert type(e) is exc and "secret-key" not in str(e) and str(status) in str(e)

    def timeout(url, **kw):
        raise TimeoutError("slow")
    try:
        OpenAIVoice("secret-key", connect=timeout).speak("x")
        assert False
    except VoiceError as e:
        assert not isinstance(e, VoiceUnavailable) and "secret-key" not in str(e)


def test_a_transport_failure_while_reading_is_a_502_without_the_key():
    svc, _, _ = tts(fail_recv=ConnectionResetError("secret-key dropped"))
    try:
        svc.speak("hola")
        assert False
    except VoiceError as e:
        assert not isinstance(e, VoiceUnavailable) and "secret-key" not in str(e)


def test_the_whole_synthesis_is_bounded():
    """A socket that never finishes does not hang the request: the synthesis has its own deadline."""
    class Endless(FakeSocket):
        def recv(self, timeout=None):
            return json.dumps({"type": "response.output_audio.delta", "delta": ""})
    svc = OpenAIVoice("secret-key", connect=lambda url, **kw: Endless([]), tts_timeout=0.05)
    try:
        svc.speak("Hola.")
        assert False
    except VoiceError as e:
        assert not isinstance(e, VoiceUnavailable) and "timed out" in str(e)


# --- the number guard ------------------------------------------------------------------------------------------

def test_a_verbatim_read_passes_the_number_guard():
    """The guard compares the model's own transcript with the text, normalizing the separators it may change."""
    for said, transcript in (("Pide 1000 dólares.", "Pide 1000 dólares."),
                             ("Pide 1,000 dólares.", "Pide 1000 dólares."),
                             ("Vendiste 1234.50 y 2,5 kilos.", "Vendiste 1 234,50 y 2.5 kilos."),
                             ("Son 8.0 cajas y $1,234,567.", "Son 8,0 cajas y 1.234.567 dólares."),
                             ("Sin cifras aquí.", "Sin cifras aquí.")):
        svc = tts(audio_events(transcript=transcript))[0]
        assert svc.speak(said) == PCM * 3


def test_a_changed_number_refuses_the_audio():
    """Never serve audio that may speak a wrong figure: the transcript itself is the evidence."""
    for said, transcript in (("Pide 1000 cajas.", "Pide 100 cajas."),      # digits dropped
                             ("Pide 1000 cajas.", "Pide mil cajas."),       # read as words: refused (strict)
                             ("Vendiste 1234.50.", "Vendiste 1234.05."),    # digits altered
                             ("Pide 8.0 cajas.", "Pide 80 cajas."),         # separator moved
                             ("Son $1,234,567.", "Son 1,234 dólares.")):    # a number dropped from the middle
        try:
            tts(audio_events(transcript=transcript))[0].speak(said)
            assert False, said
        except VoiceError as e:
            assert not isinstance(e, VoiceUnavailable)
            assert str(e).startswith("voice provider changed a number")
            assert str(e) == "voice provider changed a number while reading"


def test_numbers_are_read_in_one_canonical_form():
    from glazed_backend.adapters.driven.openai_voice import numbers_in
    assert numbers_in("$1,234.50, 2,5 kg, 1 000 y 8.0") == {"1234.5", "2.5", "1000", "8"}
    assert numbers_in("nada") == set()


# --- routes ---------------------------------------------------------------------------------------------------

def test_config_and_503_when_voice_is_off():
    _, cl = client(voice=None)
    assert cl.get("/api/v1/voice/config").json()["enabled"] is False
    assert cl.post("/api/v1/voice/transcribe", files=audio()).status_code == 503
    assert cl.post("/api/v1/voice/speak", json={"text": "hola"}).status_code == 503
    _, off = client(voice=VoiceDesk(None, "v", "m"))
    assert off.get("/api/v1/voice/config").json() == {"enabled": False, "stt": False, "tts": False, "voice_id": "v", "max_seconds": 60}
    _, flag = client(voice=VoiceDesk(FakeVoice(), "v", "m", enabled=False))
    assert flag.post("/api/v1/voice/speak", json={"text": "hola"}).status_code == 503


def test_config_when_enabled():
    _, cl = client()
    assert cl.get("/api/v1/voice/config").json() == {"enabled": True, "stt": True, "tts": True, "voice_id": "Spanish_Test", "max_seconds": 60}


def test_transcribe_returns_text_and_validates_input():
    c, cl = client()
    r = cl.post("/api/v1/voice/transcribe", files=audio(500))
    assert r.status_code == 200 and r.json() == {"text": "cuanto pido hoy", "language_suspect": False}
    assert c.voice.service.heard == [(500, "audio/webm;codecs=opus", "es")]
    assert cl.post("/api/v1/voice/transcribe", files=audio(0)).status_code == 400
    assert cl.post("/api/v1/voice/transcribe", files=audio(MAX_AUDIO_BYTES + 1)).status_code == 400
    assert cl.post("/api/v1/voice/transcribe", files={"other": ("a", b"x", "audio/webm")}).status_code == 400


def test_speak_returns_wav_and_replay_uses_the_cache():
    c, cl = client()
    r = cl.post("/api/v1/voice/speak", json={"text": "## Hola\n**Pide** $1,000"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[44:] == PCM
    assert cl.post("/api/v1/voice/speak", json={"text": "## Hola\n**Pide** $1,000"}).content == r.content
    assert c.voice.service.speaks == ["Hola. Pide 1000 dólares."]
    assert cl.post("/api/v1/voice/speak", json={"text": "```x```"}).status_code == 400


def test_provider_errors_surface_as_502_and_503():
    assert client(voice=VoiceDesk(FakeVoice(VoiceError("down")), "v", "m"))[1].post("/api/v1/voice/speak", json={"text": "a"}).status_code == 502
    assert client(voice=VoiceDesk(FakeVoice(VoiceUnavailable("quota")), "v", "m"))[1].post("/api/v1/voice/transcribe", files=audio()).status_code == 503


def test_a_changed_number_surfaces_as_502_and_no_audio():
    """The route refuses the audio when the provider changed a number, so the chat shows the text and nothing speaks."""
    svc = tts(audio_events(transcript="Pide 100 cajas."))[0]
    _, cl = client(voice=VoiceDesk(svc, "v", "m"))
    r = cl.post("/api/v1/voice/speak", json={"text": "Pide 1000 cajas."})
    assert r.status_code == 502 and "changed a number" in r.json()["detail"]


def test_auth_guard_applies_to_voice_routes():
    _, cl = client(required=True)
    assert cl.get("/api/v1/voice/config").status_code == 401
    assert cl.post("/api/v1/voice/speak", json={"text": "hola"}).status_code == 401
    assert cl.post("/api/v1/voice/transcribe", files=audio()).status_code == 401
    assert cl.post("/api/v1/auth/login", json={"email": "a@glazed.demo", "password": "correct horse battery"}).status_code == 200
    assert cl.get("/api/v1/voice/config").status_code == 200


# --- long text: chunking, parallel synthesis, concatenation --------------------------------------------------------------

def _long(n):
    return " ".join(f"Frase numero {i} de la respuesta." for i in range(n))


def test_long_text_is_chunked_and_concatenated_in_order():
    class Echo(FakeVoice):
        def speak(self, text):  # audio = the text itself, so the output order is observable
            import time; time.sleep(0.02 if text.startswith("Frase numero 0 ") else 0)
            self.speaks.append(text)
            return text.encode()
    fv = Echo()
    text = _long(100)  # ~3400 chars
    out = VoiceDesk(fv, "v", "m").speak(text)
    assert len(fv.speaks) > 3 and all(len(c) <= 900 for c in fv.speaks)
    assert " ".join(sorted(fv.speaks, key=text.index)) == speakable_text(text, 10 ** 9)
    assert out[44:] == "".join(sorted(fv.speaks, key=text.index)).encode()


def test_long_text_hits_cache_and_key_includes_voice():
    fv = FakeVoice()
    d = VoiceDesk(fv, "v1", "m")
    d.speak(_long(60)); n = len(fv.speaks)
    d.speak(_long(60))
    assert len(fv.speaks) == n
    VoiceDesk(fv, "v2", "m").speak(_long(60))
    assert len(fv.speaks) == 2 * n
    assert ("v1", "m", speakable_text(_long(60), 10 ** 9)) in d._cache


def test_over_six_thousand_chars_gets_closing_sentence():
    fv = FakeVoice()
    VoiceDesk(fv, "v", "m").speak(_long(400))
    joined = " ".join(fv.speaks)
    assert joined.endswith("El resto está en la pantalla.") and len(joined) <= 6000
    assert all(len(c) <= 900 for c in fv.speaks)


def test_short_text_is_a_single_call_without_closing():
    fv = FakeVoice()
    VoiceDesk(fv, "v", "m").speak("Hola mundo.")
    assert fv.speaks == ["Hola mundo."]


def test_any_chunk_failure_fails_the_request():
    class V(FakeVoice):
        def speak(self, text):
            if "numero 30 " in text:
                raise VoiceError("down")
            return PCM
    _, cl = client(voice=VoiceDesk(V(), "v", "m"))
    assert cl.post("/api/v1/voice/speak", json={"text": _long(100)}).status_code == 502


# --- ASR language guard -----------------------------------------------------------------------------------------

class SeqVoice(FakeVoice):
    def __init__(self, *texts):
        super().__init__()
        self.texts, self.calls = list(texts), 0

    def transcribe(self, audio, mime, language="es"):
        self.calls += 1
        return self.texts[min(self.calls, len(self.texts)) - 1]


PT = "O que acontece com os bagels aí?"


def test_portuguese_result_is_retried_until_spanish():
    v = SeqVoice(PT, "¿Qué pasa con los bagels hoy?")
    assert VoiceDesk(v, "v", "m").transcribe_checked(b"a", "audio/webm") == ("¿Qué pasa con los bagels hoy?", False)
    assert v.calls == 2


def test_all_portuguese_sets_the_suspect_flag_after_three_attempts():
    v = SeqVoice(PT, "Você não sabe", "Amanhã devo pedir")
    text, suspect = VoiceDesk(v, "v", "m").transcribe_checked(b"a", "audio/webm")
    assert v.calls == 3 and text == "Amanhã devo pedir" and suspect is True


def test_normal_spanish_is_not_retried():
    v = SeqVoice("¿Cuánto vendí ayer?")
    assert VoiceDesk(v, "v", "m").transcribe_checked(b"a", "audio/webm") == ("¿Cuánto vendí ayer?", False)
    assert v.calls == 1


def test_non_spanish_language_is_never_checked():
    v = SeqVoice(PT)
    assert VoiceDesk(v, "v", "m").transcribe_checked(b"a", "audio/webm", "pt") == (PT, False)
    assert v.calls == 1


@pytest.mark.parametrize("text,foreign", [
    ("Che passa con lo speck oggi?", True), ("O que acontece com os bagels hoje?", True),
    ("What should I order today?", True), ("¿Cuánto vendí ayer?", False),
    ("Cuántas donas glaseadas debo pedir para mañana", False), ("Qué pasa con los bagels hoy", False),
    ("Sí", False), ("Bagels", False), ("Donas glaseadas", False)])
def test_language_guard_flags_any_non_spanish_transcript(text, foreign):
    from glazed_backend.application.voice import looks_foreign
    assert looks_foreign(text) is foreign


# --- wiring ---------------------------------------------------------------------------------------------------

def test_voice_wiring_uses_its_own_namespace_and_the_openai_defaults():
    """The deployment seam: voice reads GLAZED_VOICE_API_KEY and never the OpenAI-compatible name the LLM service
    carries, and an empty key leaves every voice route answering 503 instead of half-working."""
    from glazed_backend.adapters.driving.app import build_voice

    off = build_voice({})
    assert (off.enabled, off.service) == (False, None)
    assert off.config() == {"enabled": False, "stt": False, "tts": False, "voice_id": DEFAULT_VOICE, "max_seconds": 60}

    on = build_voice({"GLAZED_VOICE_API_KEY": "k"})
    assert on.enabled is True and on.config()["enabled"] is True and on.config()["voice_id"] == DEFAULT_VOICE
    assert on.service.base_url == "https://api.openai.com"
    assert on.service.stt_model == DEFAULT_STT_MODEL == "gpt-transcribe"
    assert on.service.tts_model == DEFAULT_TTS_MODEL == "gpt-realtime-2.1-mini"
    assert on.service.realtime_url() == "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini"

    custom = build_voice({"GLAZED_VOICE_API_KEY": "k", "GLAZED_VOICE_API_BASE": "https://proxy.example/v1x",
                          "GLAZED_STT_MODEL": "stt-x", "GLAZED_TTS_MODEL": "tts-x", "GLAZED_TTS_VOICE": "cedar"})
    assert (custom.service.stt_model, custom.service.tts_model, custom.voice_id) == ("stt-x", "tts-x", "cedar")
    assert custom.service.base_url == "https://proxy.example/v1x"

    # the LLM credential's variable name must never switch voice on: it belongs to Command Code on the core service.
    assert build_voice({"OPENAI_API_KEY": "command-code-key"}).enabled is False
    assert build_voice({"GLAZED_VOICE_API_KEY": "k", "GLAZED_VOICE": "off"}).enabled is False
    assert build_voice({"GLAZED_VOICE_API_KEY": "k", "GLAZED_VOICE": "false"}).enabled is False
