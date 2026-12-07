import type { Api } from "./api";
import { DEFAULT_SIM_TODAY, MAX_SIM_DATE, MIN_SIM_DATE } from "./config";
import type { Dataset } from "./types";

/**
 * Fallbacks used only while GET /api/v1/dataset has not answered, or when that route does not exist (an older
 * backend). The live values come from the endpoint: the demo dataset is regenerated on every deploy, so the app must
 * never decide its dates on its own.
 */
export const FALLBACK_SIM_TODAY = DEFAULT_SIM_TODAY;
export const FALLBACK_MIN_DAY = MIN_SIM_DATE;
export const FALLBACK_MAX_DAY = MAX_SIM_DATE;

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** A payload is usable only when it is three ISO days describing a real range. */
export function isValidDataset(v: unknown): v is Dataset {
  if (!v || typeof v !== "object") return false;
  const d = v as Partial<Dataset>;
  if (typeof d.first_day !== "string" || typeof d.last_day !== "string" || typeof d.default_sim_today !== "string") return false;
  if (![d.first_day, d.last_day, d.default_sim_today].every((x) => ISO_DAY.test(x))) return false;
  return d.first_day <= d.last_day && d.default_sim_today > d.last_day;
}

/** The day the app opens on: the last closed day of the loaded data plus one (today, on a fresh deploy). */
export const simTodayOf = (dataset: Dataset | null): string => dataset?.default_sim_today ?? FALLBACK_SIM_TODAY;

/** Day-switcher limits: the first trading day and the default simulation day, so the clock never leaves the data. */
export const simBounds = (dataset: Dataset | null): { min: string; max: string } =>
  dataset ? { min: dataset.first_day, max: dataset.default_sim_today } : { min: FALLBACK_MIN_DAY, max: FALLBACK_MAX_DAY };

const inFlight = new WeakMap<Api, Promise<Dataset | null>>();

/**
 * GET /api/v1/dataset, once per api instance (every caller shares the answer): the dataset, or null when the route is
 * missing or its payload is unusable, so the caller keeps the fallbacks above.
 */
export function loadDataset(api: Api): Promise<Dataset | null> {
  const cached = inFlight.get(api);
  if (cached) return cached;
  const p = api
    .getDataset()
    .then((d) => (isValidDataset(d) ? d : null))
    .catch(() => null);
  inFlight.set(api, p);
  return p;
}
