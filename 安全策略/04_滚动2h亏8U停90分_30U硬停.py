# -*- coding: utf-8 -*-
NAME = "滚动2h亏8U停90分 + 30U硬停"
DESCRIPTION = "单笔/单局5U，滚动2小时内净亏损达到8U冷静90分钟自动恢复，峰值回撤30U硬停"

LIMITS = {
    "max_order_usdt": 5.0,
    "max_round_gross_usdt": 5.0,
    "rolling_loss_window_minutes": 120,
    "rolling_loss_limit_usdt": 8.0,
    "loss_cooldown_minutes": 90,
    "max_peak_drawdown_usdt": 30.0,
    "allow_flip": True,
    "allow_reentry": True,
}
