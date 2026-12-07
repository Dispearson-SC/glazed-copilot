"""VoiceService over OpenAI: `gpt-transcribe` for speech to text and `gpt-realtime-2.1-mini` for text to speech.

STT is one REST multipart upload (`POST /v1/audio/transcriptions`). TTS is the Realtime API over a WebSocket, used turn
by turn: ONE short-lived connection per synthesis, one `session.update`, one `conversation.item.create` and one
`response.create`, then the `response.output_audio.delta` chunks until `response.done`. It is not a conversation: the
socket is closed as soon as the response ends.

The model reads the text aloud; a guard compares the model's own transcript of what it said with the input text and
refuses to serve audio that changed a number. The key is never logged or put in any message, log or exception."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Callable

import httpx

from ...ports.voice import VoiceError, VoiceUnavailable

BASE = "https://api.openai.com"  # GLAZED_VOICE_API_BASE default
TRANSCRIPTIONS_PATH = "/v1/audio/transcriptions"
REALTIME_PATH = "/v1/realtime"
DEFAULT_STT_MODEL = "gpt-transcribe"
DEFAULT_TTS_MODEL = "gpt-realtime-2.1-mini"
DEFAULT_VOICE = "marin"
SAMPLE_RATE = 24000  # session.audio.output.format {"type": "audio/pcm", "rate": 24000}: mono 16-bit LE

TTS_INSTRUCTIONS = (
    "Eres un lector de texto a voz. Lee en voz alta, en español, exactamente el mensaje del usuario, palabra por "
    "palabra, tal como está escrito. No añadas, quites, traduzcas, resumas ni parafrasees nada. No respondas al "
    "mensaje ni comentes su contenido: solo léelo."
)

# Formats the provider documents: flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav, webm. Browsers send webm/opus or mp4/aac.
# The upload needs an extension-bearing filename for the provider to identify the format.
_EXT = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/aac": "aac",
        "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav",
        "audio/flac": "flac", "audio/x-flac": "flac"}

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# A space (also non-breaking) between digits groups thousands: `1 000` and `1\u00a0000` are `1000`.
_DIGIT_SPACE = re.compile(r"(?<=\d)[\s\u00a0\u202f](?=\d{3}(?!\d))")
# Error codes/types the provider reports for an account problem instead of a request problem (503, not 502).
_ACCOUNT_ERRORS = frozenset({"insufficient_quota", "invalid_api_key", "rate_limit_exceeded", "billing_hard_limit_reached",
                             "account_deactivated", "usage_not_included"})


def _normalize_number(raw: str) -> str:
    """One canonical spelling so `1000`, `1.000`, `1,000` and `1 000` compare equal, and so do `8.0` and `8,0`.

    A last separator followed by exactly three digits is a thousands separator (`1,234,567`, `2.500`); any other
    separator is a decimal mark, and trailing zeros of the decimal part are dropped (`8.00` -> `8`). The one ambiguity
    (`2.500` as "dos mil quinientos" or "dos coma cinco") is resolved the same way on both sides of the comparison."""
    parts = re.split(r"[.,]", raw)
    if len(parts) == 1:
        return parts[0]
    whole, tail = "".join(parts[:-1]), parts[-1]
    if len(tail) == 3:  # thousands separator
        return whole + tail
    frac = tail.rstrip("0")
    return f"{whole}.{frac}" if frac else whole


def numbers_in(text: str) -> set[str]:
    """Every number of `text` in canonical form: `$1,234.50`, `2,5 kg`, `1 000` and `1000` give
    {"1234.5", "2.5", "1000"}. Spaces (also non-breaking) between digit groups count as thousands separators."""
    joined = _DIGIT_SPACE.sub("", text or "")
    return {_normalize_number(m.group(0)) for m in _NUMBER.finditer(joined)}


def check_numbers(said: str, transcript: str) -> None:
    """Refuse audio whose own transcript dropped or altered a number of the input.

    The guard is deliberately strict: a number read aloud as words ("mil") does not match its digits, so the audio is
    never served. Serving a wrong figure is worse than asking the manager to read the screen, and the instructions tell
    the model to read the text verbatim, so a mismatch also means the audio is not what we asked for."""
    missing = numbers_in(said) - numbers_in(transcript)
    if missing:
        raise VoiceError("voice provider changed a number while reading")


class OpenAIVoice:
    """The adapter. `client=` injects an httpx.Client (STT) and `connect=` injects the WebSocket factory (TTS), so
    tests never touch the network."""

    def __init__(self, api_key: str, base_url: str = BASE, stt_model: str = DEFAULT_STT_MODEL,
                 tts_model: str = DEFAULT_TTS_MODEL, voice_id: str = DEFAULT_VOICE, client: Any = None,
                 connect: Callable[..., Any] | None = None, stt_timeout: float = 30.0, tts_timeout: float = 120.0,
                 connect_timeout: float = 15.0, instructions: str = TTS_INSTRUCTIONS, sample_rate: int = SAMPLE_RATE) -> None:
        self._key, self.base_url, self.stt_model, self.tts_model = api_key, base_url.rstrip("/"), stt_model, tts_model
        self.voice_id, self.instructions, self.sample_rate = voice_id, instructions, sample_rate
        self._client = client
        self._connect = connect
        self._stt_timeout, self._tts_timeout, self._connect_timeout = stt_timeout, tts_timeout, connect_timeout

    # --- transport seams ---------------------------------------------------------------------------------------

    def _http(self) -> Any:
        if self._client is None:
            self._client = httpx.Client()
        return self._client

    def _socket_factory(self) -> Callable[..., Any]:
        if self._connect is not None:
            return self._connect
        from websockets.sync.client import connect  # imported lazily: the package is only needed when TTS runs
        self._connect = connect
        return connect

    def realtime_url(self) -> str:
        """`wss://api.openai.com/v1/realtime?model=<model>`, derived from the HTTP base by swapping the scheme."""
        base = self.base_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://"):]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://"):]
        return f"{base}{REALTIME_PATH}?model={self.tts_model}"

    # --- speech to text ----------------------------------------------------------------------------------------

    def transcribe(self, audio: bytes, mime: str, language: str = "es") -> str:
        base = (mime or "").split(";")[0].strip().lower()
        name = f"audio.{_EXT.get(base, 'webm')}"  # the provider identifies the format by the extension
        data = {"model": self.stt_model, "response_format": "json"}
        if language:
            data["language"] = language
        try:
            r = self._http().post(f"{self.base_url}{TRANSCRIPTIONS_PATH}", timeout=self._stt_timeout,
                                  headers={"Authorization": f"Bearer {self._key}"}, data=data,
                                  files={"file": (name, audio, base or "application/octet-stream")})
        except httpx.TimeoutException:
            raise VoiceError("voice provider timed out") from None
        except httpx.HTTPError as e:
            raise VoiceError(f"voice provider unreachable ({type(e).__name__})") from None
        if r.status_code in (401, 402, 403, 429):
            raise VoiceUnavailable(f"voice provider refused the request (HTTP {r.status_code})")
        if r.status_code >= 400:
            raise VoiceError(f"voice provider error (HTTP {r.status_code})")
        try:
            text = r.json()["text"]
        except (ValueError, KeyError, TypeError):
            raise VoiceError("voice provider returned an unusable transcription") from None
        if not isinstance(text, str):
            raise VoiceError("voice provider returned an unusable transcription")
        return text

    # --- text to speech ----------------------------------------------------------------------------------------

    def session_update(self) -> dict[str, Any]:
        """The one place the session config is built: exactly one output modality, PCM 24 kHz and the voice."""
        return {"type": "session.update",
                "session": {"type": "realtime", "output_modalities": ["audio"],
                            "instructions": self.instructions,
                            "audio": {"output": {"format": {"type": "audio/pcm", "rate": self.sample_rate},
                                                 "voice": self.voice_id}}}}

    def item_create(self, text: str) -> dict[str, Any]:
        return {"type": "conversation.item.create",
                "item": {"type": "message", "role": "user",
                         "content": [{"type": "input_text", "text": text}]}}

    def speak(self, text: str) -> bytes:
        """Raw PCM (mono, 16-bit little-endian, 24 kHz) of `text`, from one short-lived Realtime connection."""
        url = self.realtime_url()
        try:
            socket = self._socket_factory()(url, additional_headers={"Authorization": f"Bearer {self._key}"},
                                            open_timeout=self._connect_timeout, close_timeout=5,
                                            max_size=None)
        except Exception as e:  # noqa: BLE001 - handshake rejection, DNS, TLS: never leak the key
            raise self._handshake_error(e) from None
        try:
            return self._synthesize(socket, text)
        except VoiceError:
            raise
        except TimeoutError:
            raise VoiceError("voice provider timed out") from None
        except Exception as e:  # noqa: BLE001 - any transport failure is a 502, never the key
            raise VoiceError(f"voice provider unreachable ({type(e).__name__})") from None
        finally:
            try:
                socket.close()
            except Exception:  # noqa: BLE001 - the audio (or the error) is already decided
                pass

    def _handshake_error(self, e: Exception) -> VoiceError:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (401, 402, 403, 429):
            return VoiceUnavailable(f"voice provider refused the request (HTTP {status})")
        if status is not None and status >= 400:
            return VoiceError(f"voice provider error (HTTP {status})")
        if type(e).__name__ == "TimeoutError":
            return VoiceError("voice provider timed out")
        return VoiceError(f"voice provider unreachable ({type(e).__name__})")

    def _synthesize(self, socket: Any, text: str) -> bytes:
        deadline = time.monotonic() + self._tts_timeout
        for event in (self.session_update(), self.item_create(text), {"type": "response.create"}):
            socket.send(json.dumps(event))
        pcm, transcript, done = bytearray(), [], False
        while not done:
            left = deadline - time.monotonic()
            if left <= 0:
                raise VoiceError("voice provider timed out")
            event = json.loads(socket.recv(timeout=left))
            kind = event.get("type")
            if kind == "response.output_audio.delta":
                try:
                    pcm += base64.b64decode(event.get("delta") or "")
                except (ValueError, TypeError):
                    raise VoiceError("voice provider returned unusable audio") from None
            elif kind == "response.output_audio_transcript.delta":
                transcript.append(str(event.get("delta") or ""))
            elif kind == "response.output_audio_transcript.done":
                transcript = [str(event.get("transcript") or "")]
            elif kind == "error":
                raise self._event_error(event.get("error") or {})
            elif kind == "response.done":
                status = ((event.get("response") or {}).get("status") or "").lower()
                if status != "completed":
                    raise VoiceError(f"voice provider did not finish the audio (response {status or 'unknown'})")
                done = True
        if not pcm:
            raise VoiceError("voice provider returned unusable audio")
        check_numbers(text, "".join(transcript))
        return bytes(pcm)

    def _event_error(self, error: dict[str, Any]) -> VoiceError:
        """An `error` event is a typed failure: an account problem (auth, quota, rate limit) is 503, anything else 502.
        The provider's message is replaced by its code so the key can never travel with it."""
        code = str(error.get("code") or error.get("type") or "unknown")
        text = f"voice provider error ({code})"
        return VoiceUnavailable(text) if code in _ACCOUNT_ERRORS else VoiceError(text)
