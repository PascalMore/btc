# -*- coding: utf-8 -*-
"""AA2.0_C段_尾盘压单回补

时段：🔴 C段（北京时间 21:30-02:30，高波动期：跳价、反穿、突发波动较多）。
全量 8,233 局精确 FOK 实测参考：N=78, WR=84.6%, PnL=+10.22U, DD=6.23U（12-23~12-25: +1.18U）。
核心逻辑：
- elapsed ∈ [225, 288] 记录盘口，[240, 288] 触发；
- 当领先合约中间价低于 15s 前、且近 10s 卖方挂单持续偏厚（均值 > 0.35）时逆向接回；
- ask ∈ [0.72, 0.90]，spread ≤ 0.02，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math

ENABLED = True
NAME = "AA2.0_C段_尾盘压单回补"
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
    "name": NAME, "series": "AA", "version": "2.0", "category": "时段C·尾盘回补",
    "session_segment": "C", "session_window_bjt": "21:30-02:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.0,
    "entry_start": 225, "entry_end": 288, "lookback": 5, "trend_lookback": 20,
    "continuous_lookback_seconds": 20, "history_lookback_seconds": 300, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.72, "max_entry_ask": 0.90, "max_spread": 0.02,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el = _f(context.get("elapsed"))
    if el is None or not (225.0 <= el <= 288.0):
        return None
    sec = int(el)
    ub = _f(context.get("up_bid"))
    ua = _f(context.get("up_ask"))
    ubs = _f(context.get("up_bid_size"))
    uas = _f(context.get("up_ask_size"))
    if None in (ub, ua, ubs, uas) or not (0.0 < ub < ua < 1.0) or min(ubs, uas) <= 0.0:
        return None
    mid = 0.5 * (ub + ua)
    imb = (ubs - uas) / (ubs + uas)
    tape = (context.get("state") or {}).setdefault("round", {}).setdefault("book_tape", {})
    if sec in tape:
        return None
    tape[sec] = (mid, imb)
    if sec < 240 or (sec - 15) not in tape:
        return None
    mv = mid - tape[sec - 15][0]
    side = "up" if mid > 0.5 else "down"
    sgn = 1.0 if side == "up" else -1.0
    if sgn * mv >= -1e-9:
        return None
    ser = [-tape[i][1] * sgn for i in range(sec - 9, sec + 1) if i in tape]
    if len(ser) < 7:
        return None
    press = sum(ser) / len(ser)
    if press <= 0.35:
        return None
    q = _q(context, side, 0.72, 0.90, 0.02, 3.0)
    if q is None:
        return None
    amt = _stake(context, side, q[0], 2.0, 2.0)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "aa2_late_press_rev",
        "metadata": {"core": NAME, "segment": "C", "entry_ask": round(q[0], 4), "mv15": round(sgn * mv, 4), "press": round(press, 3)},
    }
