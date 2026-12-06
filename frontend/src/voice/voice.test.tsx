import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { ApiProvider } from "../ApiContext";
import { ApiError, createApi, type Api, type VoiceDelegateBody } from "../api";
import AgentWindow from "../components/copilot/AgentWindow";
import { CopilotProvider } from "../state/copilotStore";
import { fakeApi } from "../test/helpers";
import type { VoiceConfig } from "../types";
import type { useChat } from "../useChat";
import { MSG_NO_CASE, MSG_NO_MIC, MSG_PERMISSION, MSG_UNAVAILABLE } from "./useLiveVoice";

const props = { caseId: "c1", items: [], pendingLine: "x", onApprove: () => {}, onReject: () => {} };
const cfg = (over: Partial<VoiceConfig> = {}): VoiceConfig => ({ enabled: true, mode: "live", model: "gpt-live-1.1", max_seconds: 60, ...over });

type Chat = ReturnType<typeof useChat>;
const chatOf = (over: Partial<Chat> = {}): Chat => ({
  messages: [], status: "idle", stillRunning: false, progress: [], proposals: [], decisionError: null,
  send: vi.fn(async () => {}), retry: vi.fn(async () => {}), decide: vi.fn(async () => {}), ...over,
}) as Chat;

// --- fakes -------------------------------------------------------------------------------------------------
/** The `oai-events` channel: the whole wire contract of the session travels through it. */
class FakeDataChannel {
  readyState = "connecting";
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onopen: (() => void) | null = null;
  sent: string[] = [];
  close = vi.fn(() => {
    this.readyState = "closed";
  });
  constructor(public label: string) {}
  send(data: string) {
    this.sent.push(data);
  }
  open() {
    this.readyState = "open";
    this.onopen?.();
  }
  emit(event: unknown) {
    this.onmessage?.({ data: JSON.stringify(event) });
  }
  events(): Array<Record<string, unknown>> {
    return this.sent.map((s) => JSON.parse(s) as Record<string, unknown>);
  }
}

/** ICE is already complete so the offer is sent at once: the suite stays fast and timer-free. */
class FakePeerConnection {
  static instances: FakePeerConnection[] = [];
  constructor() {
    FakePeerConnection.instances.push(this);
  }
  iceGatheringState = "complete";
  localDescription: { type: string; sdp: string } | null = null;
  remoteDescription: { type: string; sdp: string } | null = null;
  channels: FakeDataChannel[] = [];
  tracks: unknown[] = [];
  close = vi.fn();
  addEventListener = vi.fn();
  removeEventListener = vi.fn();
  createDataChannel(label: string) {
    const c = new FakeDataChannel(label);
    this.channels.push(c);
    return c;
  }
  addTrack(track: unknown) {
    this.tracks.push(track);
  }
  async createOffer() {
    return { type: "offer", sdp: "v=0 fake-offer" };
  }
  async setLocalDescription(d: { type: string; sdp: string }) {
    this.localDescription = d;
  }
  async setRemoteDescription(d: { type: string; sdp: string }) {
    this.remoteDescription = d;
  }
}

const trackStop = vi.fn();
const getUserMedia = vi.fn();

const wrapWith = (api: Api) => ({ children }: { children: ReactNode }) => (
  <ApiProvider api={api}>
    <CopilotProvider>{children}</CopilotProvider>
  </ApiProvider>
);

beforeEach(() => {
  FakePeerConnection.instances = [];
  trackStop.mockClear();
  getUserMedia.mockReset().mockImplementation(async () => {
    const track = { stop: trackStop };
    return { getTracks: () => [track], getAudioTracks: () => [track] };
  });
  vi.stubGlobal("RTCPeerConnection", FakePeerConnection);
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia } });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const mic = () => screen.getByRole("button", { name: "Hablar con el copiloto" });

async function ready(api: Api, chat = chatOf()) {
  const utils = render(<AgentWindow chat={chat} {...props} />, { wrapper: wrapWith(api) });
  // let GET /voice/config settle before the tap decides what the button means
  await act(async () => {});
  await act(async () => {});
  return utils;
}

/** Taps the mic and waits until the peer connection, the channel and the session request exist. */
async function startSession(api: Api, chat = chatOf()) {
  const utils = await ready(api, chat);
  fireEvent.click(mic());
  await waitFor(() => expect(FakePeerConnection.instances).toHaveLength(1));
  const pc = FakePeerConnection.instances[0];
  expect(pc.channels).toHaveLength(1);
  await waitFor(() => expect(api.openVoiceSession).toHaveBeenCalled());
  await act(async () => {});
  return { ...utils, pc, dc: pc.channels[0] };
}

