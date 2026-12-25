# -*- coding: utf-8 -*-
"""AA3.0_C段_盘整箱体突破

时段：🔴 C段（北京时间 21:30-02:30，高波动期：跳价、反穿、突发波动较多）。
全量 8,233 局精确 FOK 实测参考：N=11, WR=90.9%, PnL=+7.73U, DD=1.44U（三段全正，12-23~12-25: +3.50U）。
核心逻辑：
- elapsed ∈ [150, 210]；[t-140s, t-20s) 窄幅盘整箱体（高度≤$52、标准差∈[0.5, 16.0]），方差比 VR120 ≥ 1.15；
- 预言机突破箱体外 ≥ $4、15s ≥ $20、5s ≥ $2 且去偏现货同侧、3s 无急反；
- ask ∈ [0.48, 0.77]，spread ≤ 0.03，带 bid ≤ 0.22 塌陷止损（未触发则持有到期结算）。
状态：独立自包含研究候选，待对比淘汰。
"""
import math
import statistics

ENABLED = True
NAME = "AA3.0_C段_盘整箱体突破"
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
    "name": NAME, "series": "AA", "version": "3.0", "category": "时段C·箱体突破",
    "session_segment": "C", "session_window_bjt": "21:30-02:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.5,
    "entry_start": 150, "entry_end": 210, "lookback": 15, "trend_lookback": 140,
    "continuous_lookback_seconds": 140, "history_lookback_seconds": 600, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.48, "max_entry_ask": 0.77, "max_spread": 0.03,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el, rem = _f(context.get("elapsed")), _f(context.get("remaining"))
    if el is None or rem is None or not (150.0 <= el <= 210.0):
        return None
    pv, sp = context.get("price"), context.get("spot")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    st = _f((context.get("round") or {}).get("start"))
    if pv is None or sp is None or ref is None or tgt is None or st is None:
        return None
    if st > 1e11:
        st /= 1000.0
    try:
        c15 = _f(pv.change(15))
        c5 = _f(pv.change(5))
    except Exception:
        return None
    if c15 is None or c5 is None:
        return None
    if ref > tgt + 8.0 and c15 >= 20.0 and c5 >= 2.0:
        side, sgn = "up", 1.0
    elif ref < tgt - 8.0 and c15 <= -20.0 and c5 <= -2.0:
        side, sgn = "down", -1.0
    else:
        return None
    q = _q(context, side, 0.48, 0.77, 0.03, 2.4)
    if q is None:
        return None
    try:
        sp3 = _f(sp.change(3))
    except Exception:
        sp3 = None
    if sp3 is not None and sp3 * sgn < -2.0:
        return None
    fsp = _fsp(context)
    if fsp is None or (fsp - tgt) * sgn <= 0.0:
        return None
    vr = _var_ratio(pv, 120)
    if vr is None or vr < 1.15:
        return None
    now_ms = (st + el) * 1000.0
    lo_ms, hi_ms = now_ms - 140000.0, now_ms - 20000.0
    try:
        raw = pv.points(140)
    except Exception:
        return None
    pts = []
    for ts, px in (raw or ()):
        tf, pf = _f(ts), _f(px)
        if tf is not None and pf is not None and lo_ms <= tf < hi_ms:
            pts.append(pf)
    if len(pts) < 40:
        return None
    hi, lo, sd = max(pts), min(pts), statistics.pstdev(pts)
    if (hi - lo) > 52.0 or not (0.5 <= sd <= 16.0):
        return None
    if not ((side == "up" and ref > hi + 4.0) or (side == "down" and ref < lo - 4.0)):
        return None
    amt = _stake(context, side, q[0], 2.0, 2.5)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": False, "reason": "aa3_box_breakout",
        "metadata": {"core": NAME, "segment": "C", "entry_ask": round(q[0], 4), "vr": round(vr, 3), "box_rng": round(hi - lo, 2)},
    }


def should_exit(context):
    pos = context.get("position") or {}
    side = pos.get("side")
    if side not in ("up", "down"):
        return None
    bid = _f(context.get(side + "_bid"))
    if bid is not None and bid <= 0.22:
        return {"action": "sell", "reason": "collapse_022"}
    return None
