"""VoiceService: the GPT-Live realtime session behind the copilot chat.

The browser speaks and listens over WebRTC; the server only exchanges the browser's SDP offer for GPT-Live's SDP
answer with its project key. Keys stay on the server: the browser only ever talks to our /api/v1/voice routes."""
from __future__ import annotations

from typing import Protocol


class VoiceError(RuntimeError):
    """The provider failed or answered something unusable (maps to 502)."""


class VoiceUnavailable(VoiceError):
    """Voice is not configured, or the provider account cannot serve it right now: quota, auth, rate limit (maps to 503)."""


class VoiceService(Protocol):
    def connect(self, sdp: str, context: str | None = None) -> str:
        """Start a GPT-Live session from the browser's SDP offer and return the SDP answer.

        `context` is what the manager asked before (optional): with `delegation: {"type": "client"}` our application
        keeps the conversation, so it travels as part of the session instruction, never as provider state."""
        ...
