import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach } from "vitest";

// findBy*/waitFor default to 1 s, which times out on a loaded CI/dev box; assertions are unchanged.
configure({ asyncUtilTimeout: 4000 });

afterEach(() => {
  cleanup();
  try { localStorage.clear(); } catch { /* ignore */ }
});

// jsdom has no media stack: an inert getUserMedia keeps the live-voice UI mounted; voice tests install fakes of
// their own (RTCPeerConnection, the data channel and the microphone).
if (!navigator.mediaDevices) {
  Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: async () => ({ getTracks: () => [] }) } });
}
Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: () => Promise.resolve() });
Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: () => {} });
