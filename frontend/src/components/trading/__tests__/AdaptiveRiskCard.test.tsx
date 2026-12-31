import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AdaptiveRiskCard } from "../internal/AdaptiveRiskCard";
import { resetPolls } from "@/hooks/usePoll";

/**
 * Adaptive risk, observe only (docs/todo/032).
 *
 * The card shows what each source and strategy would be sized at on its own
 * record, and what that rule would have been worth. It changes nothing: the
 * figures below are the 2026-12-30 retrospective on 1,709 real trades.
 */
const BOARD = {
  n: 1709, as_traded_r: -207.839, allocator_r: -75.867, flat_r: -94.342,
  mean_multiplier: 0.454, size_only_r: 113.497, skill_r: 18.475,
  skill_ci: [2.1, 34.8], halves: [-2.5, 12.9],
  pf_as_traded: 0.749, pf_allocator: 0.797, min_scored: 200, verdict: "fail",
};
const REPORT = {
  enabled: true, frozen_on: "2026-12-30", unscored: 41,
  policy: { window: 100, min_trades: 20, t_bar: 1, proven: 1, unproven: 0.5, failing: 0.25 },
  books: [
    { source: "Reversal Engine", strategy: "Template: Asian - Single", trades: 402,
      window_trades: 100, mean_r: 0.006, t: 0.06, tier: "unproven", multiplier: 0.5,
      last_close_ts: 1798628280 },
    { source: "Reversal Engine", strategy: "Template: 30 TP1 SL50 and Trail", trades: 567,
      window_trades: 100, mean_r: -0.119, t: -1.3, tier: "failing", multiplier: 0.25,
      last_close_ts: 1795000000 },
    { source: "Gold Channel", strategy: "Template: A", trades: 40,
      window_trades: 40, mean_r: 0.31, t: 2.2, tier: "proven", multiplier: 1,
      last_close_ts: 1794000000 },
    { source: "", strategy: "", trades: 3, window_trades: 3, mean_r: -0.2, t: null,
      tier: "unproven", multiplier: 0.5, last_close_ts: 1793000000 },
  ],
  history: BOARD,
  forward: { ...BOARD, n: 0, as_traded_r: 0, allocator_r: 0, flat_r: 0, mean_multiplier: 0,
    size_only_r: 0, skill_r: 0, skill_ci: [0, 0], halves: [0, 0], pf_as_traded: null,
    pf_allocator: null, verdict: "insufficient" },
};

let body: Record<string, unknown>;
let urls: string[];
let methods: string[];

beforeEach(() => {
  resetPolls();
  urls = [];
  methods = [];
  body = REPORT;
  vi.stubGlobal("fetch", vi.fn(async (u: string, init?: { method?: string }) => {
    urls.push(String(u));
    methods.push(init?.method ?? "GET");
    return { ok: true, status: 200, json: async () => body };
  }));
});
afterEach(() => {
  resetPolls();
  vi.unstubAllGlobals();
});

