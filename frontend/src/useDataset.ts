import { useEffect, useState } from "react";
import { useApi } from "./ApiContext";
import { loadDataset } from "./dataset";
import type { Dataset } from "./types";

export interface DatasetState {
  /** The loaded dataset's span, or null when the route did not answer (use the `dataset.ts` fallbacks). */
  dataset: Dataset | null;
  /** True until the answer arrives: a caller must not act on the fallbacks while it is still pending. */
  loading: boolean;
}

/** The dataset span, asked once per api instance so every component shares the same answer. */
export function useDataset(): DatasetState {
  const api = useApi();
  const [state, setState] = useState<DatasetState>({ dataset: null, loading: true });
  useEffect(() => {
    let alive = true;
    void loadDataset(api).then((d) => {
      if (alive) setState({ dataset: d, loading: false });
    });
    return () => {
      alive = false;
    };
  }, [api]);
  return state;
}
