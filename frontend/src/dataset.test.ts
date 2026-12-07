import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { FALLBACK_MAX_DAY, FALLBACK_MIN_DAY, FALLBACK_SIM_TODAY, isValidDataset, loadDataset, simBounds, simTodayOf } from "./dataset";
import { fakeApi } from "./test/helpers";

const dataset = { first_day: "2025-11-01", last_day: "2026-11-25", default_sim_today: "2026-11-26" };

describe("dataset helpers", () => {
  it("reads the demo clock and the day-switcher bounds from the endpoint values", () => {
    expect(simTodayOf(dataset)).toBe("2026-11-26");
    expect(simBounds(dataset)).toEqual({ min: "2025-11-01", max: "2026-11-26" });
  });

  it("falls back to the config values when the endpoint did not answer", () => {
    expect(simTodayOf(null)).toBe(FALLBACK_SIM_TODAY);
    expect(simBounds(null)).toEqual({ min: FALLBACK_MIN_DAY, max: FALLBACK_MAX_DAY });
  });

  it("rejects a payload that is not a usable range", () => {
    expect(isValidDataset(dataset)).toBe(true);
    for (const bad of [null, {}, { first_day: "2026-11-01" }, { ...dataset, first_day: "2026-11-30" },
                       { ...dataset, default_sim_today: "26-11-26" }, { ...dataset, first_day: "2025-1-1" }]) {
      expect(isValidDataset(bad)).toBe(false);
    }
  });
});

describe("loadDataset", () => {
  it("asks the backend once per api instance", async () => {
    const getDataset = vi.fn(async () => dataset);
    const api = fakeApi({ getDataset });
    const first = loadDataset(api);
    expect(loadDataset(api)).toBe(first); // every caller shares the same promise
    expect(await first).toEqual(dataset);
    expect(getDataset).toHaveBeenCalledTimes(1);
  });

  it("keeps the fallback when the backend has no such route yet", async () => {
    const api = fakeApi({ getDataset: vi.fn(async () => { throw new ApiError(404, "Not Found"); }) });
    expect(await loadDataset(api)).toBeNull();
  });

  it("keeps the fallback when the payload is not a usable range", async () => {
    const api = fakeApi({ getDataset: vi.fn(async () => ({ first_day: "" }) as never) });
    expect(await loadDataset(api)).toBeNull();
  });
});
