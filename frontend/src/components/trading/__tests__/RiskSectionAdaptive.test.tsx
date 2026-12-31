import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RiskSection } from "../internal/RiskSection";
import { resetPolls } from "@/hooks/usePoll";

/**
 * The Adaptive risk switch on Trading > Risk (docs/todo/032).
 *
 * Off by default. On, the report card appears under it. The switch writes its
 * own column and nothing else, and while it is off the report is never asked
 * for: the backend would answer "off", but a request for a feature nobody
 * enabled is work the trading node should not do.
 */
const BOARD = {
  n: 0, as_traded_r: 0, allocator_r: 0, flat_r: 0, mean_multiplier: 0, size_only_r: 0,
  skill_r: 0, skill_ci: [0, 0], halves: [0, 0], pf_as_traded: null, pf_allocator: null,
  min_scored: 200, verdict: "insufficient",
};
const REPORT = {
  enabled: true, frozen_on: "2026-12-30", unscored: 0, books: [],
  policy: { window: 100, min_trades: 20, t_bar: 1, proven: 1, unproven: 0.5, failing: 0.25 },
  history: BOARD, forward: BOARD,
};

let risk: Record<string, unknown>;
let calls: { url: string; method: string; body?: string }[];

beforeEach(() => {
  resetPolls();
  calls = [];
  risk = { risk_per_trade_pct: 1, adaptive_risk_observe_enabled: 0 };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
    calls.push({ url: String(url), method: init?.method ?? "GET", body: init?.body });
    const body = String(url) === "/api/risk/adaptive" ? REPORT : risk;
    return { ok: true, status: 200, json: async () => body };
  }));
});
afterEach(() => {
  resetPolls();
  vi.unstubAllGlobals();
});

const asked = () => calls.filter((c) => c.url === "/api/risk/adaptive");

describe("adaptive risk on the Risk tab", () => {
  it("offers the switch, off, and says it changes no lot size", async () => {
    render(<RiskSection />);
    const toggle = await screen.findByLabelText("Adaptive risk (observe only)");
    expect(toggle).not.toBeChecked();
    expect(screen.getByTestId("risk-group-Adaptive risk")).toHaveTextContent(/changes no lot size/);
  });

  it("does not ask for the report while the switch is off", async () => {
    render(<RiskSection />);
    await screen.findByLabelText("Adaptive risk (observe only)");
    await new Promise((r) => setTimeout(r, 20));
    expect(asked()).toEqual([]);
    expect(screen.queryByTestId("adaptive-risk")).toBeNull();
  });

  it("shows the report under the switch once it is on", async () => {
    risk = { ...risk, adaptive_risk_observe_enabled: 1 };
    render(<RiskSection />);
    expect(await screen.findByTestId("adaptive-risk")).toBeInTheDocument();
    expect(asked()).toHaveLength(1);
  });

  it("writes its own column and nothing else", async () => {
    render(<RiskSection />);
    await userEvent.click(await screen.findByLabelText("Adaptive risk (observe only)"));
    await waitFor(() => expect(calls.some((c) => c.method !== "GET")).toBe(true));
    const writes = calls.filter((c) => c.method !== "GET");
    expect(writes).toHaveLength(1);
    expect(JSON.parse(String(writes[0].body))).toEqual({ adaptive_risk_observe_enabled: 1 });
  });
});

/**
 * Phase 2 (owner, 2026-12-31): a second switch makes the rule size trades.
 * It is its own column, off by default, and the card is up whenever it is on,
 * whatever the display switch says: a rule that is cutting lots is never hidden.
 */
describe("the switch that sizes trades", () => {
  const ACT = "Size new trades by it";

  it("is offered, off, and says what it does to a lot", async () => {
    render(<RiskSection />);
    const toggle = await screen.findByLabelText(ACT);
    expect(toggle).not.toBeChecked();
    const group = screen.getByTestId("risk-group-Adaptive risk");
    expect(group).toHaveTextContent(/half or a quarter/);
    expect(group).toHaveTextContent(/never more/i);
    expect(group).toHaveTextContent(/demo/i);
  });

  it("writes its own column and nothing else", async () => {
    render(<RiskSection />);
    await userEvent.click(await screen.findByLabelText(ACT));
    await waitFor(() => expect(calls.some((c) => c.method !== "GET")).toBe(true));
    const writes = calls.filter((c) => c.method !== "GET");
    expect(writes).toHaveLength(1);
    expect(JSON.parse(String(writes[0].body))).toEqual({ adaptive_risk_act_enabled: 1 });
  });

  it("shows the report while it is on, even with the display switch off", async () => {
    risk = { ...risk, adaptive_risk_observe_enabled: 0, adaptive_risk_act_enabled: 1 };
    render(<RiskSection />);
    expect(await screen.findByTestId("adaptive-risk")).toBeInTheDocument();
    expect(asked()).toHaveLength(1);
  });

  it("draws one card, not two, with both switches on", async () => {
    risk = { ...risk, adaptive_risk_observe_enabled: 1, adaptive_risk_act_enabled: 1 };
    render(<RiskSection />);
    await screen.findByTestId("adaptive-risk");
    expect(screen.getAllByTestId("adaptive-risk")).toHaveLength(1);
  });
});

/**
 * Found on screen, 2026-12-31: the card polls every five minutes, so after
 * the sizing switch went on it went on saying "Observe only. No lot size
 * changes." until the next poll. The wording follows the switch on the page,
 * which is the settings row just saved, not the last report.
 */
describe("the card's wording follows the switch, not the last report", () => {
  function reportSays(acting: boolean) {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = String(url) === "/api/risk/adaptive"
        ? (acting ? { ...REPORT, acting: true } : REPORT) : risk;
      return { ok: true, status: 200, json: async () => body };
    }));
  }

  it("says it is sizing as soon as the switch is on, though the report is older", async () => {
    risk = { ...risk, adaptive_risk_observe_enabled: 1, adaptive_risk_act_enabled: 1 };
    reportSays(false);
    render(<RiskSection />);
    const state = await screen.findByTestId("adaptive-state");
    expect(state).toHaveTextContent(/Sizing trades/);
    expect(state).not.toHaveTextContent(/Observe only/);
  });

  it("stops saying so as soon as the switch is off, though the report is older", async () => {
    risk = { ...risk, adaptive_risk_observe_enabled: 1, adaptive_risk_act_enabled: 0 };
    reportSays(true);
    render(<RiskSection />);
    const state = await screen.findByTestId("adaptive-state");
    expect(state).toHaveTextContent(/Observe only/);
    expect(state).not.toHaveTextContent(/Sizing trades/);
  });
});
