# -*- coding: utf-8 -*-
"""统一安全规则文件：公共工具、模拟盘规则、真实盘规则分区负责。
规则集中管理，账户余额和盈亏账本仍独立。内置规则修改后须重新打包重启。
"""
import math

# 一、模拟盘（历史回放和实时模拟）
PAPER_SETTINGS = {
    "initial_cash": 100.0, "latency_ms": 1000,
    "signal_max_age_seconds": 2, "fee_bps_override": None,
    "slippage_bps": 200,
}
PAPER_LIMITS = {
    "max_order_usdt": 5.0, "max_round_gross_usdt": 5.0,
    "max_round_loss_usdt": None, "max_total_loss_usdt": None,
    "consecutive_loss_limit": 4, "loss_streak_reset_minutes": 120,
    "shadow_recovery_wins": 1,
    "max_peak_drawdown_usdt": 30.0,
    "allow_flip": True, "allow_reentry": True,
}

# 二、真实盘（三层统一风控：单笔/单局5U + 密集连亏4笔(2h清零)影子赢1局自动恢复 + 峰值回撤30U硬熔断）
REAL_LIMITS = {
    "max_order_usdt": 5.0, "max_round_gross_usdt": 5.0,
    "max_round_loss_usdt": None, "max_total_loss_usdt": None,
    "consecutive_loss_limit": 4, "loss_streak_reset_minutes": 120,
    "shadow_recovery_wins": 1,
    "max_peak_drawdown_usdt": 30.0,
    "allow_flip": True, "allow_reentry": True,
}
REAL_EXECUTION = {"slippage_bps": 200}

DEFAULT_POLICY_LIMITS = {
    "max_order_usdt": None,
    "max_round_gross_usdt": None,
    "max_round_loss_usdt": None,
    "max_total_loss_usdt": None,
    "consecutive_loss_limit": None,
    "loss_streak_reset_minutes": None,
    "shadow_recovery_wins": None,
    "loss_cooldown_minutes": None,
    "rolling_loss_window_minutes": None,
    "rolling_loss_limit_usdt": None,
    "max_peak_drawdown_usdt": None,
    "allow_flip": True,
    "allow_reentry": True,
    "unbounded_cash": False,
}

def new_risk_tracker(total_realized_pnl=0.0, peak_realized_pnl=None):
    total = float(total_realized_pnl or 0.0)
    peak = float(total if peak_realized_pnl is None else peak_realized_pnl)
    if peak < total:
        peak = total
    dd = max(0.0, peak - total)
    return {
        "total_realized_pnl": total,
        "peak_realized_pnl": peak,
        "current_drawdown": dd,
        "max_drawdown": dd,
        "consecutive_losses": 0,
        "last_loss_ms": None,
        "shadow_pause": False,
        "shadow_wins": 0,
        "cooldown_until_ms": None,
        "rolling_trades": [],
        "peak_drawdown_halted": False,
        "halt_ms": None,
        "halt_drawdown": None,
        "cooldown_count": 0,
    }

