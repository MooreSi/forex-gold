"""Limit Runner (STRATEGY_LIMIT_RUNNER) placement -- the only strategy that
places a genuine broker-side pending order (BuyLimit/SellLimit via the EA)
instead of waiting for price to re-enter a zone and then filling at market.

Triggered exclusively by parse_limit_order_signal()'s "BUY/SELL [LIMITS]
GOLD @ high/low AREA" message layout (signal_parser.py), which
classify_and_parse() checks for ahead of every channel's own configured
parser_format -- so this fires for any channel, format-matched only, per
the explicit design decision behind this feature (2026-07-22).

Split entry/management (2026-07-28): the *entry* mechanic above is what's
format-triggered -- a genuine resting BuyLimit/SellLimit at the near zone
edge, which no other strategy can express (every other strategy waits for
price to re-enter the zone and then fills at market). The *management* of
the resulting position is a separate question, and a channel that has an
explicit strategy override configured (Trading > Strategy > Channel
Strategy) now keeps that override's TP ladder / BE / trail rules once the
order fills, instead of being silently forced onto Limit Runner's own
ladder. Raised live: GOLD DIGGERS INSTITUTIONAL is set to Signal Climber,
but every "[LIMITS]"-formatted message on it was executing and managing as
Limit Runner, whose payoff profile on that channel is upside-down (avg
loss ~2x avg win over 34 closed trades). Channels with no override are
unchanged -- still pure Limit Runner, since there is no configured intent
to honour and the global Active Strategy is not a per-channel decision.

This mirrors what Reversal Engine's own LIMIT ORDER toggle already does
(reversal_engine_live_execute.py) -- place_pending_order() has always
taken an explicit `strategy` and stored it on vantage_pending_orders, and
_on_pending_order_filled reads it back to stamp the filled trade row, so
the EA manages the fill under that strategy's branch with no extra
protocol work. EA Templates are handled earlier still (engine.py's
dispatch) and never reach here.

Requires the EA bridge to be connected and healthy: unlike every other
strategy's open_trade() handoff, there is no Python-bridge fallback for a
genuine pending order -- if the EA is unavailable, this signal is skipped
with an explanatory skip_reason rather than silently falling back to a
different (misleading) execution model. The message still gets recorded in
vantage_tg_signals either way, same as every other skipped signal.

Entry Realignment (Parsing > Logic Keywords, off by default): if the
market has already moved through the signalled zone by the time this runs,
a resting BuyLimit/SellLimit at the near edge of that zone is no longer a
valid broker price -- root-caused live 2026-07-23 (GOLD DIGGERS
INSTITUTIONAL tg_id=24828, rejected "Invalid price" because gold had
already rallied through the zone a full minute before the signal was even
posted). When enabled, that case enters at market instead and shifts SL/
TPs by the breach delta, preserving the signal's original risk and R:R
distances rather than losing the trade outright.
"""
from __future__ import annotations

import asyncio
import json
import logging

from backend.src.services.risk import evidence_sizing
from backend.src.services.risk import governor as _gov
from backend.src.services.risk import lot_sizing
from backend.src.services.risk import pause_message
from backend.src.services.risk.schedule import check_trading_schedule
from backend.src.services.signals import contradiction_review as _review
from backend.src.utils.news_calendar import check_news_blackout
import time
import uuid
from typing import Any, Awaitable, Callable

from backend.src.db import database as db_module
from backend.src.services.broker.ea_bridge import StoodDownError
from backend.src.services.trading import entry_realignment as _entry_realignment
from backend.src.services.trading import trade_repo
from backend.src.services.positions.core_closed_market_queue import queue_closed_market_limit, should_queue
from backend.src.services.risk.strategy_params import get_strategy_params
from backend.src.services.trading import template_levels as _template_levels
from backend.src.services.trading.open_trade import resolve_template_tps
from backend.src.utils.models import CONTRACT_SIZE, MAX_TP, STRATEGY_LIMIT_RUNNER

log = logging.getLogger(__name__)

