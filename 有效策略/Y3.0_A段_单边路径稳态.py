# -*- coding: utf-8 -*-
"""Y3.0_A段_单边路径稳态

时段：🟡 A段（北京时间 02:30-11:30，过渡活跃期：凌晨逐渐降温，早间重新活跃）。
全量 8,233 局精确 FOK 实测参考：N=64, WR=81.2%, PnL=+12.70U, DD=6.96U。
核心逻辑：
- elapsed ∈ [175, 195]；双源同侧、60s 斜率同向、3s 现货不逆向、短长波动比 ≤ 1.9；
- 对前 150s 进行 3s 降噪与无量纲带宽（0.35·σ180·√150）稳态筛选：d1≤3, d2≤2, d3=0，贴线比≤0.25，同侧比≥0.72；
- ask ∈ [0.50, 0.80]，spread ≤ 0.03，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math

ENABLED = True
NAME = "Y3.0_A段_单边路径稳态"
SEG_RANGES = ((150, 690),)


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


def _rv(ser, w, ms=12):
    if ser is None:
        return None
    try:
        v = _f(ser.realized_volatility(window_seconds=w, min_samples=ms))
    except Exception:
        return None
    return v if (v is not None and v > 0.0) else None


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
    "name": NAME, "series": "Y", "version": "3.0", "category": "时段A·路径稳态",
    "session_segment": "A", "session_window_bjt": "02:30-11:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.5,
    "entry_start": 175, "entry_end": 195, "lookback": 15, "trend_lookback": 180,
    "continuous_lookback_seconds": 180, "history_lookback_seconds": 600, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.50, "max_entry_ask": 0.80, "max_spread": 0.03,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el, rem = _f(context.get("elapsed")), _f(context.get("remaining"))
    if el is None or rem is None or not (175.0 <= el <= 195.0):
        return None
    pv, sp = context.get("price"), context.get("spot")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    st = _f((context.get("round") or {}).get("start"))
    if pv is None or sp is None or ref is None or tgt is None or st is None:
        return None
    if st > 1e11:
        st /= 1000.0
    fsp = _fsp(context)
    if fsp is None or (ref - tgt) * (fsp - tgt) <= 0.0:
        return None
    side = "up" if ref > tgt else "down"
    sgn = 1.0 if side == "up" else -1.0
    q = _q(context, side, 0.50, 0.80, 0.03, 2.4)
    if q is None:
        return None
    try:
        sl60 = _f(pv.slope(60))
        sp3 = _f(sp.change(3))
    except Exception:
        return None
    rv15, rv180 = _rv(pv, 15, 5), _rv(pv, 180, 20)
    if sl60 is None or sl60 * sgn <= 0.0 or sp3 is None or sp3 * sgn < 0.0:
        return None
    if not (rv15 and rv180) or (rv15 / rv180) > 1.9:
        return None
    start_ms = int(st * 1000.0)
    cut_ms = start_ms + 150000
    try:
        raw = pv.points(el + 1.0)
    except Exception:
        return None
    pts = []
    for t, p in (raw or ()):
        tf, pf = _f(t), _f(p)
        if tf is not None and pf is not None and start_ms <= tf <= cut_ms:
            pts.append((int(tf), pf))
    if len(pts) < 80:
        return None
    band = 0.35 * rv180 * math.sqrt(150.0)
    d1 = d2 = d3 = 0
    near = itm = cov = 0.0
    ls = 0
    le = None
    lm = -1
    for t, px in pts:
        if lm >= 0 and t - lm < 3000:
            continue
        lm = t
        e = (t - start_ms) / 1000.0
        dist = px - tgt
        sd = 1 if dist > 0.0 else (-1 if dist < 0.0 else ls)
        if le is not None:
            dt = max(0.0, e - le)
            cov += dt
            if abs(dist) <= band:
                near += dt
            if dist * sgn > 0.0:
                itm += dt
        if ls != 0 and sd != 0 and sd != ls:
            if e < 60.0:
                d1 += 1
            elif e < 120.0:
                d2 += 1
            else:
                d3 += 1
        if sd != 0:
            ls = sd
        le = e
    if cov <= 0.0 or d1 > 3 or d2 > 2 or d3 > 0 or (near / cov) > 0.25 or (itm / cov) < 0.72:
        return None
    amt = _stake(context, side, q[0], 2.0, 2.5)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "y3_clean_path",
        "metadata": {"core": NAME, "segment": "A", "entry_ask": round(q[0], 4), "d1": d1, "d2": d2, "near_r": round(near / cov, 3), "itm_r": round(itm / cov, 3)},
    }
