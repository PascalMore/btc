# -*- coding: utf-8 -*-
"""Z4.0_B段_单边回撤接力

时段：🟢 B段（北京时间 11:30-21:30，相对稳定期：波动较低，反复穿线较少）。
全量 8,233 局精确 FOK 实测参考：N=43, WR=81.4%, PnL=+11.20U, DD=4.60U（三段全正，12-23~12-25: +3.98U）。
核心逻辑：
- elapsed ∈ [145, 238] 且 rem > 52；双源同侧；120s 趋势效率 ≥ 0.35、同侧占比 ≥ 0.75、近 60s 零跨线；
- 60s 峰值回撤 ≥ 0.25σ√60 后 5s 现货重新顺势启动、盘口 OFI10 ≥ 0，t4 估值 ≥ breakeven + 0.015；
- ask ∈ [0.52, 0.78]，spread ≤ 0.025，持有到期。
状态：独立自包含研究候选，待对比淘汰。
"""
import math

ENABLED = True
NAME = "Z4.0_B段_单边回撤接力"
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


def _t4(x):
    s = x / math.sqrt(x * x + 4.0)
    return 0.5 + 0.75 * (s - (s ** 3) / 3.0)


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
    "name": NAME, "series": "Z", "version": "4.0", "category": "时段B·回撤接力",
    "session_segment": "B", "session_window_bjt": "11:30-21:30",
    "mode": "momentum", "stake": 2.0, "min_stake": 1.0, "max_stake": 2.5,
    "entry_start": 145, "entry_end": 238, "lookback": 15, "trend_lookback": 180,
    "continuous_lookback_seconds": 180, "history_lookback_seconds": 600, "min_clean_rounds": 0,
    "min_speed": 0.0, "min_impulse": 0.0, "min_distance": 0.0,
    "min_entry_ask": 0.52, "max_entry_ask": 0.78, "max_spread": 0.025,
    "tp": None, "stop_loss": None, "exit_remaining": 0, "flip_multiple": 0.0, "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def decide(context):
    if not _in_seg(context) or not _ok(context):
        return None
    el, rem = _f(context.get("elapsed")), _f(context.get("remaining"))
    if el is None or rem is None or rem <= 52.0 or not (145.0 <= el <= 238.0):
        return None
    pv, sp, bk = context.get("price"), context.get("spot"), context.get("book")
    ref, tgt = _f(context.get("reference")), _f(context.get("target"))
    if pv is None or sp is None or bk is None or ref is None or tgt is None:
        return None
    fsp = _fsp(context)
    if fsp is None or (ref - tgt) * (fsp - tgt) <= 0.0:
        return None
    side = "up" if ref > tgt else "down"
    sgn = 1.0 if side == "up" else -1.0
    q = _q(context, side, 0.52, 0.78, 0.025, 2.4)
    if q is None:
        return None
    vals = [ref]
    for i in range(5, 121, 5):
        try:
            v = _f(pv.at(i, max_age_seconds=4))
        except Exception:
            v = None
        if v is None:
            return None
        vals.append(v)
    s120 = [sgn * (v - tgt) for v in vals]
    dlt = [sgn * (x - y) for x, y in zip(vals, vals[1:])]
    vol = math.sqrt(sum(d * d for d in dlt) / 120.0)
    if vol <= 0.05:
        return None
    eff = (s120[0] - s120[-1]) / max(0.01, sum(abs(d) for d in dlt))
    abv = sum(x > 0.0 for x in s120) / len(s120)
    c60 = sum((x > 0.0) != (y > 0.0) for x, y in zip(s120[:13], s120[1:13]))
    ret = (max(s120[:13]) - s120[0]) / (vol * math.sqrt(60.0))
    if eff < 0.35 or abv < 0.75 or c60 > 0 or ret < 0.25:
        return None
    try:
        sp5 = _f(sp.change(5))
    except Exception:
        return None
    if sp5 is None or sp5 * sgn <= 0.0:
        return None
    try:
        ofi = _f(bk.order_flow_imbalance(side, 10, True))
    except Exception:
        ofi = None
    if ofi is not None and ofi < 0.0:
        return None
    p = _t4(min(abs(ref - tgt), abs(fsp - tgt)) / (vol * math.sqrt(rem)) * SQRT2)
    be = _be(context, q[0])
    if p - be < 0.015:
        return None
    amt = _stake(context, side, q[0], 2.0, 2.5)
    if amt is None:
        return None
    return {
        "side": side, "amount": amt, "hold_to_settlement": True, "reason": "z4_pullback_resume",
        "metadata": {"core": NAME, "segment": "B", "entry_ask": round(q[0], 4), "eff": round(eff, 3), "ret": round(ret, 3), "fair_p": round(p, 4)},
    }
