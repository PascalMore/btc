# -*- coding: utf-8 -*-
"""H1.0_中盘多模态元标签
离散时刻 CHECKS=(180, 195) 彻底杜绝 1Hz 连续接刀逆向选择！
锁定黄金赔率区 ask ∈ [0.53, 0.65] 且预言机与去偏现货同侧，
用 4折强正则 Meta-Ensemble（Ridge ROI + 浅层 L2=25 HistGBDT ROI + 无价差人类路径纯净度 Logistic）
踢除底部 18% 劣质形态陷阱并分层轻仓（1.1U / 1.7U），持有到期结算（只付一次手续费）。
严格基于 2026-11-26 ~ 2026-12-09 嵌套 4 折净化时间前推训练，纯 NumPy 零外部 ML 依赖。
"""
from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

_CORE_KEY = "_btc_ml_v5_core"
_core = sys.modules.get(_CORE_KEY)
if _core is None:
    _core_path = Path(__file__).resolve().with_name("_ml_v5_core.py")
    _spec = importlib.util.spec_from_file_location(_CORE_KEY, str(_core_path))
    _core = importlib.util.module_from_spec(_spec)
    sys.modules[_CORE_KEY] = _core
    _spec.loader.exec_module(_core)

CHECKS = (180, 195)
ENABLED = True

STRATEGY = {
    "name": "H1.0_中盘多模态元标签",
    "series": "H",
    "version": "1.0",
    "category": "机器学习",
    "mode": "momentum",
    "stake": 1.1,
    "min_stake": 1.0,
    "max_stake": 1.8,
    "daily_safety_buffer": 0.5,
    "depth_multiplier": 1.25,
    "entry_start": 180,
    "entry_end": 196,
    "lookback": 15,
    "trend_lookback": 180,
    "continuous_lookback_seconds": 180,
    "history_lookback_seconds": 600,
    "min_clean_rounds": 0,
    "min_speed": 0.0,
    "min_impulse": 0.0,
    "min_distance": 0.0,
    "min_entry_ask": 0.53,
    "max_entry_ask": 0.65,
    "max_spread": 0.025,
    "tp": None,
    "stop_loss": None,
    "exit_remaining": 0,
    "flip_multiple": 0.0,
    "flip_min_impulse": 9999.0,
    "allow_reentry": False,
}


def _bounded_stake(context: dict, side: str, ask: float, desired: float) -> float | None:
    acct = context.get("account") or {}
    cash = acct.get("available_cash")
    if not _core.finite(cash):
        return None
    limits = [float(desired), float(cash), float(STRATEGY["max_stake"])]
    cap = acct.get("max_order_usdt")
    if _core.finite(cap):
        limits.append(float(cap))
    rem_risk = acct.get("daily_remaining_risk")
    if _core.finite(rem_risk):
        limits.append(max(0.0, float(rem_risk) - float(STRATEGY["daily_safety_buffer"])))
    depth = context.get(side + "_ask_size")
    if not _core.finite(depth) or float(depth) <= 0.0:
        return None
    limits.append((float(depth) * float(ask)) / float(STRATEGY["depth_multiplier"]))
    amount = math.floor((min(limits) + 1e-9) * 100.0) / 100.0
    if amount < float(STRATEGY["min_stake"]):
        return None
    return amount


def decide(context):
    if context.get("position") or not (context.get("data_quality") or {}).get("ready", False):
        return None
    el = context.get("elapsed")
    if not _core.finite(el):
        return None
    sec = int(float(el))
    if sec not in CHECKS:
        return None

    r_state = (context.get("state") or {}).setdefault("round", {})
    if r_state.get("f2_done"):
        return None
    seen = r_state.setdefault("f2_seen", set())
    if sec in seen:
        return None
    seen.add(sec)

    fee_bps = context.get("fee_rate_bps")
    if not _core.finite(fee_bps) or not (0.0 <= float(fee_bps) <= 200.0):
        return None

    obs = _core.extract_v5_full_round_obs(context)
    if obs is None:
        return None
    d_ref = float(obs["ref_diff"][-1])
    d_fsp = float(obs["fsp_diff"][-1])
    if d_ref * d_fsp <= 0.0:
        return None

    side = "up" if d_ref > 0.0 else "down"
    ask = context.get(side + "_ask")
    bid = context.get(side + "_bid")
    asz = context.get(side + "_ask_size")
    if not all(_core.finite(v) for v in (ask, bid, asz)):
        return None
    ask_f, bid_f = float(ask), float(bid)
    if not (0.53 <= ask_f <= 0.65) or not (0.0 < bid_f < ask_f < 1.0):
        return None
    if (ask_f - bid_f) > 0.025 or (float(asz) * ask_f) < 2.0:
        return None

    ev = _core.evaluate_f2_mid_meta(context, obs, side)
    if ev is None or ev["meta_score"] < ev["veto_thr"]:
        return None

    amount = _bounded_stake(context, side, ask_f, ev["desired_stake"])
    if amount is None:
        return None

    r_state["f2_done"] = True
    return {
        "side": side,
        "amount": amount,
        "hold_to_settlement": True,
        "reason": f"f2_meta_{sec}s",
        "metadata": {
            "core": "F2_Mid_Meta",
            "sec": sec,
            "meta_score": round(ev["meta_score"], 4),
            "s_ridge": round(ev["s_ridge"], 4),
            "s_gb": round(ev["s_gb"], 4),
            "s_hum": round(ev["s_hum"], 4),
            "stability": round(ev["stability"], 3),
        },
    }
