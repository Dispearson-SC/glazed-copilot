import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../ApiContext";
import { ApiError, type VoiceTurn } from "../api";
import type { VoiceConfigState } from "./useVoiceConfig";

export type LiveVoiceState = "idle" | "connecting" | "live" | "error";

/** The channel GPT-Live requires: created before the offer, and the only place its events arrive. */
export const EVENTS_CHANNEL = "oai-events";

export const MSG_PERMISSION = "Permite el micrófono para hablar con el copiloto";
export const MSG_NO_MIC = "No se encontró un micrófono";
export const MSG_SECURE = "El micrófono solo funciona con HTTPS o localhost";
export const MSG_UNAVAILABLE = "La voz no está disponible en este momento";
export const MSG_SESSION = "No se pudo iniciar la conversación de voz";
export const MSG_NO_CASE = "Abre un caso para hablar con el copiloto.";
export const MSG_DELEGATE = "No se pudo obtener la respuesta del copiloto";

/** Appended to the session when a delegation cannot be answered, so GPT-Live does not stay silent. */
const FALLBACK_REPLY = "No pude consultar el dato en este momento.";

/** Turns sent back with every delegation: with client delegation the browser owns the conversation. */
const MAX_CONTEXT_TURNS = 8;
const ICE_TIMEOUT_MS = 3000;
/** The HTTP request starts the session; GPT-Live then announces it on the data channel. */
const SESSION_READY_MS = 20000;

interface WireEvent {
  type?: string;
  delta?: string;
  delegation?: { id?: string };
}

let eventSeq = 0;
const nextEventId = (): string => `evt-${Date.now()}-${++eventSeq}`;

const isDenied = (e: unknown): boolean =>
  e instanceof Error && (e.name === "NotAllowedError" || e.name === "PermissionDeniedError" || e.name === "SecurityError");

interface Opts {
  config: VoiceConfigState;
  /** The live case on screen: every delegation answers on it, so the backend can check the manager may read it. */
  caseId?: string;
  /** The conversation the app already had, handed to the session once (the app owns the context, not the provider). */
  context?: string;
}

/**
 * GPT-Live realtime voice: the browser captures the mic, negotiates the WebRTC session (offer via
 * POST /voice/session) and answers each `session.delegation.created` through POST /voice/delegate. Our app keeps the
 * transcript, because delegation is `client`.
 */
