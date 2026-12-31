/**
 * Every setting on the Risk tab, as data.
 *
 * Transcribed from `frontend/pages/settings/_risk.py` by parsing its source.
 * **Each `key` is a column of `vantage_risk_settings`**, and
 * `tests/api/test_settings_writes_reach_the_store.py` checks that against the
 * schema rather than trusting this comment.
 *
 * That check exists because the first React version of this tab offered four
 * fields, two of which were not columns at all: `risk_pct` (a column on a
 * different table) and `daily_loss_limit_pct` (a column nowhere). Both raised
 * on save, so the operator typed a number, saw it stay in the box, and it was
 * never stored. The real names are `risk_per_trade_pct` and
 * `max_daily_loss_pct`.
 *
 * The wording matters as much as the names. These decide how much a single
 * trade can lose and when the account stops for the day; a paraphrase is how
 * somebody sets the wrong one.
 */

export interface RiskField {
  key: string;
  label: string;
  hint?: string;
  kind: "number" | "toggle" | "choice";
  choices?: { value: string; label: string }[];
  /** The switch this one does nothing without, and where that switch lives. */
  dependsOn?: { key: string; label: string };
  /** Drawn by PerTradeSizingSection, not the generic grid: these three are one
   *  either/or choice plus the switch that applies it to EA templates. */
  sizing?: boolean;
  /** Drawn by DailyGoalSection: a switch, a %/$ choice and one slider. */
  goal?: boolean;
  /** The AdaptiveRiskCard is drawn under this switch while it is on. */
  adaptive?: boolean;
  /** The switch that makes the adaptive rule size trades. The card is also
   *  drawn while this is on, so a rule that is cutting lots is never hidden. */
  adaptiveAct?: boolean;
}

export interface RiskGroup {
  title: string;
  blurb?: string;
  fields: RiskField[];
}

