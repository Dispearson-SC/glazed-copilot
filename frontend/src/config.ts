/**
 * Fallback dataset dates, used only while GET /api/v1/dataset has not answered or when that route does not exist
 * (an older backend). The live values come from the endpoint: the demo dataset is regenerated on every deploy, so the
 * app must never carry its dates as literals of its own. See `dataset.ts`.
 */
export const DEFAULT_SIM_TODAY: string = import.meta.env.VITE_DEFAULT_SIM_TODAY || "2026-07-19";

/** The fallback dataset span: the demo clock never leaves the loaded data's span. */
export const MIN_SIM_DATE = "2025-10-01";
export const MAX_SIM_DATE = "2026-09-30";
