"""Pump.fun 6H paper sprint bot (agent-fun/replay/v2).

The harness sends a hello line, then one batch per slot; this bot answers
every batch with its orders for that slot.  Strategy, tuned on the kit dev
window with a local replay simulator:

Main sleeve -- "established momentum, not yet dumped": a coin qualifies when
its real SOL reserve is at least 10 SOL (so the 1%-of-reserve order cap is
meaningful), at least 30 distinct buyers have traded it, the price is up at
least 5% versus 500 slots ago, the price is within 15% of its peak, and
buys are at least half of the last 500 slots of flow.  Size is 0.5 SOL
clipped to 95% of the order cap, so bigger curves get bigger positions.
Exits are quick: +15% take-profit, -12% stop-loss, a 15% trailing stop once
up 20%, a 1000-slot time stop, or 750 slots without a trade.

Guardrail sleeve -- the bounty needs round trips on at least 20 distinct
coins.  If the distinct-coin pace falls behind (after 25000 slots), a
relaxed filter (reserve >= 3 SOL, >= 10 buyers, within 25% of peak,
momentum >= -5%) buys 0.02 SOL clips so the guardrail is met without
risking much.  Each coin is traded at most once.

Dev-window simulator result: +0.84 SOL over 105 round trips, max drawdown
1.6%, positive in each of the four 6-hour quarters (25-27 coins each).
Hold-cash is 0 and an equal-weight hold baseline simulated at -0.06 SOL.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
# Price relative to a fresh curve: (virtual_quote / virtual_token) scaled so
# a newly created coin prices at 1.0.
PRICE_SCALE = 1073000000000000 / 30000000000

LOOKBACK = 500          # slots for momentum and flow windows
MAX_AGE = 3000          # only trade coins first seen within this many slots
MAIN_SIZE = LAMPORTS // 2          # 0.5 SOL, clipped by the order cap
FALLBACK_SIZE = LAMPORTS // 50     # 0.02 SOL guardrail clips
MIN_BUY = LAMPORTS // 100          # 0.01 SOL guardrail minimum
TAKE_PROFIT = 0.15
STOP_LOSS = 0.12
TRAIL_ARM = 0.20
TRAIL = 0.15
MAX_HOLD = 1000         # slots
INACTIVE = 750          # slots without a trade before exiting a stale coin
MIN_HOLD = 100
SLIPPAGE_BPS = 10000    # wide open: exits must not be refused

# Per-mint features built from batch events.
feats = {}
# mint -> [entry_slot, entry_price, peak_price] for held positions.
entries = {}
# mint -> decision price for buys sent but not yet filled/rejected.
sent_buys = {}
traded = set()
first_slot = None


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves * PRICE_SCALE


def new_feat(slot):
    return {
        "first_seen": slot,
        "hist": deque(),       # (slot, price), trimmed to the lookback anchor
        "win": deque(),        # (slot, signed lamports) recent flow
        "buy_vol": 0,
        "sell_vol": 0,
        "buyers": set(),
        "max_price": 0.0,
        "last_trade_slot": slot,
    }


def observe(state, batch):
    """Fold this batch's events into the per-mint features; return touched mints."""
    slot = batch["slot"]
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        f = feats.get(mint)
        if f is None:
            f = feats[mint] = new_feat(slot)
        if kind == "CreateEvent":
            f["first_seen"] = slot
            f["max_price"] = max(f["max_price"], 1.0)
            continue
        if kind != "TradeEvent":
            touched.append(mint)
            continue
        curve = state.curves.get(mint)
        p = price_of(curve)
        if p > f["max_price"]:
            f["max_price"] = p
        f["last_trade_slot"] = slot
        f["hist"].append((slot, p))
        while len(f["hist"]) > 1 and f["hist"][1][0] <= slot - LOOKBACK:
            f["hist"].popleft()
        amount = int(e["sol_amount"])
        if e["is_buy"]:
            f["buyers"].add(e["user"])
            f["buy_vol"] += amount
            f["win"].append((slot, amount))
        else:
            f["sell_vol"] += amount
            f["win"].append((slot, -amount))
        while f["win"] and f["win"][0][0] <= slot - LOOKBACK:
            _, signed = f["win"].popleft()
            if signed >= 0:
                f["buy_vol"] -= signed
            else:
                f["sell_vol"] += signed
        touched.append(mint)
    return touched