def update_risk_tracker(tracker, pnl, exit_ms, limits=None, count_streak=True, streak_pnl=None):
    limits = limits or {}
    pnl_v = float(pnl or 0.0)
    tracker["total_realized_pnl"] = float(tracker.get("total_realized_pnl", 0.0)) + pnl_v
    total = tracker["total_realized_pnl"]
    peak = max(float(tracker.get("peak_realized_pnl", total)), total)
    tracker["peak_realized_pnl"] = peak
    dd = max(0.0, peak - total)
    tracker["current_drawdown"] = dd
    tracker["max_drawdown"] = max(float(tracker.get("max_drawdown", 0.0)), dd)

    events = {
        "shadow_pause_triggered": False,
        "cooldown_triggered": False,
        "peak_drawdown_triggered": False,
        "current_drawdown": dd,
    }

    dd_cap = limits.get("max_peak_drawdown_usdt")
    if _finite(dd_cap) and dd >= float(dd_cap) - 1e-9:
        if not tracker.get("peak_drawdown_halted"):
            events["peak_drawdown_triggered"] = True
            tracker["halt_ms"] = int(exit_ms)
            tracker["halt_drawdown"] = dd
        tracker["peak_drawdown_halted"] = True

    if count_streak:
        s_pnl = pnl_v if streak_pnl is None else float(streak_pnl)
        k_lim = limits.get("consecutive_loss_limit")
        reset_min = limits.get("loss_streak_reset_minutes")
        if s_pnl < -1e-9:
            prev_ms = tracker.get("last_loss_ms")
            if _finite(reset_min) and _finite(prev_ms) and int(exit_ms) - int(prev_ms) >= int(round(float(reset_min) * 60_000)):
                tracker["consecutive_losses"] = 0
            tracker["consecutive_losses"] = int(tracker.get("consecutive_losses", 0)) + 1
            tracker["last_loss_ms"] = int(exit_ms)
            if _finite(k_lim) and tracker["consecutive_losses"] >= int(k_lim):
                if _finite(limits.get("shadow_recovery_wins")):
                    tracker["shadow_pause"] = True
                    tracker["shadow_wins"] = 0
                    tracker["consecutive_losses"] = 0
                    tracker["last_loss_ms"] = None
                    tracker["cooldown_count"] = int(tracker.get("cooldown_count", 0)) + 1
                    events["shadow_pause_triggered"] = True
                elif _finite(limits.get("loss_cooldown_minutes")):
                    tracker["cooldown_until_ms"] = int(exit_ms) + int(round(float(limits["loss_cooldown_minutes"]) * 60_000))
                    tracker["consecutive_losses"] = 0
                    tracker["last_loss_ms"] = None
                    tracker["cooldown_count"] = int(tracker.get("cooldown_count", 0)) + 1
                    events["cooldown_triggered"] = True
        elif s_pnl > 1e-9:
            tracker["consecutive_losses"] = 0
            tracker["last_loss_ms"] = None

        win_min = limits.get("rolling_loss_window_minutes")
        roll_lim = limits.get("rolling_loss_limit_usdt")
        if _finite(win_min) and _finite(roll_lim):
            win_ms = int(round(float(win_min) * 60_000))
            rolling = tracker.setdefault("rolling_trades", [])
            rolling.append([int(exit_ms), s_pnl])
            cutoff_ms = int(exit_ms) - win_ms
            rolling[:] = [item for item in rolling if int(item[0]) >= cutoff_ms]
            roll_net = sum(float(item[1]) for item in rolling)
            if roll_net <= -float(roll_lim) + 1e-9:
                tracker["rolling_trades"] = []
                if _finite(limits.get("shadow_recovery_wins")):
                    tracker["shadow_pause"] = True
                    tracker["shadow_wins"] = 0
                    tracker["consecutive_losses"] = 0
                    tracker["last_loss_ms"] = None
                    tracker["cooldown_count"] = int(tracker.get("cooldown_count", 0)) + 1
                    events["shadow_pause_triggered"] = True
                elif _finite(limits.get("loss_cooldown_minutes")):
                    tracker["cooldown_until_ms"] = int(exit_ms) + int(round(float(limits["loss_cooldown_minutes"]) * 60_000))
                    tracker["consecutive_losses"] = 0
                    tracker["last_loss_ms"] = None
                    tracker["cooldown_count"] = int(tracker.get("cooldown_count", 0)) + 1
                    events["cooldown_triggered"] = True

    return tracker, events

