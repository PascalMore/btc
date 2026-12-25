# -*- coding: utf-8 -*-
"""AA4.0_C段_隐含偏离狙击

时段：🔴 C段（北京时间 21:30-02:30，高波动期：跳价、反穿、突发波动较多）。
全量 8,233 局精确 FOK 实测参考：N=24, WR=70.8%, PnL=+6.29U, DD=6.77U。
核心逻辑：
- elapsed ∈ [175, 246] 且 rem > 52；up 点差 ≤ 0.02、0.04 < mid < 0.96；
- |z_opt - z_chain| ≥ 0.78，叠加 3s 现货防毒流（≥-$3）与 VR120 ≥ 0.95 过滤纯震荡；
- ask ∈ [0.54, 0.80]，spread ≤ 0.02，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math
import statistics

ENABLED = True
NAME = "AA4.0_C段_隐含偏离狙击"
SEG_RANGES = ((1290, 1440), (0, 150))
_NORM_INV = statistics.NormalDist().inv_cdf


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


def _rv(ser, w, ms=12):
    if ser is None:
        return None
    try:
        v = _f(ser.realized_volatility(window_seconds=w, min_samples=ms))
    except Exception:
        return None
    return v if (v is not None and v > 0.0) else None


def _var_ratio(pv, w=120):
    try:
        pts = pv.points(w)
    except Exception:
        return None
    if not pts or len(pts) < 24:
        return None
    sampled = []
    last_t = None
    for ts, px in pts:
        px_f = _f(px)
        ts_f = _f(ts)
        if px_f is None or ts_f is None:
            continue
        if last_t is None or ts_f - last_t >= 950.0:
            sampled.append(px_f)
            last_t = ts_f
    if len(sampled) < 20:
        return None
    r1 = [sampled[i] - sampled[i - 1] for i in range(1, len(sampled))]
    r5 = [sampled[i] - sampled[i - 5] for i in range(5, len(sampled))]
    v1 = sum(x * x for x in r1) / len(r1)
    if v1 <= 1e-9:
        return None
    return (sum(x * x for x in r5) / len(r5)) / (5.0 * v1)


def _q(ctx, side, lo, hi, sp_max, min_usd=2.4):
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
    "name": NAME, "series": "AA", "version": "4.0", "category": "时段C·隐含偏离",
    "session_segment": "C", "session_window_bjt": "21:30-02:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.5,
    "entry_start": 175, "entry_end": 246, "lookback": 15, "trend_lookback": 180,
    "continuous_lookback_seconds": 180, "history_lookback_seconds": 600, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.54, "max_entry_ask": 0.80, "max_spread": 0.02,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el, rem = _f(context.get("elapsed")), _f(context.get("remaining"))
    if el is None or rem is None or rem <= 52.0 or not (175.0 <= el <= 246.0):
        return None
    pv, sp = context.get("price"), context.get("spot")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    ua, ub = _f(context.get("up_ask")), _f(context.get("up_bid"))
    if pv is None or ref is None or tgt is None or ua is None or ub is None:
        return None
    if not (0.0 < ub < ua < 1.0) or (ua - ub) > 0.02 + 1e-9:
        return None
    mid = 0.5 * (ua + ub)
    if not (0.04 < mid < 0.96):
        return None
    sig = _rv(pv, 180, 20)
    if sig is None or not (0.18 <= sig <= 7.5):
        return None
    zd = _NORM_INV(mid) - (ref - tgt) / (sig * math.sqrt(rem))
    if abs(zd) < 0.78:
        return None
    side = "up" if zd > 0.0 else "down"
    sgn = 1.0 if side == "up" else -1.0
    q = _q(context, side, 0.54, 0.80, 0.02, 2.4)
    if q is None:
        return None
    if sp is not None:
        try:
            sp3 = _f(sp.change(3))
        except Exception:
            sp3 = None
        if sp3 is not None and sp3 * sgn < -3.0:
            return None
    vr = _var_ratio(pv, 120)
    if vr is not None and vr < 0.95:
        return None
    amt = _stake(context, side, q[0], 2.0, 2.5)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "aa4_implied_div",
        "metadata": {"core": NAME, "segment": "C", "entry_ask": round(q[0], 4), "zd": round(zd, 3), "vr": round(vr, 3) if vr is not None else None},
    }