export const RISK_GROUPS: RiskGroup[] = [
  {
    title: "Per trade",
    blurb: "How much one entry may risk, and how many may be open at once.",
    fields: [
      {
        key: "risk_per_trade_pct", label: "Risk per trade (%)", kind: "number", sizing: true,
        hint: "Percentage of the account risked on each entry.",
      },
      {
        key: "strategy_lot_size", label: "Fixed lot size", kind: "number", sizing: true,
        hint: "Lots on every entry. Above 0 it replaces Risk per trade (%).",
      },
      {
        key: "global_sizing_override", label: "EA template override", kind: "toggle", sizing: true,
        hint: "EA templates use this size instead of their own. Not ORB or Set & Forget.",
      },
      {
        key: "max_risk_per_trade_pct", label: "Maximum risk per trade (%)",
        kind: "number",
        hint: "A ceiling on the value above, however it was arrived at.",
      },
      {
        key: "max_open_trades", label: "Maximum open trades", kind: "number",
        hint: "New entries are refused once this many positions are open. A resting order holds a slot from placement until the position it becomes is closed.",
      },
      {
        key: "max_lot_size", label: "Maximum lot size", kind: "number",
        hint: "A hard ceiling applied after sizing, whatever the risk maths asks for. At least 0.01.",
      },
    ],
  },
  {
    title: "Where a template's stop and targets land",
    blurb: "EA template trades only. A Telegram signal's own prices are never moved. Both are off by default and both move real stops: try them on demo first.",
    fields: [
      {
        key: "round_number_exits_enabled", kind: "toggle",
        label: "Keep stops and targets off round numbers",
        hint: "A target within $1 past a $5 level comes back to $0.30 before it; a stop within $1 beyond one moves to $1.30 beyond it (only ever further away, so the lot gets smaller). Untested on gold.",
      },
      {
        key: "vol_forecast_stops_enabled", kind: "toggle",
        label: "Size dynamic-ATR stops from a volatility forecast",
        hint: "Templates with dynamic ATR use a forecast from hourly bars instead of the last 20 five-minute bars, held between half and double the five-minute figure. Changes stop width and lot size. Past measurement found the two give nearly the same results.",
      },
    ],
  },
  {
    title: "Stopping for the day",
    blurb:
      "Both of the first two measure from the day's OPENING balance. The give-back guard is the one that can see a day which goes well and then does not. The daily goal stops the day once its profit is secured.",
    fields: [
      {
        key: "max_daily_loss_pct", label: "Max daily loss (%)", kind: "number",
        hint: "Measured from the opening balance.",
      },
      {
        key: "max_total_drawdown_pct", label: "Max total drawdown (%)",
        kind: "number", hint: "Measured from the account's peak.",
      },
      {
        key: "giveback_guard_enabled", kind: "toggle",
        label: "Stop for the day after giving back today's profit",
        hint: "The limits above measure from the open, so neither can see a day that goes +$349 and closes -$88 — which is what 2026-08-17 did.",
      },
      {
        key: "giveback_arm_usd", label: "Arm above profit ($)", kind: "number",
        hint: "The guard does nothing until the day has been at least this far ahead. Ordinary churn around break-even must not be able to end the day.",
        dependsOn: { key: "giveback_guard_enabled", label: "the give-back guard" },
      },
      {
        key: "giveback_pct", label: "Give-back limit (%)", kind: "number",
        hint: "How much of the day's peak profit may be handed back before trading stops.",
        dependsOn: { key: "giveback_guard_enabled", label: "the give-back guard" },
      },
      {
        key: "daily_goal_enabled", kind: "toggle", goal: true,
        label: "Stop for the day once the goal is secured",
      },
      { key: "daily_goal_mode", label: "Goal in", kind: "choice", goal: true },
      {
        key: "daily_goal_protect_be", kind: "toggle", goal: true,
        label: "Move stops to breakeven once reached",
      },
      { key: "daily_goal_value", label: "Daily goal", kind: "number", goal: true },
      {
        key: "daily_limit_counts_open_risk", kind: "toggle",
        label: "Count open risk toward the daily loss limit",
        hint: "Refuses a new order when today's closed loss, plus what every open trade loses at its stop, plus this order's risk, would pass the max daily loss. The limit alone counts only closed trades, so on 2026-10-22 it tripped with a third trade already open. Same limit, same day and same Resume as Max daily loss. Try it on demo first.",
      },
    ],
  },
  {
    title: "Circuit breaker",
    blurb: "A cooling-off period after a run of losing trades.",
    fields: [
      { key: "circuit_breaker_enabled", label: "Enable circuit breaker", kind: "toggle" },
      {
        key: "circuit_breaker_losses", label: "Consecutive losses to trigger",
        kind: "number",
        dependsOn: { key: "circuit_breaker_enabled", label: "the circuit breaker" },
      },
      {
        key: "circuit_breaker_cooldown_mins", label: "Cooldown period (minutes)",
        kind: "number",
        dependsOn: { key: "circuit_breaker_enabled", label: "the circuit breaker" },
      },
    ],
  },
  {
    title: "Which signals are taken",
    fields: [
      {
        key: "exclude_high_risk", label: "Exclude high-risk signals", kind: "toggle",
        hint: "Skip signals the parser marked high-risk.",
      },
      {
        key: "htf_bias_gate_enabled", label: "Only trade with the trend",
        kind: "toggle",
        hint: "Refuse entries against the higher-timeframe bias.",
      },
      {
        key: "min_fill_delay_enabled", label: "Ignore signals that fill immediately",
        kind: "toggle",
        hint: "A signal whose price is already at entry has usually already moved.",
      },
      {
        key: "min_fill_delay_s", label: "Minimum seconds before a fill counts",
        kind: "number",
        dependsOn: { key: "min_fill_delay_enabled", label: "the immediate-fill filter" },
      },
      {
        key: "resting_revalidation_enabled",
        label: "Re-check resting orders before they fill", kind: "toggle",
        hint: "A limit placed an hour ago is a view of an hour-old market.",
      },
      {
        key: "hour_blocklist_enabled",
        label: "Skip live execution during measured toxic hours", kind: "toggle",
        hint: "Hours this account has measurably lost money in.",
      },
      {
        key: "stale_better_fill_cap_enabled",
        label: "Cap how far past its zone a queued signal may fill",
        kind: "toggle",
        hint: "A fill far beyond the zone on the good side is a different setup, not a better price.",
      },
      {
        key: "stale_better_fill_cap_pts", label: "Better-fill cap (points)",
        kind: "number",
        dependsOn: { key: "stale_better_fill_cap_enabled", label: "the better-fill cap" },
      },
      {
        key: "pending_momentum_gate_enabled",
        label: "Check M5 momentum before releasing a queued signal",
        kind: "toggle",
        hint: "Defer a signal the last candle disagrees with. Needs no Dynamic Profit Management.",
      },
    ],
  },
  {
    title: "Exposure",
    blurb: "What may be open in opposite directions at the same time.",
    fields: [
      {
        key: "burst_hedge_guard_enabled",
        label: "One direction per queued-signal release", kind: "toggle",
        hint: "After a pause, the backlog empties in one pass. This stops it opening both sides.",
      },
      {
        key: "never_add_to_loser_enabled",
        label: "Never add to a loser", kind: "toggle",
        hint: "Refuses a new order while an open trade in the same direction, from any channel or engine, is losing at the current price or still waiting for the broker to confirm it. Orders added that way since July lost three times as much per trade. Try it on demo first.",
      },
      {
        key: "internal_hedge_mode", label: "Hedging", kind: "choice",
        choices: [
          { value: "off", label: "Off — no restriction (default)" },
          { value: "self_hedge", label: "Self-Hedge Guard — block opposing positions" },
          { value: "net_exposure", label: "Net Exposure Cap — limit net directional lots" },
        ],
      },
      {
        key: "internal_net_exposure_max_lots", label: "Net exposure cap (lots)",
        kind: "number",
        dependsOn: { key: "internal_hedge_mode", label: "the Net Exposure Cap mode" },
      },
      {
        key: "contradiction_review_enabled",
        label: "Contradiction review", kind: "toggle",
        hint: "When two sources disagree within 10 minutes, the AI reads the market and only the side it favours is taken. Never closes an open trade.",
      },
    ],
  },
  {
    title: "Managing an open trade",
    fields: [
      {
        key: "dpm_enabled", label: "Hand off to adaptive management", kind: "toggle",
        hint: "Dynamic Position Management takes over SL and partials once a trade is open.",
      },
      {
        key: "profit_close_usd", label: "Close at profit ($)", kind: "number",
        hint: "Close any open trade once it is this far ahead in dollars. 0 is off. This runs on every open trade whether or not adaptive management is on — it sits here for grouping, not because it needs it.",
      },
      {
        key: "global_harvest_enabled", kind: "toggle",
        label: "Harvest open trades at a combined profit",
        hint: "Closes EVERY open position at once when their profit ADDS UP to the threshold below — unlike the setting above, which closes one trade that is far enough ahead on its own. The EA does this, checking on every tick, so it applies to positions that are already open when the setting changes. It only sees the symbol the EA's own chart is on.",
      },
      {
        key: "global_harvest_threshold_usd",
        label: "Combined profit to harvest at ($)", kind: "number",
        hint: "Combined floating profit across all open positions. Found live at $75 on 2026-09-22 with no control on this screen at all — it had been dropped in the React port, so it was closing real positions where nobody could see it.",
        dependsOn: { key: "global_harvest_enabled", label: "harvesting" },
      },
      {
        key: "auto_template_h1_regime_enabled", kind: "toggle",
        label: "Auto strategy reads the H1 trend",
        hint: "Channels set to Auto pick their template from the last 6 closed hourly bars (trending or ranging) instead of the 5-minute cache, which is empty unless adaptive management is on.",
      },
    ],
  },
  {
    title: "Risk governor",
    blurb:
      "The Tier-1 safety layer. It also takes over position sizing and adds its own pre-trade gates, which is why the give-back guard above is deliberately NOT behind it.",
    fields: [
      { key: "risk_governor_enabled", label: "Risk governor", kind: "toggle" },
    ],
  },
  {
    title: "Adaptive risk",
    blurb:
      "Sizes each source and strategy by its own record, the way a desk gives a trader more or less capital. The first switch only shows what it would do and changes no lot size. The second makes it size new trades.",
    fields: [
      {
        key: "adaptive_risk_observe_enabled", kind: "toggle", adaptive: true,
        label: "Adaptive risk (observe only)",
        hint: "Shows the size each source and strategy would have earned from its last 100 closed trades (full, half or a quarter, never more than now) and scores that rule on trades it has not seen. No order is sized by it.",
      },
      {
        key: "adaptive_risk_act_enabled", kind: "toggle", adaptiveAct: true,
        label: "Size new trades by it",
        hint: "Cuts the lot of each new automated trade to what its source and strategy has earned: full, half or a quarter. Never more than it would otherwise be, never under 0.01. A lot you type is not cut, nor is instant market entry or a template that sets its own lots. On your history this lost less, mostly by trading smaller; the choosing is not proven. Try it on demo first.",
      },
    ],
  },
];

/** Every key the tab can write, for the tests that count them. */
export const RISK_KEYS = RISK_GROUPS.flatMap((g) => g.fields.map((f) => f.key));