def record_shadow_trade(tracker, pnl, limits=None):
    """Record a virtual trade result while in shadow observation mode; never alters real PnL."""
    req = max(1, int((limits or {}).get("shadow_recovery_wins") or 1))
    pnl_v = float(pnl or 0.0)
    if pnl_v > 1e-9:
        tracker["shadow_wins"] = int(tracker.get("shadow_wins", 0)) + 1
        if tracker["shadow_wins"] >= req:
            tracker["shadow_pause"] = False
            tracker["shadow_wins"] = 0
            tracker["consecutive_losses"] = 0
            tracker["last_loss_ms"] = None
            return tracker, {"shadow_recovered": True, "shadow_pnl": pnl_v}
    else:
        tracker["shadow_wins"] = 0
    return tracker, {"shadow_recovered": False, "shadow_pnl": pnl_v}

def entry_budget_status(profile, account):
    """Explain the strategy's admission budget before decide() can return None."""
    minimum = max(0.0, float(profile.get('min_stake', 0.0)))
    dd_cap = account.get('max_peak_drawdown_usdt')
    dd_now = account.get('peak_drawdown')
    if account.get('peak_drawdown_halted') or (_finite(dd_cap) and _finite(dd_now) and float(dd_now) >= float(dd_cap) - 1e-9):
        text = '峰值回撤熔断：当前回撤 %.2fU / 上限 %.2fU' % (float(dd_now or 0.0), float(dd_cap)) if _finite(dd_cap) else '峰值回撤熔断：已暂停开仓'
        return dict(blocked=True, reason='peak_drawdown_limit', available=0.0, minimum=minimum, text=text)
    if account.get('shadow_pause'):
        sw = int(account.get('shadow_wins', 0) or 0)
        req = int(account.get('shadow_recovery_wins') or 1)
        text = '连亏影子观察中（虚拟赢 %d/%d 局自动恢复）' % (sw, req)
        return dict(blocked=True, reason='shadow_pause', available=0.0, minimum=minimum, text=text)
    if account.get('in_loss_cooldown'):
        text = '风控冷静期中，暂缓开仓'
        return dict(blocked=True, reason='loss_cooldown', available=0.0, minimum=minimum, text=text)
    cash = max(0.0, float(account.get('available_cash') or 0.0))
    cap = account.get('max_order_usdt')
    usable = min(cash, float(cap)) if _finite(cap) else cash
    strategy_cap = profile.get('max_stake')
    if _finite(strategy_cap):usable = min(usable, strategy_cap)
    blocked = usable <= 1e-9 or usable+1e-9 < minimum
    reason = 'cash_budget' if blocked else ''
    text = '额度不足：可投入 %.4fU，最低 %.4fU' % (usable, minimum) if blocked else '可投入 %.4fU' % usable
    return dict(blocked=blocked, reason=reason, available=usable, minimum=minimum, text=text)

# 原模拟引擎接口的兼容别名，只指向模拟盘规则。
SETTINGS = PAPER_SETTINGS
LIMITS = PAPER_LIMITS

# 三、公共工具（不保存任何账户状态）
def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

def _check(context, limits, initial_cash=None):
    amount, cash = context.get("amount"), context.get("available_cash")
    spent, daily = context.get("round_gross_spent"), context.get("daily_realized_pnl")
    total = context.get("total_realized_pnl")
    if not all(_finite(v) for v in (amount, cash, spent, daily, total)) or amount <= 0:
        return "invalid_risk_state"
    if not limits.get("unbounded_cash") and amount > cash + 1e-9:
        return "insufficient_cash"
    cap = limits.get("max_order_usdt")
    if cap is not None and amount > cap + 1e-9:
        return "max_order_usdt"
    cap = limits.get("max_round_gross_usdt")
    if cap is not None and spent + amount > cap + 1e-9:
        return "max_round_gross_usdt"
    if context.get("action") == "flip_buy" and not limits.get("allow_flip", True):
        return "flip_disabled"
    cap = limits.get("max_total_loss_usdt")
    if cap is not None and (total <= -cap + 1e-9 or
            (_finite(initial_cash) and cash <= initial_cash-cap+1e-9)):
        return "total_loss_limit"
    dd_cap = limits.get("max_peak_drawdown_usdt")
    if dd_cap is not None:
        dd_now = context.get("peak_drawdown")
        if context.get("peak_drawdown_halted") or (_finite(dd_now) and float(dd_now) >= float(dd_cap) - 1e-9):
            return "peak_drawdown_limit"
    if context.get("shadow_pause") and not context.get("is_shadow"):
        return "shadow_pause"
    cd_until = context.get("cooldown_until_ms")
    now_ms = context.get("now_ms")
    if _finite(cd_until) and _finite(now_ms) and float(now_ms) < float(cd_until):
        return "loss_cooldown"
    return None

