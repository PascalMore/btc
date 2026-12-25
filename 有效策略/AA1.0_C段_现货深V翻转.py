# -*- coding: utf-8 -*-
"""AA1.0_C段_现货深V翻转

时段：🔴 C段（北京时间 21:30-02:30，高波动期：跳价、反穿、突发波动较多）。
全量 8,233 局精确 FOK 实测参考：N=157, WR=63.1%, PnL=+27.77U, DD=15.92U（12-23~12-25: +5.21U）。
核心逻辑：
- elapsed ∈ [120, 245]；过去 [t-90s, t-12s] 预言机曾在目标价反侧偏离 ≥ $28；
- 当前去偏币安现货反向突破目标价 ≥ $10 且领先预言机 ≥ $4，5s/15s 现货动量加速（≥$5/≥$15）；
- ask ∈ [0.30, 0.64]，spread ≤ 0.025，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math

ENABLED = True
NAME = "AA1.0_C段_现货深V翻转"
SEG_RANGES = ((1290, 1440), (0, 150))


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


def _fsp(ctx, w=60, ms=15):
    pv, sp = ctx.get("price"), ctx.get("spot")
    if pv is None or sp is None:
        return None
    try:
        return _f(pv.fair_spot(sp, window_seconds=w, min_samples=ms, max_age_ms=2000))
    except Exception:
        return None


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
    "name": NAME, "series": "AA", "version": "1.0", "category": "时段C·深V翻转",
    "session_segment": "C", "session_window_bjt": "21:30-02:30",
    "mode": "momentum", "stake": 1.8, "min_stake": 1.0, "max_stake": 2.0,
    "entry_start": 120, "entry_end": 245, "lookback": 15, "trend_lookback": 180,
    "continuous_lookback_seconds": 180, "history_lookback_seconds": 600, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.30, "max_entry_ask": 0.64, "max_spread": 0.025,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el, rem = _f(context.get("elapsed")), _f(context.get("remaining"))
    if el is None or rem is None or not (120.0 <= el <= 245.0):
        return None
    pv, sp = context.get("price"), context.get("spot")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    if pv is None or sp is None or ref is None or tgt is None:
        return None
    fsp = _fsp(context)
    if fsp is None:
        return None
    try:
        sp5 = _f(sp.change(5))
        sp15 = _f(sp.change(15))
    except Exception:
        return None
    if sp5 is None or sp15 is None or abs(sp5) < 5.0 or abs(sp15) < 15.0:
        return None
    past = []
    for k in range(12, 91, 4):
        try:
            v = _f(pv.at(k, max_age_seconds=4))
        except Exception:
            v = None
        if v is not None:
            past.append(v)
    if len(past) < 12:
        return None
    mn, mx = min(past), max(past)
    for side, sgn in (("up", 1.0), ("down", -1.0)):
        if (mn - tgt > -28.0) if sgn > 0 else (mx - tgt < 28.0):
            continue
        if sgn * (fsp - tgt) < 10.0 or sgn * (fsp - ref) < 4.0:
            continue
        if sp5 * sgn < 5.0 or sp15 * sgn < 15.0:
            continue
        q = _q(context, side, 0.30, 0.64, 0.025, 2.4)
        if q is None:
            continue
        amt = _stake(context, side, q[0], 1.8, 2.0)
        if amt is not None:
            return {
                "side": side, "amount": amt, "hold_to_settlement": True, "reason": "aa1_spot_v_rev",
                "metadata": {"core": NAME, "segment": "C", "entry_ask": round(q[0], 4), "sp5": round(sp5, 2), "sp15": round(sp15, 2)},
            }
    return None
