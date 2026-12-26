# 安全策略目录说明

将自定义 `.py` 安全策略文件放入本文件夹后，点击历史回测工具栏右侧的刷新按钮即可出现在“安全策略”下拉框中。

- 文件名以 `_` 开头的文件会被忽略（例如本说明文件）。
- 切换历史回测的安全策略**不会**影响实时模拟盘和真实交易盘；实时/实盘始终使用内置 `safety.py` 的 `PAPER_LIMITS` / `REAL_LIMITS`。

## 支持的配置字段

```python
NAME = "显示在下拉框中的名称"
DESCRIPTION = "可选说明"

# 可选：覆盖内置模拟执行参数（未写的项自动继承 safety.PAPER_SETTINGS）
SETTINGS = {
    "initial_cash": 100.0,
    "latency_ms": 1000,
    "signal_max_age_seconds": 2,
    "fee_bps_override": None,
    "slippage_bps": 200,
}

# 可选：风控限制（未写的项默认为 None / True / False）
LIMITS = {
    "max_order_usdt": 5.0,                # 单笔最大买入金额（USDT）
    "max_round_gross_usdt": 5.0,          # 单局累计最大买入金额（USDT）
    "max_round_loss_usdt": None,          # 单局最大浮动亏损强平线
    "max_total_loss_usdt": None,          # 累计总亏损硬停线
    "consecutive_loss_limit": 4,          # 连续亏损触发次数
    "loss_streak_reset_minutes": 120,     # 两笔亏损间隔超过该分钟数则清零连亏计数
    "shadow_recovery_wins": 1,            # 影子观察恢复所需的连续虚拟盈利局数（优先于定时冷静期）
    "loss_cooldown_minutes": None,        # 定时冷静期分钟数（未设置 shadow_recovery_wins 时生效）
    "rolling_loss_window_minutes": None,  # 滚动净亏损统计窗口（分钟）
    "rolling_loss_limit_usdt": None,      # 滚动窗口内净亏损触发阈值（USDT，正数）
    "max_peak_drawdown_usdt": 30.0,       # 峰值回撤硬熔断线（USDT）
    "allow_flip": True,                   # 是否允许换边
    "allow_reentry": True,                # 是否允许同局重入
    "unbounded_cash": False,              # True 时忽略可用余额不足拦截（仅用于纯策略裸跑对照）
}
```

## 高级自定义钩子（可选）

如果内置规则无法满足需求，也可以在策略文件中直接定义以下任意函数（未定义的自动使用内置 `safety.py` 实现）：

- `check_order(context) -> str | None`
- `force_exit(context) -> str | None`
- `update_risk_tracker(tracker, pnl, exit_ms, limits=None, count_streak=True, streak_pnl=None) -> (tracker, events)`
- `record_shadow_trade(tracker, pnl, limits=None) -> (tracker, events)`