# MT5 GTC-with-expiration. Was 240 (4h), copied from the Python-simulated
# zone-wait signals' own pending-expiry convention (core_pending_signal_
# activation.py) -- but that comparison doesn't hold: those signals get
# re-validated (ML gate + momentum/exhaustion check) at the moment they'd
# fire, while a genuine broker-side pending order has no such moment at all
# -- MT5 fills it directly the instant price touches, with no round-trip
# back to Python (see core_pending_order_revalidation.py, which now
# periodically re-checks resting orders against current conditions and
# cancels on invalidation -- the TTL is a backstop for that, not the only
# safety net, but shouldn't be the same 4h a re-validated signal gets away
# with). Matches Reversal Engine's own limit-order toggle and ORB/IVB's
# existing (already-shorter) convention.
_DEFAULT_EXPIRE_MINUTES = 60


def _limit_runner_pcts(n: int, tp_open: bool, params: dict) -> list[float]:
    """Split evenly across `n` numeric TPs. If the signal carried a literal
    "TP OPEN" line, reserve runner_reserve_pct for the permanently-open
    runner leg (the ladder handler's close_full_on_last=False then leaves
    that share open indefinitely once the last numeric TP closes its own
    slice); otherwise split the full 100% (the last TP closes everything
    remaining regardless of its own pcts entry -- see run_tp_ladder)."""
    if tp_open:
        reserve = min(max(float(params.get("runner_reserve_pct", 25.0)) / 100.0, 0.0), 0.95)
        each = (1.0 - reserve) / n
    else:
        each = 1.0 / n
    return [each] * n


def _resolve_management(
    channel_name: str, n: int, tp_open: bool,
) -> tuple[str, list[float], int, str | None]:
    """Decide which strategy manages this position once the resting order
    fills, and with what ladder shape.

    Returns (strategy, pcts, be_at_pos, trail_mode).

    Default is Limit Runner's own even split -- unchanged for any channel
    with no configured override. When the channel HAS an explicit override
    (not 'auto', not an EA Template -- templates never reach this module,
    engine.py dispatches them first), that strategy manages the fill:
      * ladder-shaped strategies (Signal Climber, Reversal Runner, Adaptive
        Runner 1/2) contribute their own pcts/be_at_pos/trail_mode from the
        shared tables in core_open_trade.py, so a tuning change there
        applies here automatically with no MQL5 rebuild;
      * any other strategy gets inert placeholders, exactly as
        reversal_engine_live_execute.py's limit path already does -- its EA
        management branch (ManageConservativeLike etc.) never reads
        t.pcts/t.beAtPos at all.

    A literal "TP OPEN" line still reserves runner_reserve_pct regardless of
    which strategy manages the fill: the reserve is a property of the
    *signal*, not of the ladder, so an override strategy's table is scaled
    down to leave the same permanently-open share Limit Runner would have.
    """
    params = get_strategy_params(STRATEGY_LIMIT_RUNNER)
    default = (
        STRATEGY_LIMIT_RUNNER,
        _limit_runner_pcts(n, tp_open, params),
        max(int(params.get("be_at_pos", 1)) - 1, 0),
        None,
    )

    from backend.src.services.risk.schedule import effective_channel_strategy
    try:
        override = effective_channel_strategy(channel_name)
    except Exception:
        return default
    if not override or override == "auto" or override == STRATEGY_LIMIT_RUNNER:
        return default

    from backend.src.services.broker.ea_templates import is_template_override
    if is_template_override(override):
        # Reachable since limit-orders/010: a "[LIMITS]" message on a
        # SINGLE-mode template now rests here instead of executing at market,
        # and the template manages the fill. (A GRID template still never
        # reaches this module -- it stages its own legs, and scan_messages.py
        # routes it away.)
        #
        # The template supplies its own stop, ladder and sizing above; what it
        # needs from here is only the strategy stamp, which goes onto
        # vantage_pending_orders and is read back at fill time to decide how
        # the position is managed. A wrong value there mismanages the trade
        # silently, which is the whole reason place_pending_order takes it
        # explicitly.
        #
        # pcts/be_at_pos are Limit Runner's shape, not the template's: the EA
        # manages a template entirely from its tpl_* fields and never reads
        # t.pcts/t.beAtPos on that branch, exactly as this function already
        # hands inert placeholders to every other non-ladder strategy. They
        # still carry the TP OPEN reserve, because the reserve is a property
        # of the SIGNAL rather than of the ladder -- see the docstring above
        # -- so a runner leg survives whichever branch ends up reading them.
        return (
            override,
            _limit_runner_pcts(n, tp_open, params),
            max(int(params.get("be_at_pos", 1)) - 1, 0),
            None,
        )

    return management_shape(override, n, tp_open, params)


