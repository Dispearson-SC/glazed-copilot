import { useEffect, useState } from "react";
import { useApi } from "../ApiContext";
import { ApiError } from "../api";
import type { VoiceConfig } from "../types";

export interface VoiceConfigState {
  /** The config request settled (answered or failed). */
  loaded: boolean;
  /** null while loading or when the request failed. */
  config: VoiceConfig | null;
  /** The backend does not serve live voice: it answered `enabled: false`, or the route is not configured (503). */
  unavailable: boolean;
}

/** Fetches GET /voice/config once. A network failure is not "no voice": the session request tells the truth. */
export function useVoiceConfig(): VoiceConfigState {
  const api = useApi();
  const [state, setState] = useState<VoiceConfigState>({ loaded: false, config: null, unavailable: false });
  useEffect(() => {
    let alive = true;
    const settle = (next: VoiceConfigState) => {
      if (alive) setState(next);
    };
    void Promise.resolve()
      .then(() => api.getVoiceConfig())
      .then((c) => settle({ loaded: true, config: c, unavailable: !(c.enabled && c.mode === "live") }))
      .catch((e: unknown) =>
        settle({ loaded: true, config: null, unavailable: e instanceof ApiError && e.status === 503 }),
      );
    return () => {
      alive = false;
    };
  }, [api]);
  return state;
}