def _exit(context, limits):
    cap, pnl = limits["max_round_loss_usdt"], context.get("net_profit")
    if cap is not None and _finite(pnl) and pnl <= -cap:
        return "safety_round_loss"
    return None

# 四、模拟盘入口
def check_order(context):
    return _check(context, PAPER_LIMITS, PAPER_SETTINGS["initial_cash"])

def force_exit(context):
    return _exit(context, PAPER_LIMITS)

# 五、真实盘入口
def real_execution_defaults():
    return {"max_order_usdt": REAL_LIMITS["max_order_usdt"],
            "max_round_usdt": REAL_LIMITS["max_round_gross_usdt"],
            "consecutive_loss_limit": REAL_LIMITS["consecutive_loss_limit"],
            "loss_streak_reset_minutes": REAL_LIMITS["loss_streak_reset_minutes"],
            "shadow_recovery_wins": REAL_LIMITS["shadow_recovery_wins"],
            "max_peak_drawdown_usdt": REAL_LIMITS["max_peak_drawdown_usdt"],
            "slippage_bps": REAL_EXECUTION["slippage_bps"]}

def market_order_metadata_allows(market):
    from execution_model import market_status_allows_trading
    return (market_status_allows_trading(market.get('status'))
            and market_status_allows_trading(market.get('tradingStatus')))

def check_real_order(context):
    reason = _check(context, REAL_LIMITS)
    if reason:
        return reason
    return None if context.get("market_ready", False) else "market_data_unavailable"

def real_refusal_message(reason):
    messages = {
        "invalid_risk_state": "真实风控数据无效，拒绝买入",
        "insufficient_cash": "真实账户可用余额不足",
        "max_order_usdt": f"超过单笔{REAL_LIMITS['max_order_usdt']}U硬上限",
        "max_round_gross_usdt": f"超过单局{REAL_LIMITS['max_round_gross_usdt']}U硬上限",
        "total_loss_limit": "达到真实账户累计亏损停盘线",
        "shadow_pause": f"连续亏损{REAL_LIMITS['consecutive_loss_limit']}笔，进入影子观察（虚拟赢{REAL_LIMITS['shadow_recovery_wins']}局自动恢复）",
        "peak_drawdown_limit": f"峰值回撤达到{REAL_LIMITS['max_peak_drawdown_usdt']}U硬熔断停盘线，请人工排查后重置",
        "flip_disabled": "真实盘未开启换边",
        "market_data_unavailable": "行情或盘口不完整",
    }
    return messages.get(reason, reason)

class RealSignalSafety:
    """供共用信号引擎使用；真实风控始终读取真实账户和账本。"""
    LIMITS = REAL_LIMITS

    def __init__(self, account_provider):
        self.account_provider = account_provider

    def check_order(self, context):
        actual = dict(self.account_provider())
        actual.update(amount=context.get("amount"), action=context.get("action", "entry_buy"))
        return check_real_order(actual)

    def force_exit(self, context):
        return _exit(context, REAL_LIMITS)


class LivePaperSafety:
    """Live estimates use real order/round/daily caps, with their own account."""
    LIMITS = REAL_LIMITS

    def check_order(self, context):
        return _check(context, REAL_LIMITS)

    def force_exit(self, context):
        return _exit(context, REAL_LIMITS)
