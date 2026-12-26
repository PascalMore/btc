# -*- coding: utf-8 -*-
"""一级复合策略 X3.0  三段高稳三核。A4.0 + B1.0 + C1.0，三段高胜率低回撤极简三核。"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ENABLED = True
POOL_MEMBERS = [
    {"id": 'A4.0', "file": 'A4.0_A段_越线回归确认.py', "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.6, "max_stake": 3.8, "max_stake_res": 3.8},
    {"id": 'B1.0', "file": 'B1.0_B段_反射高优锁胜.py', "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 4.5, "max_stake_res": 4.5},
    {"id": 'C1.0', "file": 'C1.0_C段_极值深V反杀.py', "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 4.5, "max_stake_res": 4.5},
]

POOL_CONFIG = {
    "tag": 'X3.0',
    "name": 'X3.0_三段高稳三核',
    "series": "X",
    "version": '3.0',
    "source_family": 'X_A4_0_B1_0_C1_0',
    "family_principle": 'A4.0 + B1.0 + C1.0，三段高胜率低回撤极简三核',
    "engine_revision": '一级复合，分层权重+同向单笔+反向否决+原成员退出',
    "consensus_boost": 1.0,
    "sat_min_daily_pnl": -2.5,
    "daily_safety_buffer": 0.5,
    "members": POOL_MEMBERS,
}

_spec = spec_from_file_location("_x_pool_engine", Path(__file__).with_name("_pool_engine.py"))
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
