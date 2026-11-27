"""Designed multi-timeframe scenarios; each timeframe is a synthetic input stream.
These exercise strategy decisions, NOT historical performance or XM fill quality.
"""

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import math
import time
from types import SimpleNamespace as NS
import pytest
from test_execution_lifecycle import rig
from src import database_manager as dm, entry_gate as eg, main, market_data as md
from src import (
    smc_strategy as smc,
    risk_manager as rm,
    order_executor as oe,
    trade_manager as tm,
)
from src import liquidity, order_blocks, fair_value_gaps, signal_validator as sv


def scenario(frame, minutes, side):
    now = datetime(2024, 1, 16, 12, tzinfo=timezone.utc)
    out = deque()
    for i in range(150):
        p = 2120 + i * 0.15 + 3 * math.sin(i * math.pi / 8)
        if frame == "m15":
            p = 2025 - i * 0.15 + 3 * math.sin(i * math.pi / 8)
        if frame == "m5":
            p = 1990
        o, c = p - 0.15, p
        lo, hi = min(o, c) - 0.5, max(o, c) + 0.5
        if frame == "h1" and i in (80, 87):
            hi = 2180.0
        if frame == "h1" and i == 148:
            o, c, lo, hi = 2140, 2150, 2139, 2151
        if frame == "m15":
            if i in (80, 87):
                lo = 1997.0
            if i == 145:
                o, c, lo, hi = 1992, 1991, 1990, 1993
            if i in (146, 147):
                o, c, lo, hi = 2001, 2005, 2000, 2006
            if i == 148:
                o, c, lo, hi = 2004, 2016, 1995, 2017
        if frame == "m5":
            if i == 146:
                o, c, lo, hi = 1989.8, 1989.2, 1988.9, 1990.0
            if i == 147:
                o, c, lo, hi = 1990, 2014, 1989.9, 2014.5
            if i >= 148:
                o, c, lo, hi = 2014, 2014, 2013.5, 2014.5
        if side == "SELL":
            o, c, lo, hi = 4000 - o, 4000 - c, 4000 - hi, 4000 - lo
        out.append(
            md.Candle(
                now - timedelta(minutes=minutes * (149 - i)), o, hi, lo, c, volume=20
            )
        )
    return out


