"""Validate an MT5 bar export and run fixed-parameter chronological evaluations."""

from dataclasses import asdict, replace
import argparse
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
from src.backtesting.history import read_bars, aggregate, MINUTES


def evaluate(data, settings, output, progress=None):
    from tempfile import TemporaryDirectory

    if output.exists():
        raise FileExistsError("Choose a new output directory")
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        working = Path(scratch) / "complete"
        _evaluate(data, settings, working, progress)
        working.rename(output)


def _evaluate(data, settings, output, progress=None):
    from src.config_loader import config
    from src.database_manager import BacktestConfig
    from src.backtesting.engine import BacktestEngine, BacktestStatus
    from src.smc_context import historical_symbol
    from src.smc_strategy import StrategyType
    from src.backtesting.metrics import TradeMetrics, calculate_metrics

    from src.backtesting.validation import windows, sequence_risk

    spec = settings["symbol_spec"]
    if spec["name"] != data.metadata["symbol"] or spec["name"] != config.trading.symbol:
        raise ValueError("Dataset, contract and configured symbol must match exactly")
    if data.metadata["timeframe"] not in ("m1", "m5"):
        raise ValueError("Strategy replay requires M1 or M5 base history")
    if type(settings["swap_enabled"]) is not bool:
        raise ValueError("swap_enabled must be boolean")
    if settings["swap_enabled"] and (
        not isinstance(settings.get("swap_weekday_weights"), list)
        or len(settings["swap_weekday_weights"]) != 7
        or not all(
            type(v) in (int, float) and math.isfinite(v) and v >= 0
            for v in settings["swap_weekday_weights"]
        )
    ):
        raise ValueError(
            "Explicit broker rollover weights Monday through Sunday required for financing"
        )
    if settings["price_basis"] not in ("bid", "mid"):
        raise ValueError("Declare bid or mid price basis")
    if any(
        not math.isfinite(settings[k]) or settings[k] < 0
        for k in ("spread_pips", "slippage_pips", "commission_per_lot")
    ):
        raise ValueError("Invalid execution costs")
    if not (
        0 < settings["risk_percent"] <= config.risk.max_risk_percent
        and 0 < settings["initial_balance"] < math.inf
        and math.inf > settings["min_risk_reward"] >= config.trading.min_risk_reward
    ):
        raise ValueError("Invalid capital or risk limits")
    from src.mt5_connector import MT5Connector

    if (
        any(
            not math.isfinite(spec[k]) or spec[k] < 0
            for k in ("stops_level", "freeze_level", "margin_per_lot")
        )
        or not spec["margin_per_lot"]
    ):
        raise ValueError("Specify reviewed margin per lot and stop/freeze levels")
    if data.ticks is not None and settings["price_basis"] != "mid":
        raise ValueError("Tick-derived bars are mid prices")
    import re
    currency = settings.get("account_currency")
    if currency is not None and (not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency)):
        raise ValueError("Supply a three-letter account currency")
    linear = settings.get("linear_margin")
    if linear is not None:
        if (not currency or not isinstance(linear, dict)
                or set(linear) != {"leverage", "quote_to_account"}
                or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in linear.values())):
            raise ValueError("Linear margin needs account currency, leverage and quote-to-account FX rate")
    info = SimpleNamespace(**spec)
    info.linear_margin = linear
    bars = data.bars.copy()
    if settings["price_basis"] == "bid":
        bars[["open", "high", "low", "close"]] += (
            MT5Connector.pip_size_for(info) * settings["spread_pips"] / 2
        )
    frames = {
        tf: aggregate(bars, data.metadata["timeframe"], tf, data.metadata["timezone"])
        for tf in ("m5", "m15", "h1", "h4")
    }
    strategies = [s.value for s in StrategyType if s.value in config.smc.strategies]
    selected = settings.get("strategies", strategies)
    if not selected or len(set(selected)) != len(selected) or set(selected) - set(strategies):
        raise ValueError("Select distinct configured SMC strategies")
    groups = [[s] for s in selected] + ([selected] if len(selected)>1 else [])
    periods = list(
        windows(
            settings["start"],
            settings["validation_start"],
            settings["split"],
            settings["end"],
            settings["train_days"],
            settings["fold_days"],
        )
    )
    if periods[0][1] < bars.index[0] or periods[-1][2] > bars.index[-1] + pd.Timedelta(
        minutes=MINUTES[data.metadata["timeframe"]]
    ):
        raise ValueError("Evaluation window outside available data")
    stress = settings["cost_stress_multiplier"]
    delay = settings["execution_delay_seconds"]
    if (
        not math.isfinite(stress)
        or stress <= 1
        or not math.isfinite(delay)
        or delay < 0
    ):
        raise ValueError(
            "Require adverse cost multiplier >1 and nonnegative minimum delay"
        )
    periods += [("stress-development", *periods[0][1:])]
    if settings.get("risk_sensitivity",False):
        periods += [("half-risk-development", *periods[0][1:])]
    max_pos = settings.get("max_positions", config.trading.max_positions)
    if type(max_pos) is not int or not 1 <= max_pos <= config.trading.max_positions:
        raise ValueError("Position cap must be positive and within the configured ceiling")
    if not settings["sessions"] or set(settings["sessions"]) - {
        "london",
        "asian",
        "new_york",
    }:
        raise ValueError("Select configured trading sessions")
    output.mkdir(exist_ok=False, parents=True)
    runs = []
    token = historical_symbol.set(info)
    try:
        for label, left, right in periods:
            for group in groups:
                if progress:
                    progress(completed=len(runs), total=len(periods)*len(groups), window=label)
                e = BacktestEngine()
                e.trading_config = replace(e.trading_config, max_positions=max_pos)
                e.persist_report = False
                e.ticks = data.ticks
                e.delay_seconds = delay
                e.swap_weights = settings.get("swap_weekday_weights")
                # Only fully observed bars can contribute exits at the end boundary.
                e.candles = {
                    k: v[v.index + pd.Timedelta(minutes=MINUTES[k]) <= right]
                    for k, v in frames.items()
                }
                sample = e.candles["m5"]
                if (
                    sample.index.searchsorted(left) < 100
                    or not (sample.index >= left).any()
                ):
                    raise ValueError(
                        "Insufficient warmup or no executable bars in window"
                    )
                for role in (config.timeframes.bias_tf, config.timeframes.structure_tf):
                    if (
                        frames[role].index + pd.Timedelta(minutes=MINUTES[role]) <= left
                    ).sum() < config.smc.swing_lookback + 10:
                        raise ValueError(
                            "Insufficient completed higher-timeframe structure warmup"
                        )
                cfg = BacktestConfig(
                    name=label,
                    start_date=left,
                    end_date=right,
                    strategies=group,
                    sessions=settings["sessions"],
                    **{
                        k: settings[k]
                        for k in (
                            "spread_pips",
                            "slippage_pips",
                            "commission_per_lot",
                            "swap_enabled",
                            "risk_percent",
                            "min_risk_reward",
                            "initial_balance",
                        )
                    },
                )
                if label == "half-risk-development":
                    cfg.risk_percent /= 2
                if label == "stress-development":
                    # Observed bid/ask data are immutable. Stress unobserved execution costs.
                    cfg.slippage_pips *= stress
                    cfg.commission_per_lot *= stress
                report = e.run_backtest(cfg)
                if e.status != BacktestStatus.COMPLETED:
                    raise ValueError("Engine refused run")
                ledger = [
                    {
                        k: getattr(t, k)
                        for k in (
                            "ticket",
                            "strategy",
                            "direction",
                            "entry_time",
                            "exit_time",
                            "entry_price",
                            "exit_price",
                            "volume",
                            "gross_profit",
                            "net_profit",
                            "realized_r",
                            "exit_reason",
                        )
                    }
                    for t in e.trades
                ]
                metrics = calculate_metrics(
                    [
                        TradeMetrics(
                            **{
                                k: v
                                for k, v in row.items()
                                if k not in ("ticket", "exit_reason")
                            },
                            holding_hours=(
                                row["exit_time"] - row["entry_time"]
                            ).total_seconds()
                            / 3600,
                        )
                        for row in ledger
                    ],
                    cfg.initial_balance,
                    0,  # UTC performance attribution; financing uses the broker boundary.
                )
                wins = sum(max(t.net_profit, 0) for t in e.trades)
                losses = -sum(min(t.net_profit, 0) for t in e.trades)
                metrics["profit_factor_after_costs"] = wins / losses if losses else None
                metrics["sequence_risk"] = sequence_risk(
                    [t.net_profit for t in e.trades], cfg.initial_balance, 0
                )
                for row, t in zip(ledger, e.trades):
                    risk_distance = abs(t.entry_price - t.sl)
                    row.update(
                        costs=t.costs,
                        legs=t.legs,
                        sl=t.sl,
                        tp=t.tp,
                        planned_rr=abs(t.tp - t.entry_price) / risk_distance,
                        net_r=t.net_profit
                        / (
                            risk_distance
                            * spec["tick_value"]
                            / spec["tick_size"]
                            * t.volume
                        ),
                    )
                metrics["average_planned_reward_to_risk"] = (
                    sum(row["planned_rr"] for row in ledger) / len(ledger)
                    if ledger
                    else None
                )
                from src.session_filter import SessionFilter

                session_filter = SessionFilter()
                session_net = {}
                regime_net = {}
                for row in ledger:
                    # Classify using the previous twelve completed M5 bars only.
                    prior = frames["m5"].loc[:row["entry_time"]-pd.Timedelta(minutes=5)].tail(12)
                    regime = "insufficient history"
                    if len(prior)==12 and prior.index[-1]-prior.index[0]==pd.Timedelta(minutes=55):
                        move = prior.iloc[-1].close-prior.iloc[0].open
                        width = prior.high.max()-prior.low.min()
                        regime = "range" if abs(move)<=width/2 else "rising" if move>0 else "falling"
                    row["entry_regime"] = regime
                    regime_net[regime] = regime_net.get(regime,0)+row["net_profit"]
                    active = (
                        "+".join(
                            k
                            for k in settings["sessions"]
                            if session_filter.is_active_at(k, row["entry_time"])
                        )
                        or "outside"
                    )
                    session_net[active] = session_net.get(active, 0) + row["net_profit"]
                metrics["net_by_entry_session"] = session_net
                metrics["net_by_entry_regime"] = regime_net
                metrics["loss_rate"] = len([t for t in ledger if t["net_profit"]<0])*100/len(ledger) if ledger else None
                # The legacy database reports used zero for undefined ratios.
                # New immutable studies distinguish unavailable estimates from zero.
                daily = tuple(metrics.get("daily_returns", {}).values())
                if len(daily) < 2 or max(daily) == min(daily):
                    metrics["sharpe_ratio"] = None
                if len(daily) < 2 or not any(x < 0 for x in daily):
                    metrics["sortino_ratio"] = None
                if not metrics["max_drawdown"]:
                    metrics["recovery_factor"] = None
                if not ledger:
                    for key in ("win_rate","expectancy","avg_holding_hours","avg_risk_reward","avg_realized_r"):
                        metrics[key] = None
                if not any(t["net_profit"] > 0 for t in ledger):
                    metrics["avg_win"] = None
                if not any(t["net_profit"] < 0 for t in ledger):
                    metrics["avg_loss"] = None
                metrics["risk_adjusted_note"] = "Annualized from observed daily realized returns. Small samples and sparse trading can make ratios unreliable."
                intervals=sorted((row["entry_time"],row["exit_time"]) for row in ledger)
                active_seconds=0
                previous_end=left
                for opening,closing in intervals:
                    active_seconds += max(0,(min(right,closing)-max(previous_end,opening,left)).total_seconds())
                    previous_end = max(previous_end,closing)
                metrics["time_in_market_percent"] = 100*active_seconds/(right-left).total_seconds()

                metrics["costs"] = {
                    k: sum(row["costs"][k] for row in ledger)
                    for k in ("spread", "commission", "swap", "slippage")
                }
                runs.append(
                    dict(
                        label=label,
                        start=left,
                        end=right,
                        strategies=group,
                        ledger=ledger,
                        final_balance=report.final_capital,
                        marked_drawdown=report.max_drawdown,
                        decisions=e.plans.events,
                        assumptions={**e.assumptions_applied,"account_currency":currency,"linear_margin":linear,"simulation_risk_percent":cfg.risk_percent,"simulation_max_positions":max_pos},
                        metrics=metrics,
                    )
                )
    finally:
        historical_symbol.reset(token)

    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        if isinstance(x, list):
            return [clean(v) for v in x]
        if isinstance(x, float) and not math.isfinite(x):
            return None
        return x

    project = Path(__file__).resolve().parents[1]
    versions = {
        str(p.relative_to(project)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in [*sorted((project / "src").rglob("*.py")), Path(__file__).resolve()]
        if ".before_" not in p.name
    }
    from importlib.metadata import version
    from platform import python_version

    from src.live_session import release_digest
    result = dict(
        summary_pdf=True,
        release_sha256=release_digest(),
        runtime={
            "python": python_version(),
            "pandas": version("pandas"),
            "numpy": version("numpy"),
        },
        resolved_config={
            k: asdict(getattr(config, k))
            for k in (
                "smc",
                "timeframes",
                "risk",
                "trade_management",
                "trading",
                "sessions",
            )
        },
        data=data.metadata,
        parameters=settings,
        source_hashes=versions,
        settings_hash=hashlib.sha256(
            (project / "config/settings.yaml").read_bytes()
        ).hexdigest(),
        runs=runs,
    )
    payload = json.dumps(clean(result), sort_keys=True, default=str, allow_nan=False)
    result["run_id"] = hashlib.sha256(payload.encode()).hexdigest()
    payload = json.dumps(clean(result), sort_keys=True, default=str, allow_nan=False)
    (output / "report.json").write_text(payload, encoding="utf8")
    rows = [
        dict(
            label=r["label"],
            start=r["start"],
            end=r["end"],
            strategy=",".join(r["strategies"]),
            trades=len(r["ledger"]),
            final_balance=r["final_balance"],
            drawdown=r["marked_drawdown"],
        )
        for r in runs
    ]
    all_trades = [
        {**row, "label":r["label"], "group":",".join(r["strategies"]), "start":r["start"],
         **{k:row["costs"][k] for k in ("commission","swap","spread","slippage")},
         "holding_hours":(row["exit_time"]-row["entry_time"]).total_seconds()/3600,
         "costs":json.dumps(row["costs"],sort_keys=True,default=str),
         "legs":json.dumps(row["legs"],sort_keys=True,default=str)}
        for r in runs
        for row in r["ledger"]
    ]
    pd.DataFrame(
        all_trades,
        columns=[
            "label",
            "group",
            "start",
            "ticket",
            "strategy",
            "direction",
            "entry_time",
            "exit_time",
            "entry_price",
            "exit_price",
            "volume",
            "gross_profit",
            "net_profit",
            "realized_r",
            "exit_reason",
            "sl","tp","planned_rr","net_r","entry_regime","holding_hours",
            "commission","swap","spread","slippage",
            "costs",
            "legs",
        ],
    ).to_csv(output / "ledger.csv", index=False)
    table = pd.DataFrame(rows)
    table.to_csv(output / "summary.csv", index=False)
    from src.backtesting.pdf import text_pdf
    summary_text = ["XAU/USD historical replay | " + ("Synthetic input" if data.metadata["synthetic"] else "Imported history"),
                    "Simulation is not proof of future performance.", "Dataset SHA-256: " + data.metadata["sha256"],
                    "Release SHA-256: " + result["release_sha256"], ""]
    for row in rows:
        summary_text.extend([row["label"] + " | " + row["strategy"], str(row["start"]) + " to " + str(row["end"]),
                             f"Trades: {row['trades']}   Final balance: {row['final_balance']:.2f}   Marked drawdown: {row['drawdown']:.2f}", ""])
    (output/"summary.pdf").write_bytes(text_pdf("\n".join(summary_text)))
    from html import escape

    heading = (
        "Synthetic fixture"
        if data.metadata["synthetic"]
        else "Operator-supplied historical export"
    )
    html = (
        f"<!doctype html><meta charset=utf-8><title>Historical replay</title><h1>{heading}</h1>"
        f"<p>{escape(data.metadata['broker'])} · {escape(data.metadata['symbol'])} · {data.metadata['sha256']}</p>"
        "<p>Forward folds use fixed parameters. Cash resets for every comparison. "
        "Drawdown below is marked to sampled quotes; the JSON ledger also reports realized drawdown.</p>"
        + table.to_html(index=False)
        + "<h2>Baseline assumptions</h2><pre>"
        + escape(json.dumps(runs[0]["assumptions"], indent=2))
        + "</pre>"
    )
    (output / "summary.html").write_text(html, encoding="utf8")


if __name__ == "__main__":
    import os

    os.environ["TRADING_MODE"] = "BACKTEST"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("settings", type=Path)
    parser.add_argument(
        "--output", type=Path, help="New directory. Omit for quality report only."
    )
    args = parser.parse_args()
    settings = json.loads(args.settings.read_text())
    data = read_bars(args.csv, **settings["dataset"])
    print(json.dumps(data.metadata, indent=2))
    if args.output:
        from src.config_loader import config

        if config.trading.mode != "BACKTEST":
            parser.error(
                "Historical worker requires BACKTEST mode; check literal settings.yaml override"
            )
        evaluate(data, settings, args.output)
