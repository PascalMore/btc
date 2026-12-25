# -*- coding: utf-8 -*-
"""Z1.0_B段_开局扩张降波

时段：🟢 B段（北京时间 11:30-21:30，相对稳定期：波动较低，反复穿线较少）。
全量 8,233 局精确 FOK 实测参考：N=359, WR=82.2%, PnL=+22.73U, DD=10.00U（三段全正）。
核心逻辑：
- elapsed ∈ [5, 125]，前段每秒记录报价（断安全重置）；elapsed ≥ 50 后触发；
- 开局拉开价差、双源（预言机与去偏现货）均已领先目标价，近 20s 方差低于局内基线；
- 正态估值 prob - mid > 0.025 且 prob > breakeven(ask)；ask ∈ [0.76, 0.91]，spread ≤ 0.02，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math
import statistics

ENABLED = True
NAME = "Z1.0_B段_开局扩张降波"
SEG_RANGES = ((690, 1290),)
SQRT2 = math.sqrt(2.0)


def _f(x):
    if isinstance(x, bool):
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _bjt_minute(ctx):
    st = _f((ctx.get("round") or {}).get("start"))
    if st is None:
        return None
    if st > 1e11:
        st /= 1000.0
    return int(((st + 28800.0) % 86400.0) // 60)


def _in_seg(ctx):
    m = _bjt_minute(ctx)
    return m is not None and any(lo <= m < hi for lo, hi in SEG_RANGES)


def _q(ctx, side, lo, hi, sp_max, min_usd=3.0):
    a = _f(ctx.get(side + "_ask"))
    b = _f(ctx.get(side + "_bid"))
    s = _f(ctx.get(side + "_ask_size"))
    if a is None or b is None or s is None or s <= 0.0:
        return None
    if not (0.0 < b < a < 1.0) or not (lo <= a <= hi):
        return None
    if (a - b) > sp_max + 1e-9 or a * s < min_usd:
        return None
    return a, b, s


def _be(ctx, ask):
    fees = ctx.get("fees")
    b = None
    if fees is not None:
        try:
            b = _f(fees.break_even_probability(ask))
        except Exception:
            b = None
    return max(b, ask) if b is not None else ask


def _stake(ctx, side, ask, desired, mx):
    acct = ctx.get("account") or {}
    lim = [float(desired), float(mx)]
    for k in ("available_cash", "max_order_usdt"):
        v = _f(acct.get(k))
        if v is not None:
            lim.append(v)
    rr = _f(acct.get("daily_remaining_risk"))
    if rr is not None:
        lim.append(max(0.0, rr - 0.5))
    sz = _f(ctx.get(side + "_ask_size"))
    if sz is None or sz <= 0.0:
        return None
    lim.append(sz * ask / 1.25)
    amt = math.floor(min(lim) * 100.0 + 1e-9) / 100.0
    return amt if amt >= float(STRATEGY["min_stake"]) else None


def _ok(ctx):
    if ctx.get("position") or not (ctx.get("data_quality") or {}).get("ready", False):
        return False
    fee = _f(ctx.get("fee_rate_bps"))
    if fee is not None and not (0.0 <= fee <= 250.0):
        return False
    return True


STRATEGY = {
    "name": NAME, "series": "Z", "version": "1.0", "category": "时段B·开局降波",
    "session_segment": "B", "session_window_bjt": "11:30-21:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.0,
    "entry_start": 5, "entry_end": 125, "lookback": 5, "trend_lookback": 20,
    "continuous_lookback_seconds": 20, "history_lookback_seconds": 300, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.76, "max_entry_ask": 0.91, "max_spread": 0.02,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el = _f(context.get("elapsed"))
    if el is None or not (5.0 <= el <= 125.0):
        return None
    sec = int(el)
    pv, sp = context.get("price"), context.get("spot")
    if pv is None or sp is None:
        return None
    try:
        r = _f(pv.at(0, max_age_seconds=6))
        s = _f(sp.at(0, max_age_seconds=3))
    except Exception:
        return None
    st = (context.get("state") or {}).setdefault("round", {})
    if st.get("seg") != pv.segment_id:
        st.clear()
        st["seg"] = pv.segment_id
    tape = st.setdefault("ticks", {})
    if sec in tape:
        return None
    tape[sec] = (r, s)
    tgt = _f(context.get("target"))
    if sec < 50 or r is None or s is None or tgt is None or r == tgt:
        return None
    side = "up" if r > tgt else "down"
    sgn = 1.0 if side == "up" else -1.0
    q = _q(context, side, 0.76, 0.91, 0.02, 3.0)
    if q is None:
        return None
    ch = []
    bas = []
    for t in range(sec, max(0, sec - 120), -1):
        now, spn = tape.get(t, (None, None))
        prv = tape.get(t - 1, (None, None))[0]
        if now is not None and prv is not None:
            ch.append((t, (now - prv) ** 2))
        if t > sec - 50 and now is not None and spn is not None:
            bas.append(spn - now)
    if len(ch) < 25 or len(bas) < 25:
        return None
    rg = sgn * (r - tgt)
    sg = sgn * (s - statistics.median(bas) - tgt)
    if min(rg, sg) <= 0.0:
        return None
    var = sum(x for _, x in ch) / len(ch)
    rec = [x for t, x in ch if t > sec - 20]
    if len(rec) < 15 or sum(rec) / len(rec) >= max(1.0, var):
        return None
    scale = max(1.0, math.sqrt(var)) * math.sqrt(300 - sec)
    z = (rg + sg) / (2.0 * scale)
    prob = 0.5 * math.erfc(-z / SQRT2)
    be = _be(context, q[0])
    if prob - 0.5 * (q[0] + q[1]) <= 0.025 or prob <= be:
        return None
    amt = _stake(context, side, q[0], 2.0, 2.0)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "z1_open_expand_cool",
        "metadata": {"core": NAME, "segment": "B", "entry_ask": round(q[0], 4), "z": round(z, 3), "prob": round(prob, 4), "be": round(be, 4)},
    }
