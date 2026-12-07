import type { Api } from "./api";
import { useApi } from "./ApiContext";
import { DEFAULT_SIM_TODAY } from "./config";
import { simTodayOf } from "./dataset";
import { readStoredCase, useSession } from "./SessionContext";
import type { Case } from "./types";
import { useDataset } from "./useDataset";
import { usePolling } from "./usePolling";

const byAge = (a: Case, b: Case) =>
  (a.created_at ?? "").localeCompare(b.created_at ?? "") || a.case_id.localeCompare(b.case_id);

/** Live cases at `simToday`, oldest first, so every tab picks the same one. */
export const liveAt = (cases: Case[], simToday: string): Case[] =>
  cases.filter((c) => c.mode === "live" && c.sim_today === simToday).sort(byAge);

/** The case a store screen works on: preferred id, else live at the default date, else any live, else the first. */
export const pickCase = (cases: Case[], preferredId = "", defaultSimToday = DEFAULT_SIM_TODAY): Case | null =>
  cases.find((c) => c.case_id === preferredId) ??
  liveAt(cases, defaultSimToday)[0] ??
  cases.find((c) => c.mode === "live") ??
  cases[0] ??
  null;

const inFlight = new Map<string, Promise<Case[]>>();

/** Creates a live case at `simToday` once per store+date (shared across concurrent callers), then re-lists. */
export function ensureCaseAt(api: Api, storeId: string, simToday: string, title = `Demo ${simToday}`): Promise<Case[]> {
  const key = `${storeId}|${simToday}`;
  let p = inFlight.get(key);
  if (!p) {
    p = (async () => {
      await api.createCase({ store_id: storeId, sim_today: simToday, mode: "live", title });
      return api.listCases({ store_id: storeId });
    })().finally(() => inFlight.delete(key));
    inFlight.set(key, p);
  }
  return p;
}

export function useCurrentCase(storeId: string, refreshKey = 0) {
  const api = useApi();
  const { caseIds } = useSession();
  const { dataset, loading: datasetLoading } = useDataset();
  // The default day comes from the loaded dataset (regenerated on every deploy), never from a literal.
  const simToday = simTodayOf(dataset);
  const caseId = caseIds[storeId] ?? "";
  const res = usePolling(
    async () => {
      if (!storeId) return null;
      const cases = await api.listCases({ store_id: storeId });
      // A chosen id only counts when it is one of this store's cases.
      const chosen = caseId && cases.some((c) => c.case_id === caseId && c.store_id === storeId) ? caseId : "";
      const remembered = chosen ? "" : readStoredCase(storeId);
      if (remembered && cases.some((c) => c.case_id === remembered)) return pickCase(cases, remembered, simToday);
      if (chosen || liveAt(cases, simToday).length > 0) return pickCase(cases, chosen, simToday);
      // Until the dataset answers the default day is unknown: show what exists, create nothing on a guessed date.
      if (datasetLoading) return pickCase(cases, chosen, simToday);
      try {
        return pickCase(await ensureCaseAt(api, storeId, simToday), chosen, simToday);
      } catch {
        return pickCase(cases, chosen, simToday);
      }
    },
    60_000,
    false,
    [storeId, refreshKey, caseId, simToday, datasetLoading],
    { keepOnChange: true },
  );
  // Never hand back a case of another store while the new store's cases are loading.
  const currentCase = res.data && res.data.store_id === storeId ? res.data : null;
  return { currentCase, loading: res.loading, error: res.error };
}
