# -*- coding: utf-8 -*-
"""一级复合策略 Q2.1  纯物理五核全天候正交池（零机器学习）。

组成：B4.0(纯扩散双斜率) + B3.0(方差压缩锚定) + B1.0(反射高优锁胜) + A4.0(A段越线回归) + E1.0(24h稳态路径，夜盘加固)。
核心改进（经 12天熊市 2,777局 + 694局纯样本外消融双向验证）：
1. 开启防接刀下限 min_entry_ask=0.46 / max_entry_ask=0.86，激活引擎内置延迟闪崩保护（<0.41拒单）；
2. 加固 E1.0 夜盘（21:00–08:00 BJT）：补齐去偏币安现货同侧校验、无量纲 3s 现货护栏、点差 <=0.03、
   解除 180s 瞬时负斜率永久锁死，并将 screen_v13 的 near_band 改为按 BTC 价格比例缩放（锚定 $50,000）；
3. 高价区仓位纪律：B1.0 上限降至 3.2U、B4.0 上限降至 3.5U，且 ask > 0.78 时禁用共振放大，消除高价重仓不对称尾险。
"""
import math
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ENABLED = True

_KS_SPEC = spec_from_file_location("_q21_kelly_sizing", Path(__file__).with_name("_kelly_sizing.py"))
_KS = module_from_spec(_KS_SPEC)
_KS_SPEC.loader.exec_module(_KS)


def _finite(x):
    return x is not None and not isinstance(x, bool) and math.isfinite(float(x))


def _e1_price_scaled_params(context, params):
    """将 E1.0 的美元绝对 near_band 改为按 BTC 目标价等比缩放（锚定 $50,000）。"""
    tgt = context.get("target")
    if _finite(tgt) and float(tgt) > 0.0:
        scale = float(tgt) / 50000.0
        return dict(params, minimum_near_band=8.0 * scale, maximum_near_band=30.0 * scale)
    return params


def _e1_night_hardened_post(context, plan, round_ns, _session_ns, hour):
    """加固 E1.0 夜盘（21:00–08:00 BJT）：解除 180s 瞬时锁死 + 补齐去偏币安现货校验与点差上限。"""
    if plan is None:
        # 修复 B5.0 夜盘 180s 瞬时 slope_60 微负永久锁死 181–185s 窗口的问题
        if round_ns.get("v13_nt_screened") and round_ns.get("v13_nt_blocked"):
            round_ns.pop("v13_nt_blocked", None)
        return None

    if not isinstance(plan, dict) or plan.get("side") not in ("up", "down"):
        return None

    is_night = (hour is None) or not (8 <= hour < 21)
    if not is_night:
        return plan

    side = plan["side"]
    direction = 1.0 if side == "up" else -1.0
    ask = context.get(side + "_ask")
    bid = context.get(side + "_bid")
    target = context.get("target")
    pv = context.get("price")
    sp = context.get("spot")
    if not all(_finite(v) for v in (ask, bid, target)) or pv is None or sp is None:
        return None

    if (float(ask) - float(bid)) > 0.03 + 1e-9:
        return None
    if not sp.has_continuous(120):
        return None

    fair_sp = _KS.fair_spot(context, window_seconds=60, min_samples=15, max_age_ms=2000)
    if not _finite(fair_sp) or (float(fair_sp) - float(target)) * direction <= 0.0:
        return None

    sp3 = sp.change(3)
    if not _finite(sp3):
        return None
    rv180 = pv.realized_volatility(window_seconds=180, min_samples=20)
    sig_ref = max(0.20, float(rv180)) if _finite(rv180) else 1.5
    if float(sp3) * direction < -0.4 * sig_ref:
        return None

    return plan


POOL_MEMBERS = [
    {"id": "B4.0", "file": "B4.0_B段_纯扩散双斜率.py", "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 3.5, "max_stake_res": 3.7},
    {"id": "B3.0", "file": "B3.0_B段_方差压缩锚定.py", "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.6, "max_stake": 3.5, "max_stake_res": 3.8},
    {"id": "B1.0", "file": "B1.0_B段_反射高优锁胜.py", "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 3.2, "max_stake_res": 3.4},
    {"id": "A4.0", "file": "A4.0_A段_越线回归确认.py", "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.6, "max_stake": 3.8, "max_stake_res": 4.0},
    {
        "id": "E1.0",
        "file": "E1.0_稳态路径持有.py",
        "enabled": True,
        "tier": 1,
        "weight": 1.00,
        "min_stake": 1.5,
        "max_stake": 3.5,
        "max_stake_res": 3.8,
        "pre_params": _e1_price_scaled_params,
        "post_decide": _e1_night_hardened_post,
    },
]

POOL_CONFIG = {
    "tag": "Q2.1",
    "name": "Q2.1_纯物理五核全天候",
    "series": "Q",
    "version": "2.1",
    "source_family": "Q_B4_B3_B1_A4_E1_Hardened",
    "family_principle": "A4(凌晨回归)+B1/B3/B4(白天三物理机制)+E1(全天稳态+夜盘现货补盲)，零ML跨熊牛正交五核",
    "engine_revision": "一级复合，math.floor下取整+min_entry_ask=0.46防接刀+E1夜盘现货护栏+高价区禁共振控仓",
    "consensus_boost": 1.05,
    "no_res_above_ask": 0.78,
    "min_entry_ask": 0.46,
    "max_entry_ask": 0.86,
    "sat_min_daily_pnl": -2.5,
    "daily_safety_buffer": 0.5,
    "members": POOL_MEMBERS,
}

_spec = spec_from_file_location("_q21_pool_engine", Path(__file__).with_name("_pool_engine.py"))
_engine = module_from_spec(_spec)
_spec.loader.exec_module(_engine)
STRATEGY, decide, should_exit = _engine.build_pool_strategy(POOL_CONFIG)
STRATEGY.update(
    category="一级复合",
    lookback=15,
    trend_lookback=180,
    continuous_lookback_seconds=180,
    max_spread=0.035,
    stake=2.0,
    exit_remaining=0,
)