describe("live voice session", () => {
  it("posts the SDP offer to /api/v1/voice/session as application/sdp and applies the answer", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    const fetchFn = vi.fn(async (url: string, init: RequestInit = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).endsWith("/voice/config")) {
        return new Response(JSON.stringify(cfg()), { headers: { "Content-Type": "application/json" } });
      }
      if (String(url).endsWith("/voice/session")) {
        return new Response("v=0 answer", { headers: { "Content-Type": "application/sdp" } });
      }
      return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
    });
    const api = createApi("http://x:1", fetchFn as unknown as typeof fetch);
    await ready(api);
    fireEvent.click(mic());
    await waitFor(() => expect(FakePeerConnection.instances).toHaveLength(1));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/voice/session"))).toBe(true));
    const session = calls.find((c) => c.url.endsWith("/voice/session"))!;
    expect(session.url).toBe("http://x:1/api/v1/voice/session");
    expect(session.init.method).toBe("POST");
    expect((session.init.headers as Record<string, string>)["Content-Type"]).toBe("application/sdp");
    expect(session.init.body).toBe("v=0 fake-offer");
    expect(session.init.credentials).toBe("include");
    // the channel exists before the offer, and the answer SDP becomes the remote description
    const pc = FakePeerConnection.instances[0];
    expect(pc.channels[0].label).toBe("oai-events");
    await waitFor(() => expect(pc.remoteDescription).toEqual({ type: "answer", sdp: "v=0 answer" }));
  });

  it("asks for the microphone once and shows connecting until session.started", async () => {
    const { dc } = await startSession(fakeApi());
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
    expect(screen.getByText("Conectando la voz…")).toBeInTheDocument();
    expect(mic()).toHaveAttribute("aria-pressed", "true");
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    expect(await screen.findByText("En vivo · toca el micrófono para detener")).toBeInTheDocument();
    expect(mic()).toHaveAttribute("aria-pressed", "true");
  });

  it("answers a delegation with one backend turn and one commentary.append carrying the same id", async () => {
    const delegateVoice = vi.fn(async (b: VoiceDelegateBody) => ({ delegation_id: b.delegation_id, content: "Pide 40 donas." }));
    const { dc } = await startSession(fakeApi({ delegateVoice }));
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    act(() => dc.emit({ type: "session.input_transcript.delta", delta: "¿Qué pido hoy?" }));
    act(() => dc.emit({ type: "session.delegation.created", delegation: { id: "d1" } }));
    await waitFor(() => expect(delegateVoice).toHaveBeenCalledTimes(1));
    const [body] = delegateVoice.mock.calls[0];
    expect(body).toEqual({ delegation_id: "d1", transcript: [{ role: "user", text: "¿Qué pido hoy?" }], text: "¿Qué pido hoy?", case_id: "c1" });
    expect(body.case_id).toBe("c1");
    await waitFor(() => expect(dc.sent).toHaveLength(1));
    const [event] = dc.events();
    expect(event.type).toBe("session.commentary.append");
    expect(event.delegation_id).toBe("d1");
    expect(event.content).toBe("Pide 40 donas.");
    expect(typeof event.event_id).toBe("string");
    expect(dc.events()).toHaveLength(1);
  });

  it("accumulates the spoken transcript the manager sees, and hands the recent turns to the next delegation", async () => {
    const delegateVoice = vi.fn(async (b: VoiceDelegateBody) => ({ delegation_id: b.delegation_id, content: "Sí." }));
    const { dc } = await startSession(fakeApi({ delegateVoice }));
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    act(() => dc.emit({ type: "session.input_transcript.delta", delta: "¿Qué " }));
    act(() => dc.emit({ type: "session.input_transcript.delta", delta: "pido hoy?" }));
    expect(await screen.findByText("¿Qué pido hoy?")).toBeInTheDocument();
    act(() => dc.emit({ type: "session.delegation.created", delegation: { id: "d1" } }));
    await waitFor(() => expect(delegateVoice).toHaveBeenCalledTimes(1));
    act(() => dc.emit({ type: "session.output_transcript.delta", delta: "Pide 40 donas." }));
    expect(await screen.findByText("Pide 40 donas.")).toBeInTheDocument();
    act(() => dc.emit({ type: "session.input_transcript.delta", delta: "¿Y mañana?" }));
    act(() => dc.emit({ type: "session.delegation.created", delegation: { id: "d2" } }));
    await waitFor(() => expect(delegateVoice).toHaveBeenCalledTimes(2));
    expect(delegateVoice.mock.calls[1][0].transcript).toEqual([
      { role: "user", text: "¿Qué pido hoy?" },
      { role: "assistant", text: "Pide 40 donas." },
      { role: "user", text: "¿Y mañana?" },
    ]);
    expect(delegateVoice.mock.calls[1][0].text).toBe("¿Y mañana?");
  });

  it("keeps the conversation alive with a fallback when the delegation fails", async () => {
    const delegateVoice = vi.fn(async () => {
      throw new ApiError(502, "down");
    });
    const { dc } = await startSession(fakeApi({ delegateVoice }));
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    act(() => dc.emit({ type: "session.delegation.created", delegation: { id: "d1" } }));
    await waitFor(() => expect(dc.sent).toHaveLength(1));
    expect(dc.events()[0]).toMatchObject({ type: "session.commentary.append", delegation_id: "d1" });
    expect(String(dc.events()[0].content)).not.toBe("");
  });

  it("stop() stops the tracks and closes the data channel and the peer connection", async () => {
    const { pc, dc } = await startSession(fakeApi());
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    await screen.findByText("En vivo · toca el micrófono para detener");
    fireEvent.click(mic());
    expect(dc.close).toHaveBeenCalledTimes(1);
    expect(pc.close).toHaveBeenCalledTimes(1);
    expect(trackStop).toHaveBeenCalled();
    await waitFor(() => expect(mic()).toHaveAttribute("aria-pressed", "false"));
    expect(screen.queryByText(/En vivo/)).toBeNull();
    expect(screen.queryByText("Conectando la voz…")).toBeNull();
  });

  it("releases everything when the window unmounts mid-session", async () => {
    const { unmount, pc } = await startSession(fakeApi());
    unmount();
    expect(pc.close).toHaveBeenCalled();
    expect(trackStop).toHaveBeenCalled();
  });
});

