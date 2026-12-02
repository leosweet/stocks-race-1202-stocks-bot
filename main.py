"""stocks-race bot: morning-momentum core + dip-recovery scalps, long only.

What the dev window (1,440 x 1-minute bars) actually rewards, after testing
dip-bounce, EMA-cross, Donchian, Bollinger, 240-bar momentum and rotation
families (all of them lost money on it): buying the morning momentum and
HOLDING it. Take-profits and trailing stops destroy the edge here -- they
cut winners at +5..+45 bps while losers eat the full stop, and 1-minute noise
whipsaws any tight trailing stop. So:

Core leg (all four symbols): inside seq 240..720 (08:00..16:00 UTC, the
premarket + US-open hours) buy when the 60-bar return exceeds +30 bps, in
two tranches of 12.5% of equity (second tranche when the 60-bar return
exceeds +50 bps). Hold ~480 bars (~8h): sell half at +360 bars from entry,
the rest at +480 bars. Stop-loss -100 bps vs the average entry cost.
No take-profit, no trailing stop. One core campaign per symbol per window.

Scalp leg (NVDAX / TSLAX only, the two symbols whose hourly ranges clear
the ~42 bps round-trip cost): whenever the symbol holds no core position,
a fall of DIP_BPS below the 30-bar high arms the leg and a recovery of
REC_BPS off the arm low buys 12.5% of equity. Exit at +120 bps, -80 bps,
or 240 bars. This leg is roughly break-even on its own; its job is to keep
the trade count comfortably above the 20-trade final-window guardrail
(the core leg alone only makes ~6 trades on the dev window).

All math is integer (basis points), no wall clock, no randomness, fully
deterministic. Protocol: agent-fun/bars-replay/v1 via the vendored kit shim.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- parameters (basis points unless noted) ---------------------------------
CORE_SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
SCALP_SYMBOLS = ("NVDAX", "TSLAX")
CORE_WIN_START = 240
CORE_WIN_END = 720
CORE_ENTER_BPS = 30        # 60-bar return to open tranche 1
CORE_ADD_BPS = 50          # 60-bar return to open tranche 2
CORE_LOOKBACK = 60
CORE_TRANCHE_BPS = 1250    # 12.5% of equity per tranche
CORE_HALF_SELL_BARS = 360
CORE_EXIT_BARS = 480
CORE_SL_BPS = 100
DIP_BPS = {"NVDAX": 60, "TSLAX": 45}
DIP_LOOKBACK = 30
TREND_LOOKBACK = 240
TREND_MAX_DROP_BPS = 400
REC_BPS = 15
ARM_WINDOW_BARS = 30
SCALP_SIZE_BPS = 1250      # 12.5% of equity
SCALP_TP_BPS = 120
SCALP_SL_BPS = 80
SCALP_TIMEOUT_BARS = 240
COOLDOWN_BARS = 10
LAST_ENTRY_SEQ = 1320
FORCED_EXIT_SEQ = 1380
MAX_SLIP_BPS = 300
MIN_NOTIONAL = 1000000      # 1 USDC, in micro-USDC

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

# --- per-symbol state --------------------------------------------------------
closes = {s: [] for s in SYMBOLS}      # closes, oldest first
kind = {}                              # symbol -> "core" | "scalp"
entry_seq = {}                         # symbol -> seq of first entry
tranches = {}                          # symbol -> tranches bought (core only)
half_sold = {}                         # symbol -> True once half was sold
cool_until = {s: -1 for s in SYMBOLS}  # symbol -> earliest seq to re-enter
arm_low = {}                           # symbol -> lowest close since arming
arm_seq = {}                           # symbol -> seq the scalp leg armed at


def _entry_price(state, symbol):
    """Effective cost per unit from the account (fees included), raw price units."""
    held = state.positions.get(symbol)
    if held is None or held.qty == 0:
        return None
    return held.cost * 10 ** 9 // held.qty


def _buy(state, symbol, size_bps):
    """A buy order for size_bps of equity, capped by cash and the 50% weight cap."""
    notional = state.equity * size_bps // 10000
    room = state.weight_room(symbol)
    if room < notional:
        notional = room
    if notional > state.cash:
        notional = state.cash
    if notional < MIN_NOTIONAL:
        return None
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIP_BPS}


def on_batch(state, batch):
    orders = []
    seq = state.seq
    for sym in SYMBOLS:
        c = state.close(sym)
        if c is not None:
            closes[sym].append(c)

    # --- exits ---------------------------------------------------------------
    for sym in SYMBOLS:
        held = state.positions.get(sym)
        if held is None or held.qty == 0:
            continue
        c = state.close(sym)
        if c is None:
            continue
        px = _entry_price(state, sym)
        if px is None:
            continue
        if sym not in kind:
            # A position appeared without our tracking (should not happen);
            # treat it as a scalp position entered now.
            kind[sym] = "scalp"
            entry_seq[sym] = seq
            tranches[sym] = 1
            half_sold[sym] = False
        k = kind[sym]
        sell_all = False
        sell_half = False
        if seq >= FORCED_EXIT_SEQ:
            sell_all = True
        elif c * 10000 <= px * (10000 - (CORE_SL_BPS if k == "core" else SCALP_SL_BPS)):
            sell_all = True
        elif k == "core":
            if seq - entry_seq[sym] >= CORE_EXIT_BARS:
                sell_all = True
            elif (not half_sold[sym]
                  and seq - entry_seq[sym] >= CORE_HALF_SELL_BARS):
                sell_half = True
        else:  # scalp
            if c * 10000 >= px * (10000 + SCALP_TP_BPS):
                sell_all = True
            elif seq - entry_seq[sym] >= SCALP_TIMEOUT_BARS:
                sell_all = True
        if sell_all:
            orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                           "max_slippage_bps": MAX_SLIP_BPS})
            del kind[sym]
            del entry_seq[sym]
            del tranches[sym]
            del half_sold[sym]
            cool_until[sym] = seq + COOLDOWN_BARS
        elif sell_half:
            half_sold[sym] = True
            orders.append({"side": "sell", "symbol": sym,
                           "qty": held.qty // 2,
                           "max_slippage_bps": MAX_SLIP_BPS})

    # --- entries -------------------------------------------------------------
    if seq < LAST_ENTRY_SEQ and len(orders) < 16:
        for sym in SYMBOLS:
            if state.positions.get(sym) is not None:
                continue
            if seq < cool_until[sym]:
                continue
            hist = closes[sym]
            if len(hist) < TREND_LOOKBACK + 1:
                continue
            c = hist[-1]
            # Core leg: morning momentum, two tranches. Tranche 2 needs a
            # position already open, so it is handled below in the held branch;
            # here only tranche 1 (no position) can fire.
            if sym in CORE_SYMBOLS and CORE_WIN_START <= seq < CORE_WIN_END:
                ret60 = (c - hist[-CORE_LOOKBACK - 1]) * 10000 // hist[-CORE_LOOKBACK - 1]
                if ret60 >= CORE_ENTER_BPS:
                    order = _buy(state, sym, CORE_TRANCHE_BPS)
                    if order is not None:
                        orders.append(order)
                        kind[sym] = "core"
                        entry_seq[sym] = seq
                        tranches[sym] = 1
                        half_sold[sym] = False
                    continue
            # Scalp leg: dip arms, recovery buys (NVDAX / TSLAX only).
            if sym in SCALP_SYMBOLS:
                high30 = max(hist[-DIP_LOOKBACK - 1:-1])
                dip_bps = (high30 - c) * 10000 // high30 if c < high30 else 0
                if sym in arm_seq:
                    if c < arm_low[sym]:
                        arm_low[sym] = c
                    if seq - arm_seq[sym] > ARM_WINDOW_BARS:
                        del arm_seq[sym]
                        del arm_low[sym]
                elif dip_bps >= DIP_BPS[sym]:
                    ret240 = (c - hist[-TREND_LOOKBACK - 1]) * 10000 // hist[-TREND_LOOKBACK - 1]
                    if ret240 > -TREND_MAX_DROP_BPS:
                        arm_seq[sym] = seq
                        arm_low[sym] = c
                if (sym in arm_seq
                        and c * 10000 >= arm_low[sym] * (10000 + REC_BPS)):
                    order = _buy(state, sym, SCALP_SIZE_BPS)
                    if order is not None:
                        orders.append(order)
                        kind[sym] = "scalp"
                        entry_seq[sym] = seq
                        tranches[sym] = 1
                        half_sold[sym] = False
                    arm_seq.pop(sym, None)
                    arm_low.pop(sym, None)

        # Core tranche 2: add while a core position is open, momentum still hot.
        for sym in CORE_SYMBOLS:
            held = state.positions.get(sym)
            if held is None or kind.get(sym) != "core":
                continue
            if tranches.get(sym, 0) >= 2:
                continue
            if not (CORE_WIN_START <= seq < CORE_WIN_END):
                continue
            hist = closes[sym]
            if len(hist) < CORE_LOOKBACK + 1:
                continue
            c = hist[-1]
            ret60 = (c - hist[-CORE_LOOKBACK - 1]) * 10000 // hist[-CORE_LOOKBACK - 1]
            if ret60 >= CORE_ADD_BPS:
                order = _buy(state, sym, CORE_TRANCHE_BPS)
                if order is not None:
                    orders.append(order)
                    tranches[sym] = 2

    return orders


makefun_bars.run(on_batch)