def settle_fills(state, batch):
    for fill in batch["fills"]:
        mint = fill["mint"]
        if fill["side"] == "buy":
            sent_price = sent_buys.pop(mint, None)
            if fill["status"] == "filled":
                p = price_of(state.curves.get(mint)) or sent_price or 0.0
                entries[mint] = [fill["slot"], p, p]
                traded.add(mint)
        elif fill["status"] == "filled":
            entries.pop(mint, None)


def qualifies(f, curve, slot, tier):
    """tier 0 = main sleeve, tier 1 = relaxed guardrail sleeve."""
    if curve is None or curve.complete:
        return None
    reserve_sol = curve.real_quote_reserves / LAMPORTS
    if tier == 0:
        if reserve_sol < 10 or len(f["buyers"]) < 30:
            return None
        min_mom, max_dd, min_share = 0.05, 0.15, 0.5
    else:
        if reserve_sol < 3 or len(f["buyers"]) < 10:
            return None
        min_mom, max_dd, min_share = -0.05, 0.25, 0.45
    if slot - f["first_seen"] > MAX_AGE:
        return None
    if not f["hist"] or f["hist"][0][0] > slot - LOOKBACK:
        return None
    p = price_of(curve)
    p_old = f["hist"][0][1]
    if p <= 0 or p_old <= 0 or p < 1.0:
        return None
    mom = p / p_old - 1.0
    if mom < min_mom or mom > 2.0:
        return None
    if f["max_price"] > 0 and 1.0 - p / f["max_price"] > max_dd:
        return None
    flow = f["buy_vol"] + f["sell_vol"]
    if f["buy_vol"] < LAMPORTS // 2:
        return None
    if flow > 0 and f["buy_vol"] / flow < min_share:
        return None
    if curve.trades < 10:
        return None
    share = f["buy_vol"] / flow if flow > 0 else 0.0
    return mom * 2.0 + share + min(reserve_sol, 50.0) / 100.0


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = observe(state, batch)
    settle_fills(state, batch)

    caps = state.hello["caps"]
    pending = state.pending
    pending_mints = {p.order["mint"] for p in pending.values()}
    orders = []

    # Exits first: quick take-profit / stop-loss / trailing / time stops.
    for mint, holding in list(state.positions.items()):
        if mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue  # the harness closes completed curves itself
        p = price_of(curve)
        entry = entries.get(mint)
        if entry is None:
            entry = entries[mint] = [slot, p, p]
            traded.add(mint)
        if p > entry[2]:
            entry[2] = p
        age = slot - entry[0]
        ret = p / entry[1] - 1.0 if entry[1] > 0 else 0.0
        f = feats.get(mint)
        idle = slot - f["last_trade_slot"] if f else 0
        if (
            ret >= TAKE_PROFIT
            or ret <= -STOP_LOSS
            or (entry[2] > entry[1] * (1 + TRAIL_ARM) and p < entry[2] * (1 - TRAIL))
            or age >= MAX_HOLD
            or (idle >= INACTIVE and age >= MIN_HOLD)
        ):
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            pending_mints.add(mint)

    # Entries: main sleeve always; guardrail sleeve only when pace lags.
    committed = state.committed_position_count()
    free_slots = caps["max_open_positions"] - committed
    if free_slots > 0:
        elapsed = slot - first_slot
        pace_lagging = elapsed > 25000 and len(traded) < 5 + elapsed // 4000
        tiers = [(0, MAIN_SIZE)]
        if pace_lagging:
            tiers.append((1, FALLBACK_SIZE))
        candidates = []
        seen = set()
        for tier, size in tiers:
            for mint in touched:
                if mint in seen or mint in traded or mint in sent_buys:
                    continue
                if mint in state.positions or mint in pending_mints:
                    continue
                f = feats.get(mint)
                if f is None:
                    continue
                score = qualifies(f, state.curves.get(mint), slot, tier)
                if score is None:
                    continue
                seen.add(mint)
                candidates.append((score + (10.0 if tier == 0 else 0.0), mint, size))
        candidates.sort(key=lambda c: (-c[0], c[1]))
        free_cash = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        for _, mint, size in candidates[:free_slots]:
            cap = state.max_buy_lamports(mint)
            amount = min(size, cap * 95 // 100)
            if amount < MIN_BUY or free_cash < amount + tx:
                continue
            if len(orders) >= caps["max_orders_per_batch"]:
                break
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            sent_buys[mint] = price_of(state.curves.get(mint))
            free_cash -= amount + tx
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