describe("honest failures", () => {
  it("a 503 from the config route marks the voice unavailable and refuses to start", async () => {
    const api = fakeApi({
      getVoiceConfig: vi.fn(async () => {
        throw new ApiError(503, "voice is not configured");
      }),
    });
    await ready(api);
    await waitFor(() => expect(mic()).toHaveAttribute("title", MSG_UNAVAILABLE));
    fireEvent.click(mic());
    expect(await screen.findByText(MSG_UNAVAILABLE)).toBeInTheDocument();
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(api.openVoiceSession).not.toHaveBeenCalled();
  });

  it("refuses to start a session without a case and never opens one", async () => {
    const api = fakeApi();
    render(<AgentWindow chat={chatOf()} {...props} caseId="" />, { wrapper: wrapWith(api) });
    await act(async () => {});
    await act(async () => {});
    fireEvent.click(mic());
    expect(await screen.findByText(MSG_NO_CASE)).toBeInTheDocument();
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(api.openVoiceSession).not.toHaveBeenCalled();
  });

  it("a 503 from the session route shows the same state and releases the microphone", async () => {
    const api = fakeApi({
      openVoiceSession: vi.fn(async () => {
        throw new ApiError(503, "voice is not configured");
      }),
    });
    await startSession(api);
    expect(await screen.findByText(MSG_UNAVAILABLE)).toBeInTheDocument();
    expect(trackStop).toHaveBeenCalled();
    expect(FakePeerConnection.instances[0].close).toHaveBeenCalled();
  });

  it("reports a denied microphone instead of pretending to listen", async () => {
    getUserMedia.mockRejectedValue(Object.assign(new Error("denied"), { name: "NotAllowedError" }));
    await ready(fakeApi());
    fireEvent.click(mic());
    expect(await screen.findByText(MSG_PERMISSION)).toBeInTheDocument();
    expect(mic()).toHaveAttribute("aria-pressed", "false");
  });

  it("says the microphone is missing when the platform has no WebRTC", async () => {
    vi.stubGlobal("RTCPeerConnection", undefined);
    await ready(fakeApi());
    fireEvent.click(mic());
    expect(await screen.findByText(MSG_NO_MIC)).toBeInTheDocument();
  });

  it("an enabled:false config offers the button but no session", async () => {
    const api = fakeApi({ getVoiceConfig: vi.fn(async () => cfg({ enabled: false })) });
    await ready(api);
    await waitFor(() => expect(mic()).toHaveAttribute("title", MSG_UNAVAILABLE));
    fireEvent.click(mic());
    expect(await screen.findByText(MSG_UNAVAILABLE)).toBeInTheDocument();
    expect(api.openVoiceSession).not.toHaveBeenCalled();
  });
});

describe("the typed chat keeps working", () => {
  it("sends a typed message with no voice flag, even while a live session runs", async () => {
    const chat = chatOf();
    const { dc } = await startSession(fakeApi(), chat);
    act(() => dc.open());
    act(() => dc.emit({ type: "session.started" }));
    fireEvent.change(screen.getByLabelText("Mensaje para el copiloto"), { target: { value: "¿Qué pido?" } });
    fireEvent.click(screen.getByRole("button", { name: "Enviar mensaje" }));
    expect(chat.send).toHaveBeenCalledWith("¿Qué pido?", undefined);
    expect(screen.getByLabelText("Mensaje para el copiloto")).toHaveValue("");
  });

  it("keeps the send button disabled while the composer is empty", async () => {
    await ready(fakeApi());
    expect(screen.getByRole("button", { name: "Enviar mensaje" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Enviar mensaje de voz/ })).toBeNull();
    expect(screen.queryByText(/Escuchando/)).toBeNull();
  });
});
