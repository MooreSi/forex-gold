# Broker

**Living file — update when this domain teaches you something.**
Covers: `backend/src/services/broker/`, `services/health/`,
`mt5_bridge.py` (repo root), `mql5/`.

## What it is

The only code allowed to talk to MT5 — either through the `mt5_bridge.py`
HTTP subprocess (Mac, MT5 under Wine) or in-process on native Windows — and
to the companion MQL5 EA over a local TCP socket. It also owns credentials,
account facts (deposits, fees, performance), deal-history backfill, and the
watchdog/self-healer machinery that restarts a dead bridge and reclaims
EA-managed trades. Python is the "brain" (parsing, ML scoring,
direction/entry/SL/TP); the EA is the "hands" (broker-side SL/TP and
per-tick trail/partial ladder inside MT5's `OnTick`). Everything is
127.0.0.1-only.

## Where the code lives

- `mt5_bridge.py` (repo root) — the Wine-Python subprocess serving `/health`, `/tick/XAUUSD`, `/candles`, `/account`, `/positions`, `/history`, `POST /reconnect` on port 9000 (stdlib + `MetaTrader5` only)
- `mt5_symbols.py` (repo root, stdlib only) — the broker's own name for a symbol the app asks for (`SP500` -> `US500`, `XAGUSD` -> `XAGUSD.a`); used by the bridge's two candle reads, never for the trading symbol
- `services/broker/mt5_client.py` — async HTTP client for the bridge; all methods return None/empty on failure rather than raising
- `services/broker/mt5_native.py` — `NativeMT5Bridge`: imports `mt5_bridge.py` as a module on native Windows, same public interface, no HTTP
- `services/broker/bridge_process.py` — launching/recovering the bridge subprocess; `bridge_script_path()` pins the repo-root lookup
- `services/broker/watchdog.py` / `watchdog_loop.py` — single-cycle bridge health check + the 60s loop shell
- `services/broker/ea_bridge.py` — newline-delimited-JSON TCP link to the EA; `is_ea_healthy()`, `push_global_config()`, per-strategy dispatch decisions
- `mql5/ForexTraderBridge.mq5` — the EA: receives a fully-decided trade, places it with real broker-side SL, manages trail/partial ladder in `OnTick`
- `services/broker/ea_templates.py` — EA-native trade-management templates selectable per channel via `template:<name>` override
- `services/broker/repo.py` — broker SQL, including the pending-order fill/cancel lifecycle as single transactions
- `services/broker/credentials.py` / `credentials_repo.py` — MT5 credential storage (always in the demo DB, env-independent) and bridge credentials-file sync
- `services/broker/history_import.py` — backfill of closed positions from MT5 deal history; never sends anything to MT5
- `services/broker/fake_bridge.py` + `fake_market.py` — debug-mode stand-in (2026-08-11): full duck-typed surface of both clients (introspection-pinned), deterministic closed-form price curve / JSON scenarios (`tools/debug_scenarios/`), in-memory ledger with SERVER-SIDE SL/TP settle (the monitor defers a local SL crossing to the broker — a fake without settle deadlocks that path), `inject_error()` for rejection testing. No network code. NOT wired into `_make_bridge` — that 3-line seam edit is Simon-gated (local-debug-mode 020)
- `services/broker/deposits.py`, `mt5_performance.py`, `fees.py` — net deposits (1h cache), deal-history performance stats, platform-fee rate
- `services/health/self_healer.py` — 90s log scan for known recoverable patterns; restarts bridge / reconnects Telegram / restarts the monitor
- `services/health/log_events.py` — live-diagnostics feed of meaningful log events

## Constraints / must not change

- `broker/` is the only package allowed to talk to the MT5 subprocess and the EA.
- The watchdog never places/closes/modifies an order — it only reads health and toggles AutoTrading / restarts the bridge.
- `history_import.py` is backfill only — never sends anything to MT5.
- All native MT5 calls are serialized through a single `asyncio.Lock` (the `MetaTrader5` package is not documented as thread-safe).
- The EA and Python always run on the same machine; only 127.0.0.1 is ever used.
- DPM trades are never handed to the EA — DPM's continuous recomputation has no MT5-native equivalent.
- `is_running` and `get_inhibit_reconnect` in the watchdog loop must stay **callables** — a captured bool would keep the loop spinning after shutdown, or restart a bridge the user deliberately stopped.
- `bridge_script_path()` exists because the old inline `".."` walk failed *silently* (bridge never restarts); depth is pinned by `tests/core/test_bridge_process_relocation.py`.
- **Every change to `mql5/ForexTraderBridge.mq5` bumps BOTH `EA_VERSION` and
  `EA_VERSION_DATE`, in the same edit — and `#property version` beside them,
  which MQL will not let a `#define` stand in for.** They are the only way to
  tell a running build from a current one. `__DATETIME__` says when the `.ex5`
  was COMPILED, which says nothing about how old the source behind it was:
  compiling a three-week-old file stamps it with today. The version says what
  the source is, the date says when it last changed, and the pair is what the
  handshake (`ea_bridge/_version.py`, which greps `EA_VERSION` out of the repo
  copy on every connection) compares. A change that skips the bump makes the
  app report a stale terminal build as current — the exact failure documented
  at the top of `tools/deploy_ea.sh`, which cost a day of correct fixes
  against a build from three weeks earlier. Deploying is still two steps:
  `tools/deploy_ea.sh`, then compile in MetaEditor (F7).
- One-time MT5 terminal setup: Tools > Options > Expert Advisors must allow socket for 127.0.0.1, or `SocketConnect` always fails.

## Known things & gotchas

- **Symbol names are the broker's, not ours (2026-10-22).** Brokers add an
  account-type affix (`XAGUSD.a`, `XAGUSDm`, `#XAGUSD`, `US500.cash`) or use
  another name (`US500`, `DXY`, `USOIL`, `SILVER`, `GOLD`). The cross-asset
  peers were hardcoded to the owner's broker, so a customer's broker
  (EV-156MMIO7U6F, v0.613) served none and the sweep logged a retry every
  minute. The bridge's candle reads now look the name up once per broker
  server (`mt5_symbols.resolve`) and add a hidden symbol to Market Watch
  before reading it. An exact name is always used as-is. The **trading
  symbol is deliberately excluded**: a broker's gold variants differ in
  contract size, lots and stops, which is the order path -- docs/todo/broker/010
  phase 2, needs a demo session. A pair-shaped name is also checked against
  the broker's stated profit currency: `Silver_EU` passes on name alone.

- **Every MT5 time-range read speaks server time, ticks included (2026-09-30).** `copy_ticks_range` reads the datetimes it is given as the terminal's server time and stamps its ticks the same way, exactly like `copy_rates_range`; the tz-aware UTC datetimes the 2026-09-03 probe trusted do not change that. On the VPS (UTC+3) every tick read before this date came from three hours before the window asked for. The probe compared stamps with the request, which agree in either convention -- **check a time-range read by PRICE against the live quote, never by its own stamps.** `mt5_ticks.py` now shifts both ways by a measured offset (live quote stamp minus the clock, trusted only near a whole half hour). Consumers of the old reads: excursion backfill, `research_lab`, `ai_tuner` spread evidence, `entry_spread`, the backtest tick path. None is on the order path. Bars still come through `_get_candles_range`'s own correction, which trusts any quote age and is wrong while the market is shut. Since 2026-10-22 a peer's bars take that offset from gold's quote, not the peer's own, so a peer shut while gold trades (VIX, the S&P overnight) is stamped right; gold's own read, and any read while gold is shut, still has the gap. A peer is also put in Market Watch before every range read, since outside it MT5 serves cached bars with no error (engines README). docs/todo/reversal-engine/250.
- **Bumping `EA_VERSION` is a live change to a running account, not a source
  edit (2026-09-12).** The moment the repo's `.mq5` declares a version the
  chart's `.ex5` does not, three things happen on the owner's machine without
  anyone deploying anything: the top-bar EA badge goes stale
  (`ea_build_status`), **every EA Template order is refused** with
  "EA Template refused: the chart is running EA vX but this app ships vY"
  (`template_refusal_for_stale_ea`, bugs/033), and on the macOS/Wine bridge
  `ea_deploy.reload_decision` will **restart the MT5 terminal** once, as soon
  as the book happens to be empty — roughly two minutes with nothing managing
  anything. All three are correct behaviour: a template is managed entirely by
  the build on the chart, so running one against a replaced build is worse.
  The consequence for how we work is the point: **an unattended session must
  not commit a change to `mql5/ForexTraderBridge.mq5`.** It stops template
  trading on whatever account is running until someone is at the terminal for
  `tools/deploy_ea.sh` + F7. EA work is scheduled with the owner, in the same
  sitting as the deploy — see `docs/todo/bugs/041`, which is blocked on exactly
  this.

- **Boot never started the bridge on a Mac, and the watchdog hid it for
  months (2026-09-21, live, after a power cut).** `run._start_mt5_bridge`
  asked for a `WINE_PYTHON` environment variable on any non-Windows platform
  and returned `None` without it. Nothing in this repo sets that variable —
  not the launcher, not the installer, not `Start MT5 Bridge.command`, which
  invokes Wine with `C:\Python311\python.exe` as an *argument*, not as a
  single interpreter path. So the branch was unreachable and the log line
  "WINE_PYTHON not set — skipping bridge auto-start" was printed on every
  single Mac boot. It looked like a configuration notice. It was the bridge
  never starting.
  This was invisible while MT5 was already up: a normal app restart found a
  live bridge on 9010 and connected in under a second. The power cut removed
  that cover. The app started at 19:40:58 with nothing running, failed 186
  consecutive tick requests, and only recovered at 19:45:20 — the bridge
  watchdog's own restart path launched it, first try, with no `WINE_PYTHON`
  anywhere. Four and a half minutes of dead app, none of it necessary.
  Boot now uses `bridge_process.wine_bridge_launch()`, the exact function the
  watchdog restart uses, and skips the launch when something is already
  LISTENing on the bridge port — the Wine relaunch tears down wineserver and
  every child, so doing it to a healthy bridge would turn a restart into an
  outage. **Two spellings of one launch is how these drifted; there is now
  one.** Pinned by `tests/core/test_bridge_autostart_on_macos.py`.
  The delay itself is not a watchdog bug: `watchdog_loop` deliberately waits
  180s before its first check, then needs two failures 60s apart, because a
  genuine MT5 cold start takes up to ~150s and a false restart is worse than
  a slow one. That patience is correct. It was being spent waiting for
  something nobody had started.

- **Switching demo/live moved everything except MetaTrader 5, because the
  restart does not own the bridge (2026-09-22, live, owner's Mac).** The
  React port's `services/broker/environment.switch` writes the target
  account's credentials to `bridge_credentials.json`, re-points the database,
  persists `account_env` and restarts the app, on the stated reasoning that a
  restart rebuilds "every cached handle -- the runtime, the bridge, the
  engines". It rebuilds every handle *that process* owns. The bridge is a
  separate process, and `run._start_mt5_bridge` deliberately leaves one that
  is already LISTENing alone (the Wine relaunch tears down wineserver and
  every child -- see the boot gotcha above). The bridge reads its credentials
  exactly once, in `_connect`, so it outlived the restart on the old account.
  Measured: bridge and terminal up since 10:12, switch to live and restart at
  17:17, `config.yaml` reading `account_env: live` and the credentials file
  holding 29377272 on VantageMarkets-Live 6 -- and `GET :9010/account` still
  answering 26004592 on VantageMarkets-Demo. The header badge reports the
  BRIDGE, so it still read DEMO, which is what "the switch did nothing" looks
  like from the outside.
  The NiceGUI app never had this: `telegram/bot_infra.cmd_switch_env` told the
  running bridge to change account (`POST /credentials` ->
  `_apply_credentials`, which re-logs in on the existing connection and
  re-enables AutoTrading, which MT5 resets on an account switch). That call is
  what the restart replaced.
  `environment.align_bridge`, called from `app.startup` after the credentials
  file is synced, is the missing half: it compares the bridge's login against
  the configured environment's and re-points it only when they disagree. Three
  rules in it are the load-bearing part -- only on a genuine disagreement (a
  re-login costs a terminal round trip and resets AutoTrading, and every
  restart would pay it), never on silence (a cold MT5 answers nothing for up
  to ~150s; logging a guess in turns a restart into an outage), and the result
  is verified by reading the account back rather than trusting the reply.
  **Consequence worth stating: with `account_env: live`, a plain app restart
  now logs the terminal into the live account.** That is what the switch
  means, and the alternative is the half-switched state above -- but it is a
  boot that reaches a real account with nobody clicking anything. Pinned by
  `tests/broker/test_bridge_follows_the_switch.py` and the
  `TestAligningTheRunningBridge` block in
  `tests/broker/test_environment_switch.py`.

- **The running bridge process can be older than `mt5_bridge.py`, and it fails
  by 404 rather than by looking broken (2026-09-04, live).** The bridge had
  been up since 16:28:08 on 09-03; `/ticks` was added at 16:38 that same day
  in c919996. So `/tick`, `/candles`, `/account` and `/health` all answered
  200 while `/ticks` answered `{"error": "Unknown path"}` — a bridge that was
  healthy by every check the app makes, and stale in exactly one endpoint.
  `get_ticks_range` swallowed the 404 and returned `[]`, which the backtest
  page rendered as "No ticks returned — ensure the bridge is connected", and
  the diagnosis went to the Days field and the one-day range cap instead. A
  404 on a bridge endpoint has one cause — the process predates the endpoint —
  so `mt5_client.get_ticks_range` now raises with that diagnosis and the
  remedy (restart the bridge). Every other transport failure keeps the quiet
  empty list: this feeds a page button, not a trading path. **When adding a
  new bridge endpoint, remember the bridge must be restarted to serve it**;
  the app's own health check will not notice. Pinned by
  `tests/services/broker/test_ticks_range_stale_bridge.py`.
- **A `trade_closed` with no `close_price` is an observation, not an exit
  (2026-09-04, live, ticket 1935433548).** `HandleRestoreTrade` is the only
  sender that omits the field: on "hello" the app pushes its open EA-managed
  rows back with `restore_trade`, and a ticket the EA cannot select as a
  position is reported as `{"reason":"closed_while_disconnected"}` and nothing
  else. `float(msg.get("close_price", 0))` read that absence as an exit at
  $0.00, so `record_close` computed `(0 - 4478.35) x 0.1 x 100` =
  **-$44,783.50** on a 0.1-lot trade and wrote it to `net_pnl`,
  `realised_pnl` and `vantage_simulation_account.balance` -- then fed it to the
  daily-loss and give-back guards, which halt trading for the day. Telegram
  announced the loss. The broker had no closing deal for the ticket at all,
  which is why the History tab (built from MT5 deal history, not from DB rows)
  never showed the trade -- **absence from History is itself evidence that no
  broker close exists**. `_on_trade_closed` now asks the broker
  (`_broker_exit_price` -> `get_position_history`) whenever the price is
  missing or zero, uses the last closing deal's price, and records nothing at
  all when there is no closing deal: "the EA cannot see the ticket" and "the
  position is gone" are different facts, and only the broker settles the
  second. Pinned by `tests/services/broker/test_ea_close_without_a_price.py`.
  **Still open:** `record_close` itself has an `entry_price == 0` guard but no
  `close_price == 0` guard -- it is the frozen close path and wants owner
  sign-off plus a demo session.
- **The EA reaches remote machines on its own now (2026-09-04):
  `services/broker/ea_deploy.py`, called from `apply_update` once the pull has
  landed.** The pull already carried `mql5/ForexTraderBridge.mq5` to every
  machine -- it is in the repo -- but nothing copied it into a terminal's
  `MQL5/Experts`, so an EA change reached the app everywhere and the EA
  nowhere. `experts_dirs()` finds every terminal (Windows roaming profiles,
  CrossOver bottles, the MetaQuotes macOS wrapper), each copy is verified
  byte-identical and backs up what it replaces, and one unwritable terminal
  never costs the others theirs. It swallows its own failures by design: the
  app update has already succeeded by then, and a failed file copy leaves the
  machine exactly as it was.
  **The three limits are worth knowing before relying on it.**
  (1) *Compiling is Windows-only.* `metaeditor64.exe /compile` works
  headlessly there; under CrossOver it exits 0, writes no log and rebuilds
  nothing, so `compile_ea` refuses on macOS rather than reporting a build that
  never happened. Its exit code is never trusted anyway -- the check is
  whether the `.ex5` landed newer than the `.mq5`.
  (2) *The portable answer is to ship a compiled `.ex5` in `mql5/`* beside the
  source. Then no remote machine needs MetaEditor: the pull brings the binary,
  this drops it in, and the running EA picks it up. Compile once, in the same
  change that bumps `EA_VERSION`. A repo with no `.ex5` never deletes a
  terminal's locally compiled one.
  (3) *Attaching is not automatable* -- it needs a chart template at terminal
  start, there is no runtime API. **Restarting the terminal is the indirect
  route and is now wired up** (owner, 2026-09-04): MT5 restores its charts, and
  the expert with them. `core_ea_link_watchdog._maybe_reload_stale_ea` fires on
  the HEALTHY path -- the EA is alive and merely the wrong build -- with
  `ea_deploy.reload_decision` holding the guards: stale version *known* (None
  is not evidence), **zero trade slots in use** (a restart blinds management
  for ~2 min, which is cheap only when nothing is at risk; an unreadable slot
  count counts as busy), a bridge whose restart actually reloads the expert,
  not manually stopped, and **once per process** -- without that last cap a
  macOS machine that cannot compile reloads the same old `.ex5`, reports the
  same stale version, and restarts forever. Same lever the outage path has
  used since 2026-08-07, different trigger.
  **Two things still to verify on a live terminal**, neither checkable from a
  Mac: that MT5 reliably reloads a running EA when its `.ex5` changes on disk,
  and that an `.ex5` compiled on one terminal build runs on the others'.
  Pinned by `tests/services/broker/test_ea_deploy.py` and
  `tests/positions/test_app_update_deploys_the_ea.py`.
- **Global Harvest is a BASKET total, not a per-trade target (owner,
  2026-09-04, EA v1.06).** It used to close each position whose own floating
  profit reached the threshold, which is a different feature under the same
  name: six trades at $15 each is $90 of open profit that a $75 harvest never
  touched, and the on-chart panel's "at $75.00 profit per trade" was the only
  thing that said why. `CheckGlobalHarvest` now sums every position on the
  symbol and closes them ALL when the total is reached -- including any
  individually in loss, which is what banking a combined total means. Panel
  shows the live total against the threshold ("$12.40 / $75.00 combined (6)"),
  from the same `GlobalHarvestFloating()` the check uses, so the display cannot
  drift from the trigger. Account-wide mirror of the template-level
  `basket_harvest_threshold` (`core_equity_protect.check_basket_harvest`) and of
  `equity_protect` in the loss direction. **Not yet compiled or demoed.**
- **Secret files are restricted through `utils/file_perms.restrict_to_owner`,
  never `os.chmod` alone.** `chmod` does not restrict a file on Windows -- it
  toggles a read-only flag, the permission bits are ignored, and the file keeps
  whatever its parent directory grants. Four secrets were written that way and
  all landed `0o666` on Windows: the bridge credentials file (**the plaintext
  broker password**), the private CA key (**anyone holding it can mint a
  certificate the app trusts**), the credentials encryption key, and the
  licence. Found 2026-09-02 from a Windows CI run; fixed the same day once the
  owner confirmed Windows clients are in scope. The helper uses `icacls
  <path> /inheritance:r /grant:r <user>:F` -- **both halves matter**, since
  granting the owner without dropping inherited ACEs leaves everyone else's
  access untouched. It returns False rather than raising when it cannot apply
  the restriction, and every caller logs at ERROR naming what is exposed.
  `tests/utils/test_every_secret_is_restricted.py` fails if a new secret is
  written with a bare `chmod`. The real ACL is verified by a Windows-only test
  that runs on CI, because it cannot be verified on the Mac this is developed
  on.
- `services/broker/debug_guard.py` (2026-08-11, review C1): `TradingRuntime.__init__` passes `_make_bridge`'s pick through `reject_real_bridge_in_debug()` — a debug-mode boot that selected a real bridge class raises instead of logging into a live account behind the "no real orders" banner. **Consequence: a plain `FOREX_DEBUG_MODE=1` boot refuses until the Simon-gated seam wires the fake** (local-debug-mode 020); once the seam lands the guard simply never trips (pinned by `tests/runtime/test_debug_bridge_guard.py`). Bridge *selection* in `_make_bridge` is untouched.
- Timing constants: watchdog checks every 60s, restart cooldown 180s, startup wait 20s. Self-healer: 90s poll, 300s window, threshold 3 occurrences — deliberately below the watchdogs so it ignores one-off blips.
- Watchdog state is a caller-owned dict mutated in place; callers must seed it with the original loop's initial values.
- `watchdog.py` imports `monotonic` by name so tests can pin it — the real clock made the cooldown test pass only on machines up longer than the cooldown.
- EA heartbeat timeout is 8.0s; on EA silence, Python's handlers take management back for any trade marked `managed_by='ea'`.
- Every EA template field is re-sent on each open/pending call, so changing template values never requires an EA recompile.
- Global harvest config is checked against **every** open position on the symbol each tick — unlike the old per-template flag.
- **The EA only knows Global Harvest from `push_global_config()`.** Its copy is in memory, set on each "hello" and nowhere else unless something pushes. The NiceGUI card pushed after a save; the React port (2026-09-18) dropped that, and the VPS applying a Mac's synced proposal never pushed at all. So from 2026-09-18 a toggle reached both databases and no EA until it reconnected. Fixed 2026-09-29: `risk_settings_repo.update_risk_settings` pushes whenever `global_harvest_enabled` or `global_harvest_threshold_usd` actually changes, which covers local saves, sync applies and the Mac's mirror in one place. Pinned by `tests/core/test_global_harvest_reaches_the_ea.py`.
- **The EA harvests on EITHER trigger:** `if(profit >= tplHarvestThreshold || pipsHarvest)`. `harvest_pips` is therefore not a refinement of `harvest_threshold`, it overrides it — any positive value closes the trade at that many pips and the dollar threshold can never be reached. It shipped as **1.0** (migration 17's column default *and* `ea_templates.DEFAULTS`) while the EA implemented it assuming "0 = off, matches every template saved before this existed"; nothing had ever held 0, so an opt-in feature was live on every template. Found 2026-08-26 when a template set to harvest at $30 closed two trades at $1.40 each. Default is 0.0 now and migration 29 clears the 1.0 rows. **`harvest_pips` is still not exposed in any UI** — a user cannot see or change it.
- Lesson worth keeping: an EA-side default (`TplD(..., 0.0)`) is not the system's default. The value that reaches the EA is whatever the DB column and `DEFAULTS` carry, and those are set independently. When wiring a dormant template field, check what the existing rows actually hold before assuming the fallback applies.
- `mt5_client.py` deliberately promotes *sustained* tick failures from DEBUG to WARNING with wording the self-healer's regex matches.
- Tick cache TTL 1.0s; candle cache TTL 5.0s.
- MT5 candle timestamps come back on the broker's UTC+3 offset; signal timestamps are true UTC.
- In demo mode MT5 charges no commission, so the platform-fee rate is estimated from settings; live ECN uses the real deal `fee` field.
- `ForexTraderBridge.mq5` carries an explicitly **temporary** diagnostic heartbeat for the `scalp_runner` orphaned-trade investigation.

## Open questions

- The `scalp_runner` "silently orphaned trade" investigation is still open — the EA's diagnostic heartbeat is marked "remove once closed".


## Verified: the EA honours the template's TP ladder exactly (2026-09-10)

Checked against live partial closes on the demo account, because several demos
assume it and none of them had proved it from data:

| template | configured | observed |
|---|---|---|
| `30 TP1 SL50 and Trail` | tp1 40 pips / 70% | 4.00-4.08 pts, 0.07 lots |
| | tp2 50 pips / 10% | 5.01-5.13 pts, 0.01 lots |
| `GD Instituational - single` | tp1 30 pips / 10% | 3.00-3.05 pts, 0.01 lots |

**Gold is 10 pips to the point**, so `tp1_pips=40` is 4.00 points of price.
That conversion is the thing worth remembering: a template's numbers are pips,
everything in the logs and the trade rows is points, and the factor is ten.

The lot fractions come out of `tp1_pct`/`tp2_pct` applied to the base lot
(0.10 here), so 70% is 0.07 and 10% is 0.01. Both matched on every partial
close in a 24-hour window.

Variance of a few hundredths of a point is fill slippage, not drift.

**Why it is written down:** the SL of a template trade was investigated on
2026-09-08 on the assumption it had drifted, and it had not — the governing
template simply said `sl_pips=50`. Having the ladder checked against the config
once, from data, saves the next person that detour.


## The EA moves stops silently, and TP1 can arm the trail (2026-09-10)

Two things that make a live stop differ from the template's `sl_pips` with
nothing wrong:

**1. Nothing logs a stop move.** Traced on ticket 1977022272: opened with
`SL=4438.26`, the broker later reported `4431.23`, and neither the app log nor
the EA log carries a single line about it. If you are trying to work out why a
stop is where it is, the EA log will not tell you — compare the open line
against `/positions` instead.

**2. `tp1_trigger_level` arms the trail regardless of `trail_activation`.**
`GD Instituational - single` sets `trail_activation = 100` pips but also
`tp1_trigger_level = 1`, and the EA OR's them:

```cpp
if(!trailArmed) {
   int tplTrigLevel = TplI(t.tplCfg, "tp1_trigger_level", 0);
   if(tplTrigLevel > 0 && tplTrigLevel <= MAX_TPS)
      trailArmed = t.triggered[tplTrigLevel - 1];
}
```

So the trail starts once TP1 triggers, at 3 points of profit, not at the 100
pips the activation field suggests. Deliberate, added 2026-08-04: on
"Asian - Grid" the activation distance sat beyond the last defined TP, so the
runner never armed and every winner capped at the same ~$43.

**Consequence worth holding:** the risk on a trade that has cleared TP1 is
usually smaller than its `sl_pips`, so any analysis dividing by the ORIGINAL
stop distance is measuring the wrong denominator. See
[reversal-engine/020](../../../todo/reversal-engine/020-losses-exceed-the-stop.md).

## Execution cost is now measured (2026-09-11)

`services/trading/fees_sizing.calculate_fees` charges
`estimated_slippage_points` -- a CONSTANT from fee settings, default 5.0 -- to
every trade, and the spread it charges is whatever the caller passed in at
open. Nothing anywhere compared the price asked for with the price received.

`broker/tca.py` measures it: signed slippage against the decision price, the
spread quoted at both ends from `get_tick_at`, and the round trip as a
fraction of the stop that defined R. `tca_repo.py` stores one row per trade
in `execution_quality` (migration 40).

Two rules in it are worth keeping:

- **the round trip is HALF the spread at each end**, not a full spread twice.
  Buy at the ask, sell at the bid, measured against mid to mid.
- **unmeasured is not free.** Every field is None when the tick that would
  have priced it is gone, and `summarise` counts those separately instead of
  averaging them in as zero.

`ea_template_presets.py` holds built-in templates. `install()` creates the
row and binds it to nothing: a template assigned to no channel trades
nothing, which is what makes shipping one safe on a live account.

`mt5_bridge._get_ticks_range` now passes `flags`, `last` and `volume`
through. It always requested `COPY_TICKS_ALL`; it was dropping three of the
fields in a dict comprehension, which made any order-flow measurement
impossible. Whether this feed populates them is still unmeasured --
`market/order_flow.probe_feed` answers it.


## The two kinds of stale EA, and the one button (2026-09-20)

A terminal can be running the wrong EA in two different ways, and until now
only the first reached the screen:

* **Version mismatch.** The EA announces a different `EA_VERSION` from the
  one the repo ships. Certain: the binary is a different build. Badged amber
  since 2026-09-09. Fix: deploy the source, compile.
* **Source drift.** The version matches, but the `.mq5` was saved after the
  running build was compiled, so edits that never moved `EA_VERSION` are
  missing. This was logged from the start and **never badged**, so it showed
  green. Found on the owner's Mac: "EA v1.08 matches, but the source was
  modified 5951 min after this build was compiled". Fix: recompile only, since
  the terminal's source is already current.

Both are stale for the badge's purpose. `ea_build_status()` reports both and
keeps the detail apart, because the action differs. Drift is the weaker
signal (it fires on any saved edit, including ones that never reach a
terminal), so it is recorded on the bridge as `ea_source_drift_s` and
deliberately does **not** flip `ea_version_ok`.

### What the Install button can honestly do

`POST /api/settings/ea/install` copies the EA into every Experts folder it
finds, and then:

| | compile | who does it |
|---|---|---|
| `.ex5` committed in `mql5/` | not needed | nobody, the chart reloads it |
| Windows, source only | `metaeditor64.exe /compile` | the app |
| macOS/CrossOver, source only | impossible | the operator, F7 |

**MetaEditor cannot be driven headlessly under CrossOver.** It exits 0,
writes no log and rebuilds nothing, which is why `compile_ea` refuses on
macOS outright and why `_needs_compile` re-checks the `.ex5` mtime on Windows
rather than trusting the exit code. An endpoint that reported that compile as
a success would recreate the exact silent staleness the badge exists to end.

**Shipping a compiled `.ex5` beside the `.mq5` removes the manual step
everywhere**, which is what the owner chose on 2026-09-20. It costs one
compile per `EA_VERSION` bump, on a machine that can compile, committed with
the source change.

## A Windows install gets the latest EA by itself (2026-09-25)

Reported: a fresh Windows install did not install the latest EA. Three gaps,
all in `services/broker/ea_deploy.py` and its callers:

- **Nothing deployed at install or start.** The EA was deployed only after
  Update to latest, and even then `deploy_after_update` only COPIED the `.mq5`;
  MetaTrader runs the `.ex5`, and no `.ex5` is committed. Now
  `app._install_ea_at_startup` calls `ea_deploy.install_when_idle` on every
  start: on Windows, with **no trade slot in use**, it copies into every
  terminal and compiles each one whose build is missing or older than its
  source. Compiling makes an attached EA reload with the new build, which
  changes the rules managing any open position, so it waits for an empty book
  exactly as `reload_decision` does for a terminal restart; an unreadable count
  is busy. A terminal already current is not recompiled (that would reload the
  EA for nothing). macOS is untouched: nothing can compile there.
- **The Install button compiled only `targets[0]`.** A demo and a live terminal
  on one machine meant only one was rebuilt. `deploy()` now reports
  `needs_compile_targets`, and the button compiles every one.
- **MetaEditor was looked for only in `C:\Program Files\MetaTrader 5`.** A
  broker-branded MT5 is elsewhere. Each terminal's data folder holds
  `origin.txt` (UTF-16 with a BOM) naming its install folder; `_metaeditor_for`
  uses that terminal's own `metaeditor64.exe`, falling back to the old path.
- **A portable terminal's Experts folder was never written (2026-10-07, the
  owner's Mac).** The live terminal runs `terminal64.exe /portable` from
  `drive_c/Program Files/MetaTrader 5`, so its chart loads the EA from
  `MQL5/Experts` inside the install folder. `experts_dirs` globbed only the
  roaming profile, so Install updated a folder that terminal never reads, F7 in
  a MetaEditor bound to the roaming profile compiled that copy, and the chart
  stayed on v1.09 every time. The CrossOver glob now covers
  `drive_c/Program Files*/*/MQL5/Experts`, and the "press F7" step says to open
  MetaEditor with F4 from the terminal that has the chart. **Not covered:** a
  portable terminal under Windows `C:\Program Files` (not under `$HOME`).
  Pinned by `TestDiscovery::test_it_finds_a_portable_terminal_in_a_bottle`.

Pinned by `tests/services/broker/test_ea_deploy.py` (`TestFindingEachTerminalsMetaEditor`,
`TestInstallingWhenIdle`), `test_ea_installs_at_startup.py` and
`tests/api/routers/test_ea_install.py`. **Not yet run on Windows.**

**Verified on the owner's Windows VPS, 2026-09-26** (read-only, over WinRM):
the Vantage build installs to `C:\Program Files\Vantage Markets MT5 Terminal`,
its data folder's `origin.txt` names exactly that (UTF-16, BOM `FF FE`), and
`metaeditor64.exe` is there -- which is why the old `C:\Program Files\MetaTrader
5` lookup never found it. A compile of the v1.08 source in a scratch subfolder
of the same Experts tree, with the argv `compile_ea` builds, produced the `.ex5`
with "0 errors, 0 warnings" in ~7s -- and **MetaEditor exited 1 on that
success**, which is why `compile_ea` judges by the `.ex5` landing, never by
the exit code. The terminal's own `.ex5` was still the 2026-07-17 build: the
startup install had never run there, because every start crashed first (the
backfill below, platform domain).

## The Windows bridge finds and logs in to the terminal itself (2026-09-26)

Reported: on the Windows VPS the EA showed connected and the bridge never did.
Diagnosed on the VPS (Vantage demo) over WinRM:

- Every attempt logged `mt5.initialize() failed: (1, 'Success')`. No terminal
  path was saved, so the bridge only ever attached WITHOUT a path, which fails
  for the Vantage build (`C:\Program Files\Vantage Markets MT5 Terminal`) --
  while the Settings field promised "Blank means auto-detect" and nothing
  detected anything.
- With the path saved, the error became `(-6, 'Terminal: Authorization
  failed')`: `initialize(path=...)` was called without the account, and that
  terminal refuses the connection before `mt5.login()` is reached.

`mt5_terminal.py` (repo root, standard library only because the macOS bridge
runs it under Wine's Python) now owns the sequence: attach with no path first,
exactly as before; else the saved path, or the one install named by the
`origin.txt` files under `%APPDATA%\MetaQuotes\Terminal` (several installs is
deliberately "not found": the wrong one would open a second terminal); and
the account goes in that `initialize` call. `mt5_bridge.py` calls it, and adds
its own folder to `sys.path` because `mt5_native` loads it by file path.
The MT5 tab's CrossOver/Wine section ("How the bridge runs") now shows only
when `/api/settings/mt5` reports `platform: darwin`. Pinned by
`tests/broker/test_mt5_terminal.py`.

## The EA link can be timed now (2026-09-26)

Python never sent the EA a `ping`, though the EA has always answered one with
`pong`. `ea_bridge/_link_probe.py` (`EABridge.ping_ms`) sends one and times the
pong; `_dispatch` hands `pong` to it. The round trip is the local socket plus
the EA's 200 ms `OnTimer` poll, or longer while `OnTick` is busy managing
trades: the same wait an order handed to the EA sits behind. No EA change was
needed. Used by Settings > Latency; see the platform domain file. The MT5 log
parser behind `tools/order_latency_report` moved to
`services/diagnostics/broker_exec_log.py` so the dashboard reads the same
numbers.

## The Dashboard's Fill cost card (2026-09-27)

`broker/fill_cost_report.py` summarises `execution_quality` over 14 days for
the Dashboard (`GET /api/fills/cost`): median / p75 / p90 round trip, median
slippage and the share that went against us, median spread, cost as a share
of the stop, and the six most-used strategies. Unmeasured fills are counted
in `unmeasured`, never averaged in as free; an empty window is None, never 0.
On the demo install at the time: 668 fills, median round trip 0.93 pts, p90
2.23, 66% of fills slipped against us, spread 0.22.

### The card follows the node that trades (2026-10-02)

`execution_quality` is in the trader's own database, so on the Mac with the VPS
trading the card used to show the Mac's fills. `cluster/peer_reports.py`
now routes it (and the GEX card): `trader_is_peer()` (a VPS host is configured,
no sync server runs here, `active_trader` is the VPS) sends the Mac's request
as `MSG_PEER_REPORT` and the VPS answers from its own database
(`sync/_peer_report_sync.py`). The answer carries `node: "remote"|"local"` and
the card badge says which. **No fallback to the Mac's own data**: a VPS that is
trading and unreachable returns HTTP 503 with the reason, because showing the
Mac's fills there is the misreport this fixes. The VPS looks the name up in the
fixed `REPORTS` table and checks the arguments; an older VPS never answers and
the card says it may be running older code. Pinned by
tests/core/test_peer_report_over_sync.py.

## After a VPS reboot, MT5 came back with AutoTrading off (2026-09-28)

The owner's VPS went offline at 20:14 on 2026-09-27 and was restarted from the
provider's panel. From the first order after it returned (01:19) until
somebody switched AutoTrading on (between 08:24 and 08:43), **every order the
Mac forwarded was rejected by MT5** with "AutoTrading is disabled": 21 Reversal
Engine executions and 3 pending Telegram signals abandoned after 3 attempts
each. The rejections reached the Mac only as log warnings.

**Why the watchdog missed it:** it re-enabled AutoTrading only on a
disconnected -> connected transition, and a bridge that is connected from its
first check (180 s after start) never makes one.

**Fixed the same day (owner: "make it auto-enable AutoTrading and alert"):**
`broker/autotrading_guard.py`. On every healthy watchdog check,
`trade_allowed: False` -> `enable_autotrading` (at most every 300 s; it reads
`trade_allowed` before each click, so a terminal already on is never toggled
off) and one Telegram alert per episode saying whether it worked.
`trade_allowed: None` (terminal could not be asked) is never acted on. The
VPS's forwarded-order handlers (`_handle_signal_order`,
`_handle_market_order`) pass MT5's rejection to `note_order_rejection`, which
alerts at most every 600 s. It runs on every node, so a Mac's own MT5 is kept
on too. Nothing changes what an order does; a rejected order is still
rejected. Pinned by `tests/broker/test_autotrading_guard.py`. **Not yet seen
switching a real terminal back on**: the click itself is the existing
`_try_enable_autotrading`, used by `/restartbridge` and the reconnect path.

## An order MT5 has sent but not heard back about (2026-09-29)

Demo account 26004592: Vantage-Demo stopped answering trade requests, and
the Trade tab showed market BUYs in state **started** with volume `0.02 / 0`
and "market" where a price would be. That is an order MT5 has checked and
sent, with no accept, fill or reject from the server yet. MT5 waits 3 minutes
on each request (`[Request timeout]` in the terminal log, at exact 3-minute
spacing) and queues the next one behind it. The EA's `trade.Buy` blocks for
the same 3 minutes, then reports `trade_open_failed` and forgets the trade,
even though the order can still fill afterwards. Every EA "link lost" on the
VPS that day was the EA blocked in one of these sends: the link dropped about
10 s after each send and came back 165-181 s later.

Such an order is neither a position nor a deal, so until then every broker
read the app made said "no trace". `mt5_orders.py` (stdlib-only sibling of
`mt5_bridge.py`, like `mt5_terminal.py`) reads the terminal's order list:
`/orders` on the HTTP bridge, `get_orders()` on `MT5BridgeClient`,
`NativeMT5Bridge` and `FakeMT5Bridge`. `None` means it could not be read. A
bridge process started before `/orders` existed answers 404, which the client
also returns as `None`: **restart the Mac's MT5 bridge after updating**, or
placeholders stop auto-expiring (they are kept, not lost). The state is
passed through as MT5's number rather than interpreted. Callers only ask
whether MT5 still holds an order for a trade. **Still unmeasured:** that
`orders_get()` returns an order in the started state. The Trade tab listing
it is the evidence. Check on demo. Pinned by
`tests/broker/test_bridges_list_orders.py`.

### Restarting the bridge from Settings > MT5 (2026-09-29)

Settings > MT5 > Restart bridge runs the same `start_bridge_process` as the
watchdog and Telegram's `/restart_bridge`. On a Mac that tears down the whole
Wine session, so the MT5 terminal and the EA restart too. That's why the
button asks first. Windows with the in-process bridge only reconnects, and a
changed `mt5_bridge.py` loads there on the next app restart. The button judges
success by `get_bridge_health()` (`bridge_process.restart_and_wait`, 45 s,
one restart at a time).

**Known wrong, left alone:** `bot_infra.cmd_restart_bridge` waits for port
**9000**. The Mac's bridge is on 9010 and the in-process bridge has no port,
so `/restart_bridge` reports "port 9000 not bound after 36s" even when the
restart worked. `tests/core/test_bot_commands_infra_surface.py` pins that
wording, so fixing it needs the owner's say. Pinned for the button by
`tests/services/broker/test_restart_bridge_from_settings.py` and
`BridgeRestartSection.test.tsx`.

## Off Windows the repo's EA source is still copied at start (2026-10-01)

Reported: the dashboard said the chart ran v1.08 and the app shipped v1.09, and
MetaEditor on the Mac only had v1.08 to compile. `install_when_idle` returns
`NOT_WINDOWS` off Windows (nothing can compile), and the only other copy
happened after "Update to latest", so a checkout edited or pulled by hand never
reached the terminal's Experts folder. `app._install_ea_at_startup` now calls
`deploy_after_update` when, and only when, the result is `NOT_WINDOWS`. The copy
is inert (it changes nothing that runs until someone compiles) so it needs no
empty-book wait; a busy book on Windows still triggers nothing. Compiling stays
Windows-only. Pinned by `tests/services/broker/test_ea_source_syncs_off_windows.py`.

- **Closes walk the filling modes on retcode 10030** (`mt5_fill.py`,
  2026-10-05). IOC first, then RETURN, then FOK, only on 10030 (nothing
  executed); no answer is never resent. Opening already did this.
- **EA v1.10** (2026-10-05): PollSocket restarts its 10 s silence clock after
  a late poll (> 3 s on a 200 ms timer), because OrderSend blocks the EA's only
  thread and the app only answers the EA's own pings. Not compiled or demoed
  when written; the app calls a v1.09 chart stale until it is.
- **`get_tick_at` answers with the first tick of the next hour** on the Mac's
  terminal in every logged case (bugs/052 addendum). Do not trust a
  historical tick from it without checking its `time`.

## A hung tick read froze the bridge into a restart loop (2026-10-19)

Reported as "MT5 keeps crashing". It was not crashing: its journal shows clean
starts and logins, and no errors. The app was killing it, 46 times between
15:13 and 17:45 on the owner's Mac (demo account).

- **Trigger.** At 15:11:13 MT5 switched to a "better access point" (AS03 to
  AS01) and logged `connection to VantageMarkets-Demo lost`. It was
  re-authorised a second later. From that second, `copy_ticks_range` never
  answered again, for any window, even 60s from that morning. Bars, account and
  positions kept answering in milliseconds. The reversal evidence store's last
  `bridge tick range` row is 14:11:14 UTC, the same second.
- **A hung native call freezes the whole bridge, `/health` included.** The
  bounded `/health` (1s lock wait) still timed out at 6s, and the bridge used 0%
  CPU while it was frozen, so it was blocked rather than busy. Our best guess is
  that the MetaTrader5 package holds the GIL while it waits. Nobody has proved
  that.
- **The loop.** `evidence/runtime.py` asks for a tick range every 30s, so every
  fresh terminal froze within a minute. The watchdog then tore Wine down. The
  self-healer, on its own clock, counted the dead terminal's tick failures still
  in its 5-minute window and restarted it again. At 17:19 they did it 10s apart.
  Each teardown also leaves two `winedevice.exe` behind (about 60 by 17:30).
- **Fixed.** `MT5BridgeClient.get_ticks_range` now pauses tick-range reads after
  a read times out or its caller gives up. The pause is 5 minutes and doubles up
  to an hour while reads keep hanging. During the pause the client returns the
  `[]` that any failure already returned. `get_tick_at` (`copy_ticks_from`)
  hung the same way. The first fix missed it, and the fill-cost and
  entry-spread reports kept freezing the bridge, so it shares the same
  pause. `TradingRuntime.start_bridge_process`
  records `_bridge_restarted_at`. The self-healer gives any restart the same
  330s grace that a boot gets, and it never restarts a bridge the user stopped.
  It also skips the restart when a recovery line (`bridge tick fetch
  recovered`, `bridge is back online`) comes after the last failure in the
  window. On the evening of the 19th it restarted already-recovered bridges
  four times, 20 to 30s after they recovered.
  Each pause expiry still meant one hung read and a 60-70s freeze that
  cleared by itself, but the healer restarted it 31s in (21:22). The client
  now records the hang (`tick_read_hung_recently`, `TICK_HANG_HOLD_S` =
  120s), and the watchdog and healer both wait that long before restarting.
  Pinned by `tests/broker/test_a_tick_hang_is_waited_out.py`,
  `tests/broker/test_a_hung_tick_read_pauses_tick_reads.py`,
  `tests/core/test_bridge_restart_is_recorded.py` and
  `TestItDoesNotFightTheWatchdog`.
- **App restarts needed a manual bridge restart (2026-10-20).** At 06:57 the
  new app sent four tick-history reads together. In the bridge they queued
  behind `_mt5_call_lock` and hung about 65s each, so the bridge was frozen
  for over four minutes. A fresh client also started with no pause. Now one
  tick-history read is in flight at a time (`_tick_read_lock`), and a
  waiter re-checks the pause before sending. The runtime's client keeps the
  pause in `DATA_DIR/tick_history_pause.json` across restarts, and the cap
  is 6h instead of 1h. Overnight that meant a stall every hour; now it is
  at most four a day while the history stays broken.
- **Still open.** Why `copy_ticks_range` stopped answering after the
  access-point switch. Moving `202610.tkc` aside did not help (20:40). MT5 made
  a fresh 1.7KB file, the read still hung, and there was no network traffic,
  so this is not a slow re-download. The next suspect is AS01 itself. Every
  session since 15:11 has connected through it, and AS03 served ticks before. The
  original file is kept as `202610.tkc.bak-20261019`. `mt5_bridge.py` was not changed. It is a
  money surface and needs a demo session.

## Why the Fill cost card is empty with the VPS trading (2026-10-21)

The card already asks the VPS (`node: "remote"`), and the VPS answers "0
measured fills in 14 days". The routing is fine. `execution_quality` is
written by the Reversal research study (`research_lab.measure_costs`), which
runs from its button and nightly at 22:00 London (`study_schedule.py`). The
nightly run skips any node where `is_remote_node()` is true, a gate older than
the engines' move to the trading node, so it measures the Mac's idle ledger
every night and never runs on the VPS. The Mac's 793 measured fills all stop
on 2026-10-12, the day the VPS took over.

**Fixed 2026-10-22 (owner: "run the nightly study on the vps unless the
active node is the local node").** `study_schedule.py` now gates on
`node_roles.is_active_trader_node()` instead of `is_remote_node()`, so the
nightly study (and with it the fill-cost measurement) runs on whichever node
trades. 22:00 London is the daily settlement break all year: London time
moves with New York's clock change. A separate always-on fill-cost loop was
written and withdrawn on 2026-10-21: outside that break, a hung tick read can
freeze the trading bridge for 60-70s, and `mt5_native.get_tick_at` has no
pause at all.

**The "no trustworthy server-time offset" warning is logged once an hour, not per call (2026-10-21).** A Windows client logged it 401 times in about two hours (the evidence collector reads every 30s while the market is shut), enough to fill the 500-line tail the admin console's Diagnostics shows. `mt5_ticks.read_range` still returns None every time; only the log line is throttled (`_REFUSAL_LOG_EVERY_S`, cleared by `reset_offset_cache`). Pinned by `tests/broker/test_offset_refusal_is_logged_once.py`. Two findings from the same review were left alone on purpose: the Mac's 6-hourly tick-range hang is the designed back-off from the 2026-10-19 broker fault (a probe every 6h costs one ~60s stall, and no read has been answered since), and 19 `unknown` signals from 2026-09-28 to 09-30 sit in the hourly reconcile warning because closing them is a signal-lifecycle decision for the owner.

**The bridge's connect error is logged once per message every 10 minutes, not per attempt (2026-12-10, admin console diagnostics).** A Windows client on v0.617 with no MT5 account saved logged "No credentials configured" 2,828 times in 55 minutes: `_ensure_connected()` calls `_connect()` from every HTTP request and the 250 ms tick pump, and each failed attempt logged ERROR. It filled the whole diagnostics window. `mt5_terminal.log_connect_error` now logs a message at ERROR the first time, again after `CONNECT_ERROR_LOG_EVERY_S` (600 s), and at DEBUG between; a different message is logged at once, and a successful connect clears it. `_last_error`, which the dashboard shows, is still set on every attempt. Lives in `mt5_terminal.py` because `mt5_bridge.py` sits at its LOC ceiling. Pinned by `tests/broker/test_bridge_connect_error_is_logged_once.py`.