@pytest.mark.parametrize("strategy", [s.value for s in smc.StrategyType])
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_candles_to_reconciled_trade(rig, monkeypatch, strategy, side):
    monkeypatch.setattr(
        md.market_data,
        "_candle_cache",
        {k: scenario(k, v, side) for k, v in md.market_data._TF_MINUTES.items()},
    )
    for module in [md, smc, liquidity, order_blocks, fair_value_gaps, sv]:
        monkeypatch.setattr(module, "mt5_connector", rig.connector)
    monkeypatch.setattr(smc.smc_engine, "strategies", [strategy])
    for mod in [main, sv]:
        monkeypatch.setattr(mod, "db_manager", rig.db)
    monkeypatch.setattr(main, "order_executor", rig.executor)
    manager = tm.TradeManager()
    monkeypatch.setattr(oe, "trade_manager", manager)
    monkeypatch.setattr(sv.market_data, "is_trading_session", lambda: True)
    validator, risk = sv.SignalValidator(), rm.RiskManager()
    for module in (oe, main):
        monkeypatch.setattr(module, "signal_validator", validator)
    for module in (oe, eg, sv):
        monkeypatch.setattr(module, "risk_manager", risk)
    rig.db.add(dm.AccountSnapshot(balance=10000.0, equity=10000.0, environment="demo"))
    for k, v in dict(
        contract_size=100.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        margin_initial=1000.0,
    ).items():
        setattr(rig.connector._symbol_info, k, v)
    agent = main.TradingAgent()
    agent._entry_gate = rig.gate
    asyncio.run(agent._trading_cycle())
    plans = rig.db.query(dm.TradePlan)
    assert [(p.strategy, p.direction, p.status) for p in plans] == [
        (strategy, side, "WAITING")
    ]
    plan = plans[0]
    quote = rig.sdk.symbol_info_tick("GOLD")
    if side == "BUY":
        quote.ask, quote.bid = plan.entry_price, plan.entry_price - 0.05
    else:
        quote.bid, quote.ask = plan.entry_price, plan.entry_price + 0.05
    monkeypatch.setattr(rig.sdk, "symbol_info_tick", lambda _: quote)

    def fill(payload):
        result = rig.send(payload)
        result.price, result.volume = payload["price"], payload["volume"]
        rig.positions.append(
            NS(
                ticket=91,
                identifier=555,
                time=time.time(),
                type=payload["type"],
                price_open=result.price,
                price_current=result.price,
                volume=result.volume,
                sl=payload["sl"],
                tp=payload["tp"],
                magic=payload["magic"],
                comment=payload["comment"],
                symbol="GOLD",
                profit=0.0,
                swap=0.0,
            )
        )
        return result

    monkeypatch.setattr(rig.sdk, "order_send", fill)
    asyncio.run(agent._process_trade_plans())
    stored = rig.db.query_one(dm.TradePlan, id=plan.id)
    assert stored.status == "EXECUTED", stored.invalidated_reason
    assert len(rig.sent) == 1 and rig.sent[0]["type"] == (0 if side == "BUY" else 1)
    (p,) = rig.positions
    original = p.volume
    assert manager.get_position_state(p.ticket)["current_sl"] == p.sl
    assert rig.db.query(dm.TradingSignal)[0].plan_id == plan.id
    direction = 1 if side == "BUY" else -1

    def deal(i, price, volume, profit):
        rig.deals.append(
            NS(
                ticket=100 + i,
                order=91 + i,
                position_id=555,
                magic=p.magic,
                symbol=p.symbol,
                type=p.type if not i else 1 - p.type,
                entry=int(i > 0),
                volume=volume,
                price=price,
                commission=-0.5,
                swap=0.0,
                profit=profit,
                comment=p.comment,
                time=time.time() + i,
            )
        )

    deal(0, p.price_open, original, 0.0)

    def partial(payload):
        result = rig.send(payload)
        assert payload["position"] == 91
        result.price, result.volume = payload["price"], payload["volume"]
        p.volume = round(p.volume - result.volume, 8)
        deal(
            1,
            result.price,
            result.volume,
            direction * (result.price - p.price_open) * 100 * result.volume,
        )
        return result

    monkeypatch.setattr(rig.sdk, "order_send", partial)
    p.price_current = p.price_open + direction * 1.1 * abs(p.price_open - p.sl)
    quote.bid = p.price_current if side == "BUY" else p.price_current - 0.05
    quote.ask = quote.bid + 0.05
    actions = manager.check_partial_tp(91, p.price_current)
    assert len(actions) == 1 and actions[0].success
    assert 0 < p.volume < original
    assert rig.db.query(dm.PartialExitIntent)[0].status == "done"
    rig.db.close()
    fresh = rig.reopen()
    monkeypatch.setattr(main, "db_manager", fresh)
    manager = tm.TradeManager()
    assert manager.sync_with_mt5()
    assert manager.get_position_state(91)["remaining_volume"] == p.volume
    assert not manager.check_partial_tp(91, p.price_current)
    rig.positions.clear()
    end_price = p.tp if direction == 1 else p.sl
    deal(
        2, end_price, p.volume, direction * (end_price - p.price_open) * 100 * p.volume
    )
    assert manager.reconcile_with_broker()
    (trade,) = fresh.query(dm.ClosedTrade)
    expected = sum(d.profit + d.commission for d in rig.deals)
    assert (trade.ticket, trade.strategy) == (
        91,
        strategy,
    ) and trade.net_profit == pytest.approx(expected)
    from dashboard.backend import main as api

    monkeypatch.setattr(api, "db_manager", fresh)
    performance = asyncio.run(api.get_performance())
    assert (
        performance["net_profit"] == round(expected, 2)
        and performance["total_trades"] == 1
    )
    asyncio.run(agent._trading_cycle())
    assert len(rig.sent) == 2 and len(fresh.query(dm.TradePlan)) == 1