def management_shape(
    strategy: str, n: int, tp_open: bool, params: dict,
) -> tuple[str, list[float], int, str | None]:
    """(strategy, pcts, be_at_pos, trail_mode) for a non-template strategy
    managing a resting order's fill. Shared with the Limit Order dialog
    (manual_limit_order), so the two routes cannot shape one strategy two
    ways."""
    override = strategy
    from backend.src.services.trading.open_trade import (
        _EA_LADDER_PCTS, _EA_LADDER_BE_AT_POS, _EA_LADDER_TRAIL_MODE,
    )
    if override not in _EA_LADDER_PCTS:
        return override, [1.0], 0, None

    table = _EA_LADDER_PCTS[override]
    pcts = list(table.get(n, table[max(table)]))
    if tp_open:
        reserve = min(max(float(params.get("runner_reserve_pct", 25.0)) / 100.0, 0.0), 0.95)
        pcts = [p * (1.0 - reserve) for p in pcts]
    return (
        override,
        pcts,
        _EA_LADDER_BE_AT_POS[override],
        _EA_LADDER_TRAIL_MODE.get(override),
    )


def _template_for_channel(channel_name: str) -> dict | None:
    """The SINGLE-mode EA Template governing this channel, or None.

    Grid templates return None on purpose: they never reach this module (see
    scan_messages.py's routing), and returning one here would apply a grid's
    geometry to a single resting order. Any lookup failure is also None -- the
    order then rests on the signal's own levels, which is the behaviour this
    module had before limit-orders/020 and a safe answer to "I could not read
    the template".
    """
    from backend.src.services.broker import ea_templates as _tpl_mod
    from backend.src.services.risk.schedule import effective_channel_strategy
    try:
        override = effective_channel_strategy(channel_name)
        if not _tpl_mod.is_template_override(override):
            return None
        if _tpl_mod.is_grid_template(override):
            return None
        return _tpl_mod.get_ea_template(_tpl_mod.template_name_from_override(override))
    except Exception:
        log.warning("[LimitRunner] could not resolve the template for %r", channel_name)
        return None


