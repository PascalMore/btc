# -*- coding: utf-8 -*-
NAME = "影子赢1局(2h清零) + 30U硬停"
DESCRIPTION = "默认推荐：单笔/单局5U，2小时内密集连亏4笔进影子观察(虚拟赢1局恢复)，峰值回撤30U硬停"

LIMITS = {
    "max_order_usdt": 5.0,
    "max_round_gross_usdt": 5.0,
    "consecutive_loss_limit": 4,
    "loss_streak_reset_minutes": 120,
    "shadow_recovery_wins": 1,
    "max_peak_drawdown_usdt": 30.0,
    "allow_flip": True,
    "allow_reentry": True,
}