export function useLiveVoice({ config: cfg, caseId, context }: Opts) {
  const api = useApi();
  const [state, setStateRaw] = useState<LiveVoiceState>("idle");
  const [error, setError] = useState<string | null>(null);
  /** What the manager sees: the turns spoken so far, including the one being spoken now. */
  const [turns, setTurns] = useState<VoiceTurn[]>([]);
  const stateRef = useRef<LiveVoiceState>("idle");
  const cfgRef = useRef(cfg);
  cfgRef.current = cfg;
  const cb = useRef({ caseId, context });
  cb.current = { caseId, context };

  const r = useRef({
    /** Bumped on every start and on every stop: a late callback of the previous session must do nothing. */
    token: 0,
    pc: null as RTCPeerConnection | null,
    dc: null as RTCDataChannel | null,
    stream: null as MediaStream | null,
    timers: new Set<ReturnType<typeof setTimeout>>(),
    /** Finalized turns; the two buffers below hold the exchange in progress. */
    turns: [] as VoiceTurn[],
    user: "",
    assistant: "",
  });

  const setState = useCallback((next: LiveVoiceState) => {
    stateRef.current = next;
    setStateRaw(next);
  }, []);

  /** Finalized turns plus the exchange in progress, in speaking order. */
  const fold = (): VoiceTurn[] => {
    const s = r.current;
    const out = [...s.turns];
    if (s.user.trim()) out.push({ role: "user", text: s.user.trim() });
    if (s.assistant.trim()) out.push({ role: "assistant", text: s.assistant.trim() });
    return out;
  };
  const publish = () => setTurns(fold());

  /** Drops the peer connection, the data channel, the mic tracks and every timer. Safe to call twice. */
  const release = useCallback(() => {
    const s = r.current;
    s.token++;
    s.timers.forEach((t) => clearTimeout(t));
    s.timers.clear();
    const dc = s.dc;
    if (dc) {
      dc.onmessage = null;
      dc.onclose = null;
      try {
        dc.close();
      } catch {
        /* already closed */
      }
    }
    s.dc = null;
    const pc = s.pc;
    if (pc) {
      try {
        pc.close();
      } catch {
        /* already closed */
      }
    }
    s.pc = null;
    s.stream?.getTracks().forEach((t) => t.stop());
    s.stream = null;
  }, []);

  const shutdown = useCallback(
    (next: LiveVoiceState, message: string | null) => {
      release();
      setState(next);
      setError(message);
    },
    [release, setState],
  );

  const stop = useCallback(() => shutdown("idle", null), [shutdown]);

  /** A timer that release() clears, so a stopped session never fires one. */
  const later = (ms: number, fn: () => void) => {
    const s = r.current;
    const id = setTimeout(() => {
      s.timers.delete(id);
      fn();
    }, ms);
    s.timers.add(id);
    return id;
  };

  const fail = (token: number, message: string) => {
    if (r.current.token === token) shutdown("error", message);
  };

  /** Sends one event to GPT-Live; false while the channel is not open (the session is not live yet). */
  const sendEvent = (event: Record<string, unknown>): boolean => {
    const dc = r.current.dc;
    if (!dc || dc.readyState !== "open") return false;
    try {
      dc.send(JSON.stringify(event));
      return true;
    } catch {
      return false;
    }
  };

  /** Answers one delegation: the copilot turn comes from the backend and is appended as commentary. */
  const answer = async (token: number, delegationId: string) => {
    const s = r.current;
    s.turns = fold();
    s.user = "";
    s.assistant = "";
    setTurns(s.turns);
    const transcript = s.turns.slice(-MAX_CONTEXT_TURNS);
    const ask = [...transcript].reverse().find((t) => t.role === "user")?.text ?? "";
    const append = (content: string) =>
      sendEvent({
        type: "session.commentary.append",
        event_id: nextEventId(),
        delegation_id: delegationId,
        content,
      });
    const caseId = cb.current.caseId;
    if (!caseId) {
      // start() never opens a session without a case; answering anyway would be a delegation the backend refuses.
      append(FALLBACK_REPLY);
      return;
    }
    try {
      const res = await api.delegateVoice({
        delegation_id: delegationId,
        transcript,
        text: ask,
        case_id: caseId,
      });
      if (r.current.token !== token) return;
      append((res.content ?? "").trim() || FALLBACK_REPLY);
    } catch {
      if (r.current.token !== token) return;
      setError(MSG_DELEGATE);
      append(FALLBACK_REPLY);
    }
  };

  const onEvent = (token: number, raw: unknown) => {
    if (r.current.token !== token) return;
    let ev: WireEvent;
    try {
      ev = JSON.parse(String(raw)) as WireEvent;
    } catch {
      return;
    }
    if (!ev || typeof ev.type !== "string") return;
    const s = r.current;
    const delta = typeof ev.delta === "string" ? ev.delta : "";
    switch (ev.type) {
      case "session.started":
        if (stateRef.current === "connecting") {
          setState("live");
          setError(null);
        }
        return;
      case "session.delegation.created": {
        const id = ev.delegation?.id;
        if (id) void answer(token, id);
        return;
      }
      case "session.input_transcript.delta":
        // A new ask after a spoken answer starts a new exchange.
        if (s.assistant.trim()) {
          s.turns = fold();
          s.user = "";
          s.assistant = "";
        }
        s.user += delta;
        publish();
        return;
      case "session.output_transcript.delta":
        s.assistant += delta;
        publish();
        return;
      default:
        return;
    }
  };

  /** Resolves when ICE gathering is done or the timeout expires: the offer must carry the candidates. */
  const waitForIce = (pc: RTCPeerConnection) =>
    new Promise<void>((resolve) => {
      if (pc.iceGatheringState === "complete") {
        resolve();
        return;
      }
      const s = r.current;
      const done = () => {
        clearTimeout(timer);
        s.timers.delete(timer);
        pc.removeEventListener("icegatheringstatechange", check);
        pc.removeEventListener("icecandidate", check);
        resolve();
      };
      const check = () => {
        if (pc.iceGatheringState === "complete") done();
      };
      const timer = later(ICE_TIMEOUT_MS, done);
      pc.addEventListener("icegatheringstatechange", check);
      pc.addEventListener("icecandidate", check);
    });

  const connect = async (token: number, stream: MediaStream) => {
    const s = r.current;
    if (s.token !== token) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    s.stream = stream;
    try {
      const pc = new RTCPeerConnection();
      s.pc = pc;
      // The channel exists before the offer: it is the session's only event transport.
      const dc = pc.createDataChannel(EVENTS_CHANNEL);
      s.dc = dc;
      dc.onmessage = (e: MessageEvent) => onEvent(token, e.data);
      dc.onclose = () => {
        // The provider closed the session: drop everything instead of pretending we are still live.
        if (r.current.token === token) shutdown("idle", null);
      };
      stream.getAudioTracks().forEach((t) => pc.addTrack(t, stream));
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await waitForIce(pc);
      if (s.token !== token) return;
      const answerSdp = await api.openVoiceSession(pc.localDescription?.sdp ?? offer.sdp ?? "", cb.current.context);
      if (s.token !== token) return;
      await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
      if (s.token !== token) return;
      // Still connecting: only `session.started` on the data channel makes the session live.
      later(SESSION_READY_MS, () => {
        if (s.token === token && stateRef.current === "connecting") shutdown("error", MSG_SESSION);
      });
    } catch (e) {
      if (s.token !== token) return;
      shutdown("error", e instanceof ApiError && e.status === 503 ? MSG_UNAVAILABLE : MSG_SESSION);
    }
  };

  const start = useCallback(() => {
    if (stateRef.current === "connecting" || stateRef.current === "live") return;
    if (cfgRef.current.unavailable) {
      shutdown("error", MSG_UNAVAILABLE);
      return;
    }
    if (!cb.current.caseId) {
      // A voice turn must name the case it answers on: without one the backend would have no store to check.
      shutdown("error", MSG_NO_CASE);
      return;
    }
    const gum = typeof navigator === "undefined" ? undefined : navigator.mediaDevices?.getUserMedia;
    if (typeof gum !== "function" || typeof RTCPeerConnection === "undefined") {
      shutdown("error", typeof window !== "undefined" && window.isSecureContext === false ? MSG_SECURE : MSG_NO_MIC);
      return;
    }
    release(); // a half-open previous attempt never leaks into this one
    const s = r.current;
    const token = s.token;
    s.turns = [];
    s.user = "";
    s.assistant = "";
    setTurns([]);
    setError(null);
    setState("connecting");
    let pending: Promise<MediaStream>;
    try {
      // Requested synchronously inside the tap: iOS only grants the mic from a user gesture.
      pending = navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      fail(token, isDenied(e) ? MSG_PERMISSION : MSG_NO_MIC);
      return;
    }
    void pending.then(
      (stream) => void connect(token, stream),
      (e: unknown) => fail(token, isDenied(e) ? MSG_PERMISSION : MSG_NO_MIC),
    );
  }, [release, setState, shutdown]);

  const toggle = useCallback(() => {
    if (stateRef.current === "connecting" || stateRef.current === "live") stop();
    else start();
  }, [start, stop]);

  useEffect(() => () => release(), [release]);

  return {
    /** idle: not started; connecting: mic on, negotiating; live: the session announced itself; error: see `error`. */
    state,
    /** Why the voice cannot be used, in the manager's words; null when there is nothing to report. */
    error,
    /** The conversation spoken so far, in order. */
    turns,
    /** The backend said it does not serve live voice, so the button explains itself before a tap. */
    unavailable: cfg.unavailable,
    start,
    stop,
    toggle,
  };
}
