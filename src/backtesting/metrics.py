"""Backtesting performance metrics."""
import numpy as np
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class TradeMetrics:
    """Metrics for a single trade."""
    entry_time: datetime
    exit_time: datetime
    direction: str
    entry_price: float
    exit_price: float
    volume: float
    gross_profit: float
    net_profit: float
    realized_r: float
    holding_hours: float
    strategy: str = "unknown"


def calculate_metrics(trades: List[TradeMetrics], initial_capital: float, rollover: int = 0) -> Dict[str, Any]:
    """Calculate comprehensive backtest metrics."""
    if not trades:
        return _empty_metrics()

    # Basic counts
    total_trades = len(trades)
    winners = [t for t in trades if t.net_profit > 0]
    losers = [t for t in trades if t.net_profit < 0]
    winning_trades = len(winners)
    losing_trades = len(losers)
    win_rate = winning_trades / total_trades * 100

    # Profit/Loss
    gross_profit = sum(max(0, t.gross_profit) for t in trades)
    gross_loss = -sum(min(0, t.gross_profit) for t in trades)
    net_profit = sum(t.net_profit for t in trades)
    net_return_pct = net_profit / initial_capital * 100

    # Profit factor
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')

    # Average win/loss
    avg_win = sum(t.net_profit for t in winners) / winning_trades if winning_trades > 0 else 0
    avg_loss = -sum(t.net_profit for t in losers) / losing_trades if losing_trades > 0 else 0

    # Expectancy
    expectancy = net_profit / total_trades

    # R-metrics
    realized_rs = [t.realized_r for t in trades]
    avg_realized_r = np.mean(realized_rs)
    median_realized_r = np.median(realized_rs)

    # Risk/Reward
    risk_rewards = [abs(t.realized_r) for t in trades if t.realized_r != 0]
    avg_risk_reward = np.mean(risk_rewards) if risk_rewards else 0

    # Drawdown
    equity_curve = _calculate_equity_curve(trades, initial_capital)
    max_drawdown, max_drawdown_pct = _calculate_max_drawdown(equity_curve, initial_capital)

    # Sharpe ratio
    returns = _calculate_returns(trades, initial_capital, rollover)
    sharpe_ratio = _calculate_sharpe(returns)
    sortino_ratio = _calculate_sortino(returns)

    # Recovery factor
    recovery_factor = net_profit / max_drawdown if max_drawdown > 0 else 0

    # Largest trades
    largest_win = max((t.net_profit for t in winners), default=0)
    largest_loss = min((t.net_profit for t in losers), default=0)

    # Holding duration
    avg_holding = np.mean([t.holding_hours for t in trades])

    # Consecutive wins/losses
    max_consec_wins, max_consec_losses = _calculate_consecutive(trades)

    # Long/Short breakdown
    long_trades = [t for t in trades if t.direction == "BUY"]
    short_trades = [t for t in trades if t.direction == "SELL"]

    long_wins = [t for t in long_trades if t.net_profit > 0]
    short_wins = [t for t in short_trades if t.net_profit > 0]

    return {
        "total_trades": total_trades,
        "winning_trades": winning_trades,
        "breakeven_trades": total_trades-winning_trades-losing_trades,
        "losing_trades": losing_trades,
        "win_rate": win_rate,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "net_profit": net_profit,
        "net_return_pct": net_return_pct,
        "profit_factor": profit_factor,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "expectancy": expectancy,
        "avg_realized_r": avg_realized_r,
        "median_realized_r": median_realized_r,
        "avg_risk_reward": avg_risk_reward,
        "max_drawdown": max_drawdown,
        "max_drawdown_pct": max_drawdown_pct,
        "sharpe_ratio": sharpe_ratio,
        "sortino_ratio": sortino_ratio,
        "recovery_factor": recovery_factor,
        "largest_win": largest_win,
        "largest_loss": largest_loss,
        "avg_holding_hours": avg_holding,
        "max_consecutive_wins": max_consec_wins,
        "max_consecutive_losses": max_consec_losses,
        "long_trades": len(long_trades),
        "long_win_rate": len(long_wins) / len(long_trades) * 100 if long_trades else 0,
        "long_profit": sum(t.net_profit for t in long_trades),
        "short_trades": len(short_trades),
        "short_win_rate": len(short_wins) / len(short_trades) * 100 if short_trades else 0,
        "short_profit": sum(t.net_profit for t in short_trades),
        "equity_curve": equity_curve,
        "yearly_returns": _period_returns(trades, initial_capital,"%Y",rollover),
        "monthly_returns": _calculate_monthly_returns(trades, initial_capital, rollover),
        "daily_returns": _calculate_daily_returns(trades, initial_capital, rollover),
    }


def _empty_metrics() -> Dict[str, Any]:
    return {
        "total_trades": 0, "breakeven_trades": 0, "yearly_returns": {}, "winning_trades": 0, "losing_trades": 0, "win_rate": 0,
        "gross_profit": 0, "gross_loss": 0, "net_profit": 0, "net_return_pct": 0,
        "profit_factor": 0, "avg_win": 0, "avg_loss": 0, "expectancy": 0,
        "avg_realized_r": 0, "median_realized_r": 0, "avg_risk_reward": 0,
        "max_drawdown": 0, "max_drawdown_pct": 0, "sharpe_ratio": 0, "sortino_ratio": 0,
        "recovery_factor": 0, "largest_win": 0, "largest_loss": 0, "avg_holding_hours": 0,
        "max_consecutive_wins": 0, "max_consecutive_losses": 0,
        "long_trades": 0, "long_win_rate": 0, "long_profit": 0,
        "short_trades": 0, "short_win_rate": 0, "short_profit": 0,
        "equity_curve": [], "monthly_returns": {}, "daily_returns": {}
    }


