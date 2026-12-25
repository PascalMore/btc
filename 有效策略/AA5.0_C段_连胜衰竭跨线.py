# -*- coding: utf-8 -*-
"""AA5.0_C段_连胜衰竭跨线

时段：🔴 C段（北京时间 21:30-02:30，高波动期：跳价、反穿、突发波动较多）。
全量 8,233 局精确 FOK 实测参考：N=44, WR=70.5%, PnL=+4.89U, DD=7.20U。
核心逻辑：
- elapsed ∈ [145, 245]；前序 ≥ 3 局连续同向结算后，本局近 60s 内已至少跨线 1 次；
- 预言机与去偏现货双双反转站稳反侧 ≥ $15 且 3s 现货未急反（≥-$1）；
- ask ∈ [0.44, 0.74]，spread ≤ 0.025，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math

ENABLED = True
NAME = "AA5.0_C段_连胜衰竭跨线"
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


def _crosses(pv, ref, tgt, lb=60, step=5):
    vals = [float(ref)]
    for k in range(step, lb + 1, step):
        try:
            v = _f(pv.at(k, max_age_seconds=4))
        except Exception:
            v = None
        if v is None:
            return 99
        vals.append(v)
    sg = [1 if v > tgt else (-1 if v < tgt else 0) for v in vals]
    sg = [x for x in sg if x != 0]
    return sum(1 for a, b in zip(sg, sg[1:]) if a != b) if len(sg) > 1 else 0


def _streak(ctx):
    rs = (ctx.get("state") or {}).setdefault("round", {})
    if "_st" in rs:
        return rs["_st"]
    rv = ctx.get("rounds")
    cs = _f((ctx.get("round") or {}).get("start"))
    if rv is None or cs is None:
        rs["_st"] = (None, 0)
        return rs["_st"]
    if cs > 1e11:
        cs /= 1000.0
    try:
        rows = rv.at_elapsed(150.0, 2400.0)
    except Exception:
        rs["_st"] = (None, 0)
        return rs["_st"]
    if not rows:
        rs["_st"] = (None, 0)
        return rs["_st"]
    exp = int(cs) - 300
    if int(rows[0]["start"]) != exp:
        rs["_st"] = (None, 0)
        return rs["_st"]
    fw = int(rows[0]["winner"])
    cnt = 0
    for row in rows:
        if int(row["start"]) != exp or int(row["winner"]) != fw:
            break
        cnt += 1
        exp -= 300
    rs["_st"] = ("up" if fw > 0 else "down", cnt) if fw != 0 else (None, 0)
    return rs["_st"]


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
    "name": NAME, "series": "AA", "version": "5.0", "category": "时段C·连胜衰竭",
    "session_segment": "C", "session_window_bjt": "21:30-02:30",
    "mode": "momentum", "stake": 1.8, "min_stake": 1.0, "max_stake": 2.0,
    "entry_start": 145, "entry_end": 245, "lookback": 15, "trend_lookback": 180,
    "continuous_lookback_seconds": 180, "history_lookback_seconds": 2400, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.44, "max_entry_ask": 0.74, "max_spread": 0.025,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el = _f(context.get("elapsed"))
    if el is None or not (145.0 <= el <= 245.0):
        return None
    pv, sp = context.get("price"), context.get("spot")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    if pv is None or sp is None or ref is None or tgt is None:
        return None
    prev, cnt = _streak(context)
    if prev not in ("up", "down") or cnt < 3:
        return None
    side = "down" if prev == "up" else "up"
    sgn = 1.0 if side == "up" else -1.0
    if sgn * (ref - tgt) < 15.0:
        return None
    fsp = _fsp(context)
    if fsp is None or sgn * (fsp - tgt) < 15.0:
        return None
    c60 = _crosses(pv, ref, tgt, 60, 5)
    if c60 == 99 or c60 < 1:
        return None
    try:
        sp3 = _f(sp.change(3))
    except Exception:
        return None
    if sp3 is None or sp3 * sgn < -1.0:
        return None
    q = _q(context, side, 0.44, 0.74, 0.025, 2.4)
    if q is None:
        return None
    amt = _stake(context, side, q[0], 1.8, 2.0)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "aa5_streak_flip",
        "metadata": {"core": NAME, "segment": "C", "entry_ask": round(q[0], 4), "streak": cnt, "c60": c60},
    }
