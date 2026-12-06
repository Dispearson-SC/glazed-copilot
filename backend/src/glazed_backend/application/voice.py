"""Voice use cases: the GPT-Live session the browser negotiates, the delegation bridge and the configuration the UI
reads.

The browser speaks and listens over WebRTC (GPT-Live `gpt-live-1.1`); reasoning is delegated to this backend
(`delegation: {"type": "client"}`), so nothing here synthesizes or transcribes audio."""
from __future__ import annotations

import re
import time
from typing import Any

from ..domain import DomainError

MAX_SDP_BYTES = 64 * 1024  # a browser offer is a few KB; anything near this is not an SDP
MAX_CONTEXT_CHARS = 1200  # previous conversation handed to the session, as part of its instruction
MAX_SECONDS = 60
MAX_SPOKEN_CHARS = 2000  # ~500 tokens: the provider's per-append limit, and about 40 seconds of speech
DELEGATION_FAILED = "No pude obtener el dato en este momento. ¿Te lo digo de nuevo en un momento?"
ROLES = ("user", "assistant")
MAX_TRANSCRIPT_CHARS = 2000  # per transcript turn, when the spoken text is folded into the copilot message

_FENCE = re.compile(r"```.*?```", re.S)
_INLINE = re.compile(r"`([^`]*)`")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1")
_LINE_PREFIX = re.compile(r"^\s{0,3}(?:#{1,6}\s+|>\s?|[-*+•]\s+|\d+[.)]\s+)")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_END = ".!?…"


class VoiceDesk:
    """Wraps a VoiceService: input checks, the public configuration and the delegation context. `service=None` means
    voice is not configured, so every session request answers 503."""

    def __init__(self, service: Any, model: str, enabled: bool = True, max_context_chars: int = MAX_CONTEXT_CHARS) -> None:
        self.service, self.model = service, model
        self.enabled = bool(enabled and service is not None)
        self.max_context_chars = max_context_chars

    def config(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "mode": "live", "model": self.model, "max_seconds": MAX_SECONDS}

    def clip_context(self, context: str | None) -> str | None:
        """The previous conversation, trimmed from the front: the most recent turns matter more."""
        text = (context or "").strip()
        return text[-self.max_context_chars:] if text else None

    def session(self, sdp: str, context: str | None = None) -> str:
        """Validate the browser's SDP offer and return the GPT-Live SDP answer (empty or oversized offers are a 400)."""
        offer = (sdp or "").strip()
        if not offer:
            raise ValueError("the SDP offer is empty")
        if len(offer) > MAX_SDP_BYTES:
            raise ValueError(f"the SDP offer is too big (max {MAX_SDP_BYTES // 1024} KB)")
        return self.service.connect(offer, self.clip_context(context))


def plain_text(markdown: str, limit: int = MAX_SPOKEN_CHARS) -> str:
    """The model's reply as one plain paragraph: GPT-Live reads `content` aloud, so markdown would be pronounced."""
    text = _FENCE.sub(" ", markdown or "")
    lines: list[str] = []
    for raw in text.splitlines():
        if not raw.strip() or _TABLE_SEP.match(raw):
            continue
        line = raw
        if line.count("|") >= 2:  # a table row reads as a list of cells
            line = ", ".join(c.strip() for c in line.strip().strip("|").split("|") if c.strip())
        line = _LINE_PREFIX.sub("", line)
        line = _IMAGE.sub(r"\1", line)
        line = _LINK.sub(r"\1", line)
        line = _URL.sub("", line)
        line = _INLINE.sub(r"\1", line)
        for _ in range(2):  # nested emphasis such as **bold _and_ italic_**
            line = _EMPHASIS.sub(r"\2", line)
        line = line.strip()
        if line:
            lines.append(line if line[-1] in _END else line + ".")
    out = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if len(out) <= limit:
        return out
    head = out[:limit]
    cut = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
    return head[:cut + 1] if cut >= limit * 0.4 else head.rstrip(" ,;:") + "."


def delegation_prompt(transcript: list[dict[str, Any]], text: str) -> str:
    """One copilot message from a delegation: the spoken conversation so far, then what is asked now."""
    lines = []
    for turn in transcript or []:
        said = str(turn.get("text") or "").strip()
        if not said:
            continue
        role = turn.get("role") if turn.get("role") in ROLES else "user"
        lines.append(f"{'Gerente' if role == 'user' else 'Copiloto'}: {said[:MAX_TRANSCRIPT_CHARS]}")
    ask = (text or "").strip()
    if not ask:
        ask = "Responde a lo último que dije."
    if not lines:
        return ask
    return "\n".join([*lines, f"Gerente: {ask}",
                      "Responde en español, en una o dos frases cortas y sin markdown."])


class CopilotTurn:
    """One copilot turn, the same seam the text chat uses: `AskAgent` sends the message to Agent-Core through the
    case's conversation and `GetTurn` returns the normalized, sanitized reply. A failed or late turn is reported as
    such: the voice bridge answers with `DELEGATION_FAILED` instead of inventing an answer."""

    def __init__(self, cases: Any, core: Any, tracker: Any = None, clock: Any = None, turns: Any = None,
                 timeout_s: float = 600.0, grace_s: float = 120.0, poll_s: float = 0.2) -> None:
        self.cases, self.core, self.tracker, self.clock, self.turns = cases, core, tracker, clock, turns
        self.timeout_s, self.grace_s, self.poll_s = timeout_s, grace_s, poll_s

    def ask(self, text: str, case_id: str) -> str:
        """The copilot's answer to `text` on `case_id`, as plain text; `""` when the turn did not finish. The case is
        required and never guessed: the caller names it (and authorizes it) so a voice turn is never answered on
        another store's case."""
        from . import AskAgent, GetTurn, _case
        _case(self.cases, case_id)  # 404s before a turn is started for an unknown case
        turn_id = AskAgent(self.cases, self.core, self.tracker, self.clock, self.turns).execute(case_id, text, voice=True)
        getter = GetTurn(self.cases, self.core, self.tracker, self.clock, self.timeout_s, self.grace_s, self.turns)
        deadline = time.monotonic() + self.timeout_s
        while True:
            out = getter.execute(case_id, turn_id)
            if out.get("status") == "done":
                reply = out.get("reply")
                return reply if isinstance(reply, str) else ""
            if out.get("status") == "failed" or time.monotonic() >= deadline:
                return ""
            time.sleep(self.poll_s)


class LiveDelegation:
    """Answers one `session.delegation.created`: runs a copilot turn and returns the spoken-friendly text the browser
    appends with `session.commentary.append`."""

    def __init__(self, copilot: Any, limit: int = MAX_SPOKEN_CHARS) -> None:
        self.copilot, self.limit = copilot, limit

    def execute(self, delegation_id: str, transcript: list[dict[str, Any]], text: str,
                case_id: str) -> dict[str, Any]:
        delegation_id = (delegation_id or "").strip()
        if not delegation_id:
            raise ValueError("delegation_id is required")
        if not (case_id or "").strip():
            raise ValueError("case_id is required")
        answer = ""
        try:
            answer = self.copilot.ask(delegation_prompt(transcript, text), case_id)
        except DomainError:  # an unknown/forbidden case is a request error, not a turn that failed
            raise
        except Exception:  # noqa: BLE001 - the voice bridge must answer: the session is waiting for a comment
            answer = ""
        return {"delegation_id": delegation_id, "content": plain_text(answer, self.limit) or DELEGATION_FAILED}