def _calculate_equity_curve(trades: List[TradeMetrics], initial_capital: float) -> List[Dict]:
    """Calculate equity curve points."""
    if not trades:
        return []
    curve = [{"date": min(t.entry_time for t in trades).isoformat(),
              "equity": initial_capital, "balance": initial_capital, "drawdown": 0, "drawdown_pct": 0}]

    equity = initial_capital
    peak = initial_capital

    for trade in sorted(trades, key=lambda x: x.exit_time):
        equity += trade.net_profit
        if equity > peak:
            peak = equity
        drawdown = peak - equity
        drawdown_pct = drawdown / peak * 100 if peak > 0 else 0

        curve.append({
            "date": trade.exit_time.isoformat(),
            "equity": equity,
            "balance": equity,
            "drawdown": drawdown,
            "drawdown_pct": drawdown_pct
        })

    return curve


def _calculate_max_drawdown(equity_curve: List[Dict], initial_capital: float) -> Tuple[float, float]:
    """Calculate maximum drawdown."""
    max_dd = 0
    max_dd_pct = 0
    peak = initial_capital

    for point in equity_curve:
        equity = point["equity"]
        if equity > peak:
            peak = equity
        dd = peak - equity
        dd_pct = dd / peak * 100 if peak > 0 else 0
        if dd > max_dd:
            max_dd = dd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct

    return max_dd, max_dd_pct


def _calculate_returns(trades: List[TradeMetrics], initial_capital: float, rollover: int = 0) -> List[float]:
    """Daily realized-equity returns, including flat weekdays within the trade history."""
    if not trades:
        return []
    pnl = {}
    for trade in trades:
        day = (trade.exit_time - timedelta(hours=rollover)).date()
        pnl[day] = pnl.get(day, 0.0) + trade.net_profit
    day = min((t.entry_time - timedelta(hours=rollover)).date() for t in trades)
    last = max(pnl)
    equity = initial_capital
    returns = []
    while day <= last and equity > 0:
        if day.weekday() < 5 or day in pnl:
            change = pnl.get(day, 0.0)
            returns.append(change / equity)
            equity += change
        day += timedelta(days=1)
    return returns


def _calculate_sharpe(returns: List[float], risk_free: float = 0.0) -> float:
    """Annualized from daily excess returns; zero for insufficient dispersion."""
    if len(returns) < 2:
        return 0.0
    excess = np.asarray(returns) - risk_free / 252
    std = float(np.std(excess, ddof=1))
    return float(np.mean(excess) * np.sqrt(252) / std) if std > 0 else 0.0


def _calculate_sortino(returns: List[float], risk_free: float = 0.0) -> float:
    if len(returns) < 2:
        return 0.0
    excess = np.asarray(returns) - risk_free / 252
    downside = float(np.sqrt(np.mean(np.minimum(excess, 0) ** 2)))
    return float(np.mean(excess) * np.sqrt(252) / downside) if downside > 0 else 0.0


def _calculate_consecutive(trades: List[TradeMetrics]) -> Tuple[int, int]:
    """Calculate max consecutive wins/losses."""
    max_wins = max_losses = 0
    current = 0

    for trade in sorted(trades, key=lambda x: x.exit_time):
        if trade.net_profit > 0:
            if current >= 0:
                current += 1
            else:
                current = 1
            max_wins = max(max_wins, current)
        elif trade.net_profit == 0:
            current = 0
        else:
            if current <= 0:
                current -= 1
            else:
                current = -1
            max_losses = max(max_losses, abs(current))

    return max_wins, max_losses


def _calculate_monthly_returns(trades: List[TradeMetrics], initial_capital: float, rollover: int = 0) -> Dict[str, float]:
    return _period_returns(trades, initial_capital, "%Y-%m", rollover)


def _calculate_daily_returns(trades: List[TradeMetrics], initial_capital: float, rollover: int = 0) -> Dict[str, float]:
    return _period_returns(trades, initial_capital, "%Y-%m-%d", rollover)


def _period_returns(trades, initial_capital, period, rollover):
    from collections import defaultdict
    pnl = defaultdict(float)
    for trade in trades:
        pnl[(trade.exit_time - timedelta(hours=rollover)).strftime(period)] += trade.net_profit
    equity = initial_capital
    result = {}
    for key, change in sorted(pnl.items()):
        if equity <= 0:
            break
        result[key] = 100 * change / equity
        equity += change
    return result


def calculate_strategy_metrics(trades: List[TradeMetrics], initial_capital: float) -> Dict[str, Dict]:
    """Calculate metrics per strategy."""
    from collections import defaultdict

    strategy_trades = defaultdict(list)
    for trade in trades:
        strategy_trades[trade.strategy].append(trade)

    results = {}
    for strategy, strat_trades in strategy_trades.items():
        results[strategy] = calculate_metrics(strat_trades, initial_capital)

    return results


def calculate_session_metrics(trades: List[TradeMetrics], initial_capital: float) -> Dict[str, Dict]:
    """Calculate metrics per trading session."""
    from collections import defaultdict

    session_trades = defaultdict(list)
    for trade in trades:
        hour = trade.entry_time.hour
        if 8 <= hour < 17:
            session = "london"
        elif 13 <= hour < 22:
            session = "new_york"
        elif 0 <= hour < 9:
            session = "asian"
        else:
            session = "other"
        session_trades[session].append(trade)

    results = {}
    for session, sess_trades in session_trades.items():
        results[session] = calculate_metrics(sess_trades, initial_capital)

    return results