describe("AdaptiveRiskCard", () => {
  it("draws nothing and asks for nothing while the switch is off", async () => {
    const { container } = render(<AdaptiveRiskCard on={false} />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container).toBeEmptyDOMElement();
    expect(urls).toEqual([]);
  });

  it("asks for the report once the switch is on", async () => {
    render(<AdaptiveRiskCard on />);
    await waitFor(() => expect(urls[0]).toBe("/api/risk/adaptive"));
  });

  it("says it changes no lot size", async () => {
    render(<AdaptiveRiskCard on />);
    const card = await screen.findByTestId("adaptive-risk");
    expect(card).toHaveTextContent(/Observe only/);
    expect(card).toHaveTextContent(/No lot size changes/);
  });

  it("shows what each book would be sized at, and why", async () => {
    render(<AdaptiveRiskCard on />);
    const failing = await screen.findByTestId("adaptive-book-Reversal Engine|Template: 30 TP1 SL50 and Trail");
    expect(failing).toHaveTextContent("×0.25");
    expect(failing).toHaveTextContent("Failing");
    expect(failing).toHaveTextContent("-0.119R");
    const proven = screen.getByTestId("adaptive-book-Gold Channel|Template: A");
    expect(proven).toHaveTextContent("×1.00");
    expect(proven).toHaveTextContent("Proven");
    expect(proven).toHaveTextContent("+0.310R");
  });

  it("names a trade with no source rather than leaving the row blank", async () => {
    render(<AdaptiveRiskCard on />);
    expect(await screen.findByTestId("adaptive-book-|")).toHaveTextContent("Unattributed");
  });

  it("keeps what size alone saved apart from what choosing saved", async () => {
    render(<AdaptiveRiskCard on />);
    const board = await screen.findByTestId("adaptive-board-history");
    expect(board).toHaveTextContent("1,709");
    expect(within(board).getByTestId("as-traded")).toHaveTextContent("-207.8R");
    expect(within(board).getByTestId("under-rule")).toHaveTextContent("-75.9R");
    expect(within(board).getByTestId("size-only")).toHaveTextContent("+113.5R");
    expect(within(board).getByTestId("skill")).toHaveTextContent("+18.5R");
    expect(within(board).getByTestId("skill")).toHaveTextContent("+2.1R to +34.8R");
    expect(within(board).getByTestId("skill")).toHaveTextContent("-2.5R, then +12.9R");
    expect(board).toHaveTextContent("0.75");   // profit factor as traded
    expect(board).toHaveTextContent("0.80");   // and under the rule
  });

  it("gives the verdict in words, and a failed test reads as failed", async () => {
    render(<AdaptiveRiskCard on />);
    const board = await screen.findByTestId("adaptive-board-history");
    expect(within(board).getByTestId("verdict")).toHaveTextContent("Does not pass");
  });

  it("says a pass when it is one", async () => {
    body = { ...REPORT, history: { ...BOARD, verdict: "pass" } };
    render(<AdaptiveRiskCard on />);
    const board = await screen.findByTestId("adaptive-board-history");
    expect(within(board).getByTestId("verdict")).toHaveTextContent("Passes");
    expect(within(board).getByTestId("verdict")).not.toHaveTextContent("Does not pass");
  });

  it("does not score the unseen trades before there are enough of them", async () => {
    render(<AdaptiveRiskCard on />);
    const board = await screen.findByTestId("adaptive-board-forward");
    expect(board).toHaveTextContent("since 30 Dec 2026");
    expect(within(board).getByTestId("verdict")).toHaveTextContent("Not enough trades yet (0 of 200)");
    expect(within(board).queryByTestId("skill")).toBeNull();
  });

  it("passes on the reason when the trades could not be read", async () => {
    body = { enabled: true, note: "MT5 bridge is not connected" };
    render(<AdaptiveRiskCard on />);
    expect(await screen.findByText(/MT5 bridge is not connected/)).toBeInTheDocument();
  });

  it("has nothing to press: it only reads", async () => {
    render(<AdaptiveRiskCard on />);
    const card = await screen.findByTestId("adaptive-risk");
    expect(within(card).queryAllByRole("button")).toEqual([]);
    expect(within(card).queryAllByRole("textbox")).toEqual([]);
    expect(within(card).queryAllByRole("checkbox")).toEqual([]);
    expect(methods.every((m) => m === "GET")).toBe(true);
  });
});

/**
 * Phase 2: the same card while the rule is sizing trades. It must say so, and
 * must stop saying it changes nothing.
 */
describe("AdaptiveRiskCard while the rule sizes trades", () => {
  it("says it is sizing trades, and no longer says it changes nothing", async () => {
    body = { ...REPORT, acting: true };
    render(<AdaptiveRiskCard on />);
    const card = await screen.findByTestId("adaptive-risk");
    expect(within(card).getByTestId("adaptive-state")).toHaveTextContent(/Sizing trades/);
    expect(card).not.toHaveTextContent(/Observe only/);
    expect(card).not.toHaveTextContent(/No lot size changes/);
  });

  it("heads the size column as what a trade gets, not what it would get", async () => {
    body = { ...REPORT, acting: true };
    render(<AdaptiveRiskCard on />);
    const card = await screen.findByTestId("adaptive-risk");
    expect(card).toHaveTextContent(/Trades at/);
    expect(card).not.toHaveTextContent(/Would trade at/);
  });

  it("says what it leaves alone", async () => {
    body = { ...REPORT, acting: true };
    render(<AdaptiveRiskCard on />);
    const state = await screen.findByTestId("adaptive-state");
    expect(state).toHaveTextContent(/never sizes up/i);
    expect(state).toHaveTextContent(/lot you type/i);
  });

  it("while only watching, the state line is the observe one", async () => {
    // The control: without `acting` the wording must not move.
    render(<AdaptiveRiskCard on />);
    const state = await screen.findByTestId("adaptive-state");
    expect(state).toHaveTextContent(/Observe only/);
    expect(state).not.toHaveTextContent(/Sizing trades/);
    expect(screen.getByTestId("adaptive-risk")).toHaveTextContent(/Would trade at/);
  });

  it("still has nothing to press", async () => {
    body = { ...REPORT, acting: true };
    render(<AdaptiveRiskCard on />);
    const card = await screen.findByTestId("adaptive-risk");
    expect(within(card).queryAllByRole("button")).toEqual([]);
    expect(within(card).queryAllByRole("checkbox")).toEqual([]);
  });
});
