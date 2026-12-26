# -*- coding: utf-8 -*-
"""一级复合策略 X2.0  三段全天候旗舰池。A2+A4+A5+A6 + B1+B4+B5 + C1，全高胜率低重叠三段八核正交旗舰池。"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

ENABLED = True
POOL_MEMBERS = [
    {"id": 'A2.0', "file": 'A2.0_A段_序贯似然突破.py', "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 4.4, "max_stake_res": 4.6},
    {"id": 'A4.0', "file": 'A4.0_A段_越线回归确认.py', "enabled": True, "tier": 1, "weight": 0.95, "min_stake": 1.6, "max_stake": 3.6, "max_stake_res": 3.9},
    {"id": 'A5.0', "file": 'A5.0_A段_盘口领先折价.py', "enabled": True, "tier": 1, "weight": 0.95, "min_stake": 1.8, "max_stake": 4.2, "max_stake_res": 4.5},
    {"id": 'A6.0', "file": 'A6.0_A段_尾盘买墙锁胜.py', "enabled": True, "tier": 1, "weight": 0.90, "min_stake": 1.6, "max_stake": 3.6, "max_stake_res": 3.8},
    {"id": 'B1.0', "file": 'B1.0_B段_反射高优锁胜.py', "enabled": True, "tier": 1, "weight": 0.95, "min_stake": 1.8, "max_stake": 4.2, "max_stake_res": 4.4},
    {"id": 'B4.0', "file": 'B4.0_B段_纯扩散双斜率.py', "enabled": True, "tier": 1, "weight": 0.95, "min_stake": 1.8, "max_stake": 4.2, "max_stake_res": 4.4},
    {"id": 'B5.0', "file": 'B5.0_B段_连续顺势惯性.py', "enabled": True, "tier": 1, "weight": 0.95, "min_stake": 1.8, "max_stake": 4.2, "max_stake_res": 4.4},
    {"id": 'C1.0', "file": 'C1.0_C段_极值深V反杀.py', "enabled": True, "tier": 1, "weight": 1.00, "min_stake": 1.8, "max_stake": 4.2, "max_stake_res": 4.5},
]

POOL_CONFIG = {
    "tag": 'X2.0',
    "name": 'X2.0_三段全天候旗舰池',
    "series": "X",
    "version": '2.0',
    "source_family": 'X_A2_A4_A5_A6_B1_B4_B5_C1',
    "family_principle": 'A2+A4+A5+A6 + B1+B4+B5 + C1，全高胜率低重叠三段八核正交旗舰池',
    "engine_revision": '一级复合，分层权重+共振1.05x+反向否决+原成员退出',
    "consensus_boost": 1.05,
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
