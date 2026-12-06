"""VoiceService over OpenAI GPT-Live (`gpt-live-1.1`): the server exchanges the browser's SDP offer for GPT-Live's SDP
answer with the project key, which never leaves the server and never appears in a message, a log or an exception.

Client delegation (`delegation: {"type": "client"}`) keeps the reasoning on our side: GPT-Live speaks, and every
`session.delegation.created` is answered by the backend through `POST /api/v1/voice/delegate`."""
from __future__ import annotations

from typing import Any

import httpx

from ...ports.voice import VoiceError, VoiceUnavailable

BASE = "https://api.openai.com"  # GLAZED_LIVE_API_BASE default; the key is GLAZED_LIVE_API_KEY
SESSIONS_PATH = "/v1/live/sessions"
DEFAULT_MODEL = "gpt-live-1.1"
DEFAULT_INSTRUCTIONS = (
    "Eres el copiloto de voz de una cadena de cafeterías y donas. Hablas español, con frases cortas y claras, como "
    "quien conversa en la tienda. Nunca inventes una cifra: no des números, ventas, costos ni cantidades de memoria. "
    "Para cualquier dato, cálculo o recomendación, pide al backend que lo calcule y espera su respuesta antes de "
    "continuar. No repitas la pregunta del gerente ni leas formato de tabla."
)
MAX_CONTEXT_CHARS = 1200  # what we keep from the previous conversation, in the instruction


class LiveVoiceSession:
    """The GPT-Live session adapter. `client=` injects an httpx.Client (tests use a MockTransport: no network)."""

    def __init__(self, api_key: str, base_url: str = BASE, model: str = DEFAULT_MODEL,
                 instructions: str = DEFAULT_INSTRUCTIONS, client: Any = None, timeout: float = 20.0) -> None:
        self._key, self.base_url, self.model = api_key, base_url.rstrip("/"), model
        self.instructions = (instructions or "").strip() or DEFAULT_INSTRUCTIONS
        self._client = client or httpx.Client()
        self._timeout = timeout

    def session_config(self, context: str | None = None) -> dict[str, Any]:
        """The one place the session config is built: model, client delegation and the Spanish instruction."""
        instructions = self.instructions
        extra = (context or "").strip()
        if extra:
            instructions = f"{instructions}\nContexto de la conversación de voz:\n{extra[-MAX_CONTEXT_CHARS:]}"
        return {"model": self.model, "instructions": instructions, "delegation": {"type": "client"}}

    def connect(self, sdp: str, context: str | None = None) -> str:
        """Start the session with the browser's SDP offer and return the SDP answer (the HTTP request starts it:
        no `session.start` is sent on the data channel)."""
        body = {"session": self.session_config(context), "transport": {"type": "webrtc", "sdp": sdp}}
        try:
            r = self._client.post(f"{self.base_url}{SESSIONS_PATH}", json=body, timeout=self._timeout,
                                  headers={"Authorization": f"Bearer {self._key}"})
        except httpx.TimeoutException:
            raise VoiceError("voice provider timed out") from None
        except httpx.HTTPError as e:
            raise VoiceError(f"voice provider unreachable ({type(e).__name__})") from None
        if r.status_code in (401, 402, 403, 429):
            raise VoiceUnavailable(f"voice provider refused the request (HTTP {r.status_code})")
        if r.status_code >= 400:
            raise VoiceError(f"voice provider error (HTTP {r.status_code})")
        answer = r.text or ""  # the SDP answer goes back byte for byte: the browser may not care, we do
        if not answer.strip():
            raise VoiceError("voice provider returned an empty session answer")
        return answer
