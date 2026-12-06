"""Voice routes /api/v1/voice/*: the GPT-Live realtime session and its delegation bridge. Same auth guard as the
public API.

A plain browser can use them: the offer goes out as `application/sdp` (or as `{"sdp": ...}` in JSON) and the answer
comes back as `application/sdp`; the delegation answer is plain JSON text, ready for `session.commentary.append`."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from ...application.voice import LiveDelegation
from ...domain import DomainError
from ...ports.voice import VoiceError, VoiceUnavailable
from .auth_api import AuthGuard

SDP_MEDIA = "application/sdp"
_DEFAULT_CONFIG = {"enabled": False, "mode": "live", "model": "", "max_seconds": 60}


class TranscriptTurn(BaseModel):
    role: str = "user"  # user | assistant
    text: str = ""


class DelegateBody(BaseModel):
    """What GPT-Live sends with `session.delegation.created`: the id to answer, the conversation so far, and the ask.

    `case_id` is optional: a voice session has no case of its own, so without it the latest live case is answered on."""
    delegation_id: str
    transcript: list[TranscriptTurn] = []
    text: str = ""
    case_id: str | None = None


def _json_body(raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "the request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "the request body must be a JSON object with an sdp field")
    return body


async def _offer(request: Request) -> tuple[str, str | None]:
    """(sdp offer, conversation context) from a raw `application/sdp` / `text/plain` body or from a JSON body
    `{"sdp": ..., "context": ...}`. A JSON body is always parsed: its sdp must be a string."""
    raw = await request.body()
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype == SDP_MEDIA or ctype == "text/plain" or (ctype == "" and raw[:1] != b"{"):
        return raw.decode("utf-8", "replace"), None
    body = _json_body(raw)
    offer = body.get("sdp", "")
    if not isinstance(offer, str):
        raise HTTPException(400, "the sdp field must be a string")
    context = body.get("context")
    return offer, (context if isinstance(context, str) else None)


def build_voice_router(c: Any, guard: AuthGuard) -> APIRouter:
    r = APIRouter(prefix="/api/v1/voice", dependencies=[Depends(guard)])

    def desk() -> Any:
        v = c.voice
        if v is None or not v.enabled:
            raise HTTPException(503, "voice is not configured")
        return v

    def provider(call):
        try:
            return call()
        except VoiceUnavailable as e:
            raise HTTPException(503, str(e)) from None
        except VoiceError as e:
            raise HTTPException(502, str(e)) from None

    @r.get("/config")
    def config() -> dict[str, Any]:
        v = c.voice
        return v.config() if v is not None else dict(_DEFAULT_CONFIG)

    @r.post("/session")
    async def session(request: Request) -> Response:
        """Exchange the browser's SDP offer for GPT-Live's SDP answer. The HTTP request starts the session: the data
        channel must never receive `session.start`."""
        v = desk()
        offer, context = await _offer(request)
        from starlette.concurrency import run_in_threadpool
        try:
            answer = await run_in_threadpool(provider, lambda: v.session(offer, context))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return Response(content=answer, media_type=SDP_MEDIA, headers={"Cache-Control": "no-store"})

    @r.post("/delegate")
    async def delegate(b: DelegateBody) -> dict[str, Any]:
        """One copilot turn for `session.delegation.created`, as plain text for `session.commentary.append`."""
        desk()  # the bridge is part of the voice feature: without voice configured these routes answer 503
        from starlette.concurrency import run_in_threadpool
        try:
            return await run_in_threadpool(LiveDelegation(c.copilot).execute, b.delegation_id,
                                           [t.model_dump() for t in b.transcript], b.text, b.case_id)
        except (ValueError, DomainError) as e:
            raise HTTPException(400, str(e)) from None

    return r