async def handle_limit_order_signal(
    parsed: dict,
    tg_id: str,
    channel_name: str,
    source_label: str,
    rs: dict,
    sess_ok: bool,
    per_signal_skip: bool,
    per_signal_skip_reason: str,
    skip_reason: str,
    get_trading_balance_fn: Callable[[], Awaitable[float]],
    suggest_lot_size_fn: Callable[[float, float, float, float], float],
    bridge: Any = None,
) -> dict:
    """Places a genuine pending limit order via the EA for a parsed
    "BUY/SELL [LIMITS] GOLD @ high/low AREA" signal. Returns
    {'skip_reason': str} -- there is no 'executed'/'exec_lot'/'exec_price'
    equivalent since nothing has filled yet; the caller's Telegram alert
    reports the placement (or skip) via skip_reason, same as the existing
    "signal queued, will auto-activate" wording used by the zone-wait path
    for every other strategy. (Entry Realignment is the one exception --
    it genuinely fills at market, but still reports purely via skip_reason
    to avoid touching the caller's alert-building logic.)

    `bridge` (the HTTP MT5 bridge, for get_tick()) is only used by Entry
    Realignment's breach check; every other path ignores it. None is a
    valid value -- realignment then simply can't fire.
    """
    if not sess_ok:
        # Queue Closed Market Limits -- only for a genuine weekend close, not
        # for a session the user deliberately switched off (should_queue
        # checks is_weekly_market_closed itself). Queued here rather than at
        # the call site so the market-closed EA-health check below, which
        # would also fail with the terminal down over a weekend, can't reject
        # the signal before it ever reaches the queue.
        if should_queue(rs):
            if queue_closed_market_limit(tg_id, channel_name, source_label, parsed):
                return {"skip_reason": (
                    "Market closed — limit order queued, will be placed automatically "
                    "when the market reopens."
                )}
            return {"skip_reason": "Market closed — limit order already queued."}
        return {"skip_reason": skip_reason}
    if per_signal_skip:
        return {"skip_reason": f"Auto-eval declined signal: {per_signal_skip_reason}"}

    # A trading pause (daily goal, daily loss, give-back, manual) stops every
    # automated entry. This route reaches the broker without passing through
    # open_trade, where the pause is enforced, so it asks here -- ahead of the
    # resting order AND the Entry Realignment market fallback below (owner,
    # 2026-10-05: the daily goal was reached and trades kept opening).
    if await db_module.to_db_thread(_gov.is_trading_paused):
        _why = _gov.halt_reason()
        log.warning("[LimitRunner] tg_id=%s not placed — trading paused%s",
                    tg_id, f": {_why}" if _why else "")
        _pause = pause_message.current_pause() or (0.0, _why)
        return {"skip_reason": pause_message.limit_not_placed(*_pause)}

    # The Trading Schedule (windows, per-window and daily profit targets) and
    # the news blackout, the two gates scan_auto_execute.py carries beside the
    # trend gate below. This route never passes through it, so 13 orders were
    # placed over the day's target on 2026-09-16 and one that filled was
    # force-closed at a loss (bugs/064). Ahead of both exits.
    _sched_ok, _sched_reason = check_trading_schedule(source=channel_name)
    if not _sched_ok:
        log.info("[LimitRunner] tg_id=%s blocked by Trading Schedule: %s", tg_id, _sched_reason)
        return {"skip_reason": f"Limit order skipped — Trading Schedule: {_sched_reason}"}
    _news_ok, _news_reason = check_news_blackout()
    if not _news_ok:
        log.info("[LimitRunner] tg_id=%s blocked by news blackout: %s", tg_id, _news_reason)
        return {"skip_reason": f"Limit order skipped — {_news_reason}"}
    # Contradiction review (handover 041): off unless ticked.
    _cr_ok, _cr_reason = await _review.review_source(
        rs, bridge, channel_name, str(parsed.get("direction") or ""))
    if not _cr_ok:
        log.info("[LimitRunner] tg_id=%s blocked: %s", tg_id, _cr_reason)
        return {"skip_reason": f"Limit order skipped — {_cr_reason}"}

    from backend.src.services.broker import ea_bridge as _ea_mod
    _ea = _ea_mod.get_instance()
    if _ea is None or not _ea.is_ea_healthy():
        return {
            "skip_reason": (
                "Limit order skipped — EA not connected. Pending orders require "
                "a live EA bridge; there is no Python-bridge fallback for this strategy."
            ),
        }

    direction  = parsed["direction"].upper()
    entry_low  = float(parsed["entry_low"])
    entry_high = float(parsed["entry_high"])
    # A pending order needs a real stop -- it sizes the lot (suggest_lot_size
    # below) and is sent to the EA with the order. Reported rather than
    # raised: float(None) used to throw TypeError out of the caller's scan
    # loop (2026-08-05). Nothing should reach here without one now (see
    # core_logic_keyword_triggers.apply_sl_parsing_override), but a signal
    # replayed from the closed-market queue can predate that.
    if parsed.get("stop_loss") is None:
        return {"skip_reason": "Limit order skipped — signal has no Stop Loss."}
    stop_loss  = float(parsed["stop_loss"])
    tps = {n: float(parsed[f"tp{n}"]) for n in range(1, MAX_TP + 1) if parsed.get(f"tp{n}") is not None}
    if not tps:
        return {"skip_reason": "Limit order skipped — signal has no TP levels."}

    tp_open = bool(parsed.get("tp_open"))

    # Near edge of the quoted AREA -- the price side reached first as the
    # market approaches the zone from outside it (BUY: top of the zone,
    # SELL: bottom), same boundary price_in_entry_range() already treats as
    # "in zone" for the Python-simulated path (core_scan_messages_auto_execute.py).
    price = entry_high if direction == "BUY" else entry_low

    # ── EA Template levels (limit-orders/020) ────────────────────────────
    # Since 010, a "[LIMITS]"-shaped message on a SINGLE-mode template channel
    # routes here instead of executing at market. The keyword decided the
    # entry mechanic; the template decides everything else about the trade --
    # its stop, its ladder and its size -- exactly as it would on a market
    # fill. Without this the order would rest and then fill under Limit
    # Runner's own even split and the generic risk_per_trade_pct, ignoring the
    # template entirely: the same mismatch bugs/023 found on the IME path.
    #
    # **Measured from `price`, not from the tick.** A template states
    # distances; a resting order fills where it rests, which may be an hour
    # and many points from the current market. Owner decision 2026-09-10
    # (docs/todo/limit-orders/QUESTIONS.md #1). Live that gap was 13.74
    # points, which would have put a 60-pip BUY stop at 4422.74 -- above its
    # own entry.
    #
    # `use_dynamic_atr`: the ATR at placement, read from the bridge
    # (template_levels.template_atr). It describes the market now, not at the
    # fill, but leaving it out meant a dynamic-ATR template ran a fixed stop
    # on this route and an ATR stop on the market route (handover 031,
    # 2026-10-07). No bridge, or no candles: sl_pips, as before.
    _template = _template_for_channel(channel_name)
    if _template is not None:
        _tpl_atr = await _template_levels.template_atr(_template, bridge)
        _tpl_tps, _, _ = resolve_template_tps(
            _template, direction, _template_levels.PriceRef(price),
            [parsed.get(f"tp{i}") for i in range(1, MAX_TP + 1)],
            channel_name, atr=_tpl_atr,
        )
        if _tpl_tps:
            tps = {int(k): float(v) for k, v in _tpl_tps.items()}
        # sl_pips = 0 is unset, not an instruction to invent a stop -- the
        # signal's own then stands, unchanged from resolution.py.
        _tpl_sl = _template_levels.template_sl_at(_template, direction, price, atr=_tpl_atr)
        if _tpl_sl is not None:
            stop_loss = _tpl_sl

    n = len(tps)
    manage_strategy, pcts, be_at_pos, trail_mode = _resolve_management(
        channel_name, n, tp_open,
    )

    # Higher-timeframe bias gate. Placed before BOTH exits below -- the
    # pending order and the realignment branch that turns a breached limit
    # into a market order -- because gating only one leaves the other open.
    # This path reaches the broker through place_pending_order()/open_trade()
    # and never through resolve_open_trade_params(), where the shared gate
    # lives. Off unless the owner turns it on. reversal-engine/080.
    _bias_block = _gov.htf_bias_blocks(
        direction, await _gov.current_htf_bias(bridge, rs), rs)
    if _bias_block:
        return {"skip_reason": f"Limit order skipped — {_bias_block}"}

    balance = await get_trading_balance_fn()
    # A template sizes from its own Entries & Lots fields, not the generic
    # risk-based path -- the same rule and the same order scan_auto_execute.py
    # applies on the market path (limit-orders/020). risk_pct wins when set;
    # otherwise the anchor lot, capped at the account's own ceiling so a
    # template edited to a large anchor cannot walk past it.
    # The EA template override, and the one-or-the-other Risk % / Fixed lots
    # choice, are decided in lot_sizing for every order path (risk/010).
    if _template is not None:
        lot = lot_sizing.template_lot(rs, _template, price, stop_loss, balance,
                                      suggest_lot_size_fn).lot
    else:
        lot = (lot_sizing.global_fixed_lot(rs)
               or suggest_lot_size_fn(price, stop_loss, balance, lot_sizing.global_risk_pct(rs)))
    # Adaptive risk (docs/todo/032 phase 2): untouched unless its switch is
    # on. Named as the pending order's row is, below.
    lot = await evidence_sizing.scale_lot(
        lot, rs, bridge=bridge, source=f"Telegram Auto ({source_label})",
        strategy=manage_strategy, template=_template)
    try:
        lot_sizing.refuse_unplaceable(lot, rs)
    except lot_sizing.UnplaceableLot as exc:
        return {"skip_reason": f"Limit order skipped — {exc}"}

    if bool(rs.get("lk_entry_realignment", 0)) and bridge is not None:
        tick = await bridge.get_tick()
        breached = tick is not None and (
            tick.ask >= price if direction == "BUY" else tick.bid <= price
        )
        # The pip limit (owner, 2026-10-02): realign only within it; beyond
        # it the order rests as a limit instead. 0 = no limit, the old
        # any-distance behaviour.
        _cap = _entry_realignment.realign_cap_pts(rs)
        if breached and _cap > 0:
            _gap = (tick.ask - price) if direction == "BUY" else (price - tick.bid)
            breached = round(_gap, 2) <= _cap
        if breached:
            return await _open_realigned_market_order(
                _ea, tg_id, channel_name, source_label, direction, lot,
                tick, price, stop_loss, tps, pcts, be_at_pos, tp_open,
                entry_low, entry_high, manage_strategy, trail_mode,
            )

    trade_id = str(uuid.uuid4())[:16]
    try:
        ack = await _ea.place_pending_order(
            trade_id, direction, price, lot, stop_loss, tps, pcts, be_at_pos,
            strategy=manage_strategy,
            expire_minutes=_DEFAULT_EXPIRE_MINUTES,
            close_full_on_last=not tp_open,
            trail_mode=trail_mode,
            # The EA reads these only once limit-orders/030 lands its MQL5
            # half; until then they ride the wire and are ignored. Sending
            # them from here regardless is deliberate -- a template resolved
            # in Python and then dropped at the boundary is the same bug one
            # layer down, and it would be invisible.
            template=_template,
        )
    except StoodDownError as exc:
        log.info("[LimitRunner] tg_id=%s deferred to active node: %s", tg_id, exc)
        return {"skip_reason": f"Deferred to active node — {exc}"}
    except asyncio.TimeoutError:
        # Sent, and no answer: the EA may well have placed it (tg_id=31099,
        # 2026-09-28, filled and ran to TP with no row). Unknown, not failed
        # -- see _record_unanswered_limit.
        _record_unanswered_limit(
            trade_id, tg_id, channel_name, source_label, direction, price, lot,
            stop_loss, tps, pcts, be_at_pos, tp_open, entry_low, entry_high,
            manage_strategy,
        )
        return {"skip_reason": (
            f"Limit order unconfirmed — the EA did not answer, so it may be resting "
            f"at the broker. Recorded (not re-sent); a fill will be picked up "
            f"and managed. {direction} {lot:g} lots @ {price:.2f}."
        )}
    except Exception as exc:
        log.warning("[LimitRunner] place_pending_order failed for tg_id=%s: %s", tg_id, exc)
        return {"skip_reason": f"Limit order failed — {exc}"}

    if ack.get("type") != "pending_order_placed":
        return {"skip_reason": f"Limit order rejected by EA — {ack.get('error', 'unknown error')}"}

    ticket = ack.get("ticket")
    now = time.time()
    signal_id = str(uuid.uuid4())[:16]
    manage_name = _strategy_label(manage_strategy)
    trade_repo.insert_pending_order_signal(
        signal_id, f"Telegram Auto ({source_label})", direction,
        entry_low, entry_high, stop_loss, tps, lot,
        f"Limit order pending @ {price:.2f}, managed as {manage_name} "
        f"(EA ticket {ticket})",
        now, ("pending", tg_id),
        (trade_id, signal_id, tg_id, channel_name, direction, price, stop_loss,
         json.dumps(tps), json.dumps(pcts), be_at_pos, int(tp_open), lot, ticket,
         "working", now, manage_strategy),
    )
    log.info(
        "[LimitRunner] pending order placed tg_id=%s ticket=%s %s %.2f lots @ %.2f "
        "SL=%.2f tps=%s tp_open=%s manage=%s",
        tg_id, ticket, direction, lot, price, stop_loss, tps, tp_open, manage_strategy,
    )
    return {
        "skip_reason": (
            f"Limit order placed (managed as {manage_name}) — {direction} {lot:g} lots "
            f"@ {price:.2f} (EA ticket {ticket}), SL {stop_loss:.2f}. Will notify on fill."
        ),
        "manage_strategy": manage_strategy,
    }


