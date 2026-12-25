# -*- coding: utf-8 -*-
"""F3.0_尾段视觉门控机器学习
与 F2.0 时间完全错开（仅在 CHECKS=(248,) 结算前 52s、避开 260s 后毒流）。
锁定黄金赔率区 ask ∈ [0.54, 0.68] 且预言机与去偏现货同侧，
使用人类盲标签（2,975 张图，OOF AUC=0.9690）蒸馏训练的多模态视觉教师：
  4折 Chart2DCNN (3×32×64 走势图) + 4折 PathMixer1D (6×60 全程序列) + 4折 无价差 HistGBDT
剔除底部 12% 丑陋锯齿/跳水形态并分层轻仓（1.1U / 1.6U），持有到期结算（只付一次手续费）。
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

CHECKS = (248,)
ENABLED = True

STRATEGY = {
    "name": "F3.0_尾段视觉门控机器学习",
    "series": "F",
    "version": "3.0",
    "category": "机器学习",
    "mode": "momentum",
    "stake": 1.1,
    "min_stake": 1.0,
    "max_stake": 1.7,
    "daily_safety_buffer": 0.5,
    "depth_multiplier": 1.25,
    "entry_start": 247,
    "entry_end": 250,
    "lookback": 15,
    "trend_lookback": 180,
    "continuous_lookback_seconds": 180,
    "history_lookback_seconds": 600,
    "min_clean_rounds": 0,
    "min_speed": 0.0,
    "min_impulse": 0.0,
    "min_distance": 0.0,
    "min_entry_ask": 0.54,
    "max_entry_ask": 0.68,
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
    if r_state.get("f3_done"):
        return None
    r_state["f3_done"] = True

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
    if not (0.54 <= ask_f <= 0.68) or not (0.0 < bid_f < ask_f < 1.0):
        return None
    if (ask_f - bid_f) > 0.025 or (float(asz) * ask_f) < 2.0:
        return None

    ev = _core.evaluate_f3_visual_gate(context, obs, side)
    if ev is None or ev["p_clean"] < ev["veto_thr"]:
        return None

    amount = _bounded_stake(context, side, ask_f, ev["desired_stake"])
    if amount is None:
        return None

    return {
        "side": side,
        "amount": amount,
        "hold_to_settlement": True,
        "reason": "f3_visual_gate_248s",
        "metadata": {
            "core": "F3_Visual_Gate",
            "p_clean": round(ev["p_clean"], 4),
            "p_cnn": round(ev["p_cnn"], 4),
            "p_mix": round(ev["p_mix"], 4),
            "p_gb": round(ev["p_gb"], 4),
            "stability": round(ev["stability"], 3),
        },
    }
