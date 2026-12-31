import { useCallback } from "react";
import { api } from "@/api/client";
import { usePoll } from "@/hooks/usePoll";

export interface AdaptiveBook {
  source: string;
  strategy: string;
  /** Closed trades with an R in the window. */
  trades: number;
  /** How many of them the verdict read (the newest 100 at most). */
  window_trades: number;
  mean_r: number | null;
  t: number | null;
  tier: "proven" | "unproven" | "failing";
  multiplier: number;
  last_close_ts: number;
}

export interface AdaptiveBoard {
  n: number;
  as_traded_r: number;
  allocator_r: number;
  flat_r: number;
  mean_multiplier: number;
  /** What trading smaller was worth. Not skill. */
  size_only_r: number;
  /** What choosing where to cut was worth. */
  skill_r: number;
  skill_ci: [number, number];
  halves: [number, number];
  pf_as_traded: number | null;
  pf_allocator: number | null;
  min_scored: number;
  verdict: "pass" | "fail" | "insufficient";
}

export interface AdaptiveRisk {
  enabled: boolean;
  /** Present and true while the rule is sizing new trades, not only shown. */
  acting?: boolean;
  /** Set instead of the figures when the trades could not be read. */
  note?: string | null;
  frozen_on?: string;
  unscored?: number;
  policy?: { window: number; min_trades: number; t_bar: number;
    proven: number; unproven: number; failing: number };
  books?: AdaptiveBook[];
  history?: AdaptiveBoard;
  forward?: AdaptiveBoard;
}

/**
 * The adaptive-risk report (docs/todo/032). Its own endpoint and a slow poll:
 * it walks a year of closed trades, and the answer only moves when one closes.
 * Only mounted while the switch is on, so off makes no request at all.
 */
export function useAdaptiveRisk() {
  return usePoll<AdaptiveRisk>(
    "risk/adaptive",
    useCallback(() => api.get<AdaptiveRisk>("/api/risk/adaptive"), []),
    300_000,
  );
}