def _record_unanswered_limit(trade_id, tg_id, channel_name, source_label, direction,
                             price, lot, stop_loss, tps, pcts, be_at_pos, tp_open,
                             entry_low, entry_high, manage_strategy) -> None:
    """Record a limit order whose send got no answer, as UNKNOWN.

    docs/system/rules/20-trading-safety.md: a broker that could not be asked
    has not said no. The same rows a placement writes, with both statuses
    'unknown', so:
      * a late pending_order_filled finds its trade_id (fetch_pending_order
        reads any status) and becomes a managed trade;
      * nothing re-sends it -- EA restore and resting re-arm read only
        'working'/'withdrawn', and the zone watcher only 'pending' signals.
    """
    now = time.time()
    signal_id = str(uuid.uuid4())[:16]
    trade_repo.insert_pending_order_signal(
        signal_id, f"Telegram Auto ({source_label})", direction,
        entry_low, entry_high, stop_loss, tps, lot,
        f"send outcome unknown: limit @ {price:.2f} sent to the EA, no answer",
        now, ("pending", tg_id),
        (trade_id, signal_id, tg_id, channel_name, direction, price, stop_loss,
         json.dumps(tps), json.dumps(pcts), be_at_pos, int(tp_open), lot, None,
         "unknown", now, manage_strategy),
        signal_status="unknown",
    )
    log.warning(
        "[LimitRunner] no answer from the EA for tg_id=%s trade=%s %s %.2f lots @ %.2f "
        "-- recorded as unknown, not re-sent", tg_id, trade_id, direction, lot, price,
    )


