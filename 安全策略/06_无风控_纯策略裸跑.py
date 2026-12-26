# -*- coding: utf-8 -*-
NAME = "无风控(纯策略裸跑对照)"
DESCRIPTION = "关闭所有仓位/连亏/回撤限制与余额耗尽拦截，仅用于测试策略原生收益"

LIMITS = {
    "allow_flip": True,
    "allow_reentry": True,
    "unbounded_cash": True,
}