def _strategy_label(strategy: str) -> str:
    from backend.src.utils.models import STRATEGY_NAMES
    return STRATEGY_NAMES.get(strategy, strategy)


async def _open_realigned_market_order(
    ea: Any, tg_id: str, channel_name: str, source_label: str, direction: str,
    lot: float, tick: Any, original_price: float, stop_loss: float,
    tps: dict[int, float], pcts: list[float], be_at_pos: int, tp_open: bool,
    entry_low: float, entry_high: float,
    manage_strategy: str = STRATEGY_LIMIT_RUNNER, trail_mode: str | None = None,
) -> dict:
    """Entry Realignment fallback -- opens a genuine immediate market order
    via the EA (the same low-level call every ladder-shaped strategy's EA
    handoff uses, see core_open_trade.py) with SL/TPs shifted by the breach
    delta, instead of attempting a resting order the broker would reject
    outright. Writes directly to vantage_simulated_trades (order_type=
    'market', managed_by='ea') -- there is no vantage_pending_orders row
    since nothing was ever left resting.
    """
    market_px = tick.ask if direction == "BUY" else tick.bid
    delta = market_px - original_price
    realigned_sl  = round(stop_loss + delta, 2)
    realigned_tps = {n: round(v + delta, 2) for n, v in tps.items()}

    trade_id = str(uuid.uuid4())[:16]
    try:
        ack = await ea.open_trade(
            trade_id, direction, lot, realigned_sl, realigned_tps,
            strategy=manage_strategy, pcts=pcts, be_at_pos=be_at_pos,
            trail_mode=trail_mode,
        )
    except StoodDownError as exc:
        log.info("[LimitRunner] tg_id=%s realignment deferred to active node: %s", tg_id, exc)
        return {"skip_reason": f"Deferred to active node — {exc}"}
    except Exception as exc:
        log.warning("[LimitRunner] realigned open_trade failed for tg_id=%s: %s", tg_id, exc)
        return {"skip_reason": f"Entry realignment failed — {exc}"}

    if ack.get("type") != "trade_opened":
        return {"skip_reason": f"Entry realignment rejected by EA — {ack.get('error', 'unknown error')}"}

    ticket = ack.get("ticket")
    fill_price = float(ack.get("fill_price", market_px))
    now = time.time()
    signal_id = str(uuid.uuid4())[:16]
    trade_repo.insert_realigned_limit_entry(
        signal_id, source_label, direction, entry_low, entry_high,
        realigned_sl, realigned_tps, lot,
        f"Limit order entry realigned — zone already breached, entered at "
        f"market {fill_price:.2f} (was {original_price:.2f}), managed as "
        f"{_strategy_label(manage_strategy)}, EA ticket {ticket}",
        tg_id,
        (trade_id, signal_id, ticket, direction, entry_low, entry_high, fill_price,
         lot, lot, realigned_sl,
         realigned_tps.get(1), realigned_tps.get(2), realigned_tps.get(3),
         realigned_tps.get(4), realigned_tps.get(5), realigned_tps.get(6),
         realigned_tps.get(7), realigned_tps.get(8),
         "open", now, 0.0, 0.0, 0.0, 0.0, manage_strategy,
         channel_name, "ea", int(tp_open), "market", None,
         # Realised-R inputs, against the REALIGNED stop this fill actually
         # opened with. See the initial_sl/initial_risk migration note.
         realigned_sl,
         round(abs(fill_price - float(realigned_sl)) * float(lot) * CONTRACT_SIZE, 4)),
        now,
    )
    log.info(
        "[LimitRunner] entry realigned tg_id=%s ticket=%s %s %.2f lots @ %.2f "
        "(was %.2f, delta %+.2f) SL=%.2f tps=%s manage=%s",
        tg_id, ticket, direction, lot, fill_price, original_price, delta,
        realigned_sl, realigned_tps, manage_strategy,
    )
    return {
        "skip_reason": (
            f"Entry realigned (managed as {_strategy_label(manage_strategy)}) — zone "
            f"already breached, entered at market {fill_price:.2f} lots {lot:g} "
            f"(was {original_price:.2f}), SL {realigned_sl:.2f} (EA ticket {ticket})."
        ),
        "manage_strategy": manage_strategy,
    }
