"""Offline lifecycle, execution boundary, and persistent admission regressions."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import signal
import os
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from src.config_loader import config
from src.database_manager import DatabaseManager
from src.mt5_connector import MT5Connector, mt5
from src.risk_manager import RiskManager


@pytest.mark.parametrize("trigger", [signal.SIGINT, signal.SIGTERM, "dashboard", "agent"])
def test_combined_awaits_cleanup(trigger):
    from run_all import supervise
    async def run():
        stopping = asyncio.Event()
        events = []
        async def start():
            if trigger == "agent":
                stopping.set()
            await stopping.wait()
            await asyncio.sleep(0)
            events.append("cleaned")
            return True
        async def serve():
            if trigger == "dashboard":
                return
            if trigger != "agent":
                signal.raise_signal(trigger)
            while not server.should_exit:
                await asyncio.sleep(0)
        server = NS(should_exit=False, serve=serve)
        await supervise(NS(start=start, _request_shutdown=stopping.set), server)
        assert events == ["cleaned"] and server.should_exit
    asyncio.run(run())


@pytest.mark.parametrize("remaining,broken", [([], False), (None, False), ([{"ticket": 9}], False), ([], True)])
def test_shutdown_finalizes_in_order(monkeypatch, tmp_path, remaining, broken):
    from src import main
    agent = main.TradingAgent()
    agent._lock_file = tmp_path / "bot.lock"
    assert agent._acquire_instance_lock()
    agent._mt5_started = True
    events = []
    def disconnect():
        assert agent._lock_file.exists()
        events.append("disconnect")
        if broken:
            raise RuntimeError("terminal failed")
    monkeypatch.setattr(main.mt5_connector, "is_connected", lambda: True)
    monkeypatch.setattr(main.mt5_connector, "update_account_info", lambda: True)
    monkeypatch.setattr(main.mt5_connector, "shutdown", disconnect)
    monkeypatch.setattr(main.mt5_connector, "get_orders", lambda: events.append("verify") or remaining)
    monkeypatch.setattr(main.order_executor, "has_unresolved_reconciliation", lambda **kw: False)
    monkeypatch.setattr(main.order_executor, "cancel_all_pending", lambda reason: events.append("cancel") or [])
    monkeypatch.setattr(agent, "_save_account_snapshot", lambda: events.append("snapshot"))
    monkeypatch.setattr(main.telegram_bot, "shutdown", AsyncMock())
    if broken or remaining != []:
        with pytest.raises(RuntimeError, match="Incomplete shutdown"):
            asyncio.run(agent.shutdown())
    else:
        asyncio.run(agent.shutdown())
    assert events == ["cancel", "verify", "snapshot", "disconnect"]
    assert not agent._lock_file.exists()


@pytest.mark.parametrize("buy,sl,magic,ok", [
    (True, 0, 19, False), (False, 0, 19, False),
    (True, 88, 19, False), (False, 112, 19, False),
    (True, 91, 19, True), (False, 109, 19, True),
    (False, None, 19, True), (True, 91, 0, False), (True, 91, 20, False),
])
def test_raw_protection(monkeypatch, buy, sl, magic, ok):
    c = MT5Connector()
    c.trading_config.magic_number = 19
    c._symbol_name = "GOLD"
    pos = NS(ticket=12, symbol="GOLD", magic=magic, sl=90 if buy else 110,
             type=mt5.POSITION_TYPE_BUY if buy else mt5.POSITION_TYPE_SELL, tp=0)
    monkeypatch.setattr(mt5, "positions_get", lambda **kw: [pos])
    monkeypatch.setattr(c, "_safety_precheck", lambda **kw: None)
    monkeypatch.setattr(c, "_warn_on_mode_mismatch_for_safety_op", lambda: None)
    monkeypatch.setattr(c, "_get_raw_symbol_info", lambda symbol: NS(
        point=.01, trade_tick_size=.01, digits=2, trade_stops_level=1, trade_freeze_level=1))
    monkeypatch.setattr(mt5, "symbol_info_tick", lambda symbol: NS(bid=100, ask=101))
    send = Mock(return_value=NS(retcode=mt5.TRADE_RETCODE_DONE, comment=""))
    monkeypatch.setattr(mt5, "order_send", send)
    req = dict(action=mt5.TRADE_ACTION_SLTP, position=12, tp=120 if buy else 80)
    if sl is not None:
        req["sl"] = sl
    result = c.send_order(req)
    assert result.success is ok
    assert send.called is ok
    if ok:
        assert send.call_args.args[0]["sl"] == (pos.sl if sl is None else sl)


def test_concurrent_reservations_survive_restart(tmp_path):
    url = f"sqlite:///{tmp_path}/slots.db"
    db = DatabaseManager(url)
    db.create_tables()
    def reserve(db, i):
        return db.reserve_risk_atomic(str(i), "demo", 1, 1000, 100,
                                      lambda: ({900}, 0, 0), 2)[0]
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda i: reserve(db, i), range(8))) == 1
    db.close()
    assert not reserve(DatabaseManager(url), 99)


def test_two_fills_during_snapshot(monkeypatch):
    from src.risk_manager import mt5_connector
    calls = []
    def orders():
        calls.append("orders")
        return [{"ticket": 1}, {"ticket": 2}]
    def positions():
        assert calls == ["orders"]
        return [{"ticket": 10, "identifier": 1}, {"ticket": 2, "identifier": 2}]
    monkeypatch.setattr(mt5_connector, "get_all_orders", orders)
    monkeypatch.setattr(mt5_connector, "get_all_positions", positions)
    risk = RiskManager()
    monkeypatch.setattr(risk, "_calculate_account_open_positions_risk", lambda positions: 10)
    monkeypatch.setattr(risk, "_calculate_account_pending_orders_risk", lambda orders: 20)
    assert risk._broker_exposure() == ({1, 2}, 10, 20, {1, 2})


@pytest.mark.parametrize("hour", [-1, 24, 2.5, True, "22", None])
def test_invalid_rollover(monkeypatch, hour):
    monkeypatch.setitem(config._raw_config["risk"], "broker_day_rollover_hour_utc", hour)
    with pytest.raises(ValueError, match="rollover"):
        _ = config.risk


@pytest.mark.parametrize("hour,day", [(21, 5), (22, 6)])
def test_broker_day_across_restart(monkeypatch, hour, day):
    from src import risk_manager as module
    monkeypatch.setitem(config._raw_config["risk"], "broker_day_rollover_hour_utc", 22)
    clock = Mock()
    clock.now.return_value = datetime(2025, 5, 6, hour, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "datetime", clock)
    for _ in range(2):
        assert RiskManager()._get_broker_day_start_utc() == datetime(2025, 5, day, 22, tzinfo=timezone.utc)


@pytest.mark.parametrize("market", [True, False])
def test_api_manual_mode_reaches_executor(monkeypatch, market):
    from dashboard.backend import main as api
    from src import trading_controller as ctrl
    gate = object()
    monkeypatch.setattr(ctrl.trading_controller, "_gate", gate)
    execute = Mock(return_value=NS(success=False, error="mocked"))
    monkeypatch.setattr(ctrl.order_executor, "execute_signal", execute)
    asyncio.run(api.execute_trade(api.TradeRequest(
        direction="buy", entry_price=100, sl_price=95, tp_price=110, market_entry=market)))
    assert execute.call_args.kwargs == {"gate": gate, "market_entry": market}


def test_backtest_partial_then_gap_through_tightened_stop():
    from src.backtesting.engine import BacktestEngine, BacktestPosition
    e = BacktestEngine()
    e._broker_spec = dict(pip_size=.1, tick_value=1, tick_size=1,
                          volume_min=.1, volume_step=.1)
    e._cost_config = dict(spread_pips=2, slippage_pips=1, commission_per_lot=1,
                          commission_per_side=True, swap_enabled=False)
    t = datetime.now(timezone.utc)
    pos = BacktestPosition(1, "BUY", 100, 90, 140, 1, t, 0, "test", 1)
    e.current_state = NS(open_positions=[pos], closed_trades=[], balance=1000., daily_pl=0.)
    e._check_exits(dict(open=110, low=105, high=119, close=117), t, None)
    assert pos.volume == .7 and pos.sl == pytest.approx(115.9)
    assert e.current_state.balance == pytest.approx(1000 + .3 * (16.8 - 2))
    e._check_exits(dict(open=105, low=101, high=150, close=130), t, None)
    trade, = e.trades
    assert trade.volume == 1 and trade.exit_price == pytest.approx(104.8)
    assert trade.net_profit == pytest.approx(.3 * 14.8 + .7 * 2.8)
    assert e.current_state.balance == pytest.approx(1000 + trade.net_profit)


@pytest.mark.parametrize("ticket,magic", [(0, 19), (8, 0), (8, 20)])
def test_close_cannot_disguise_entry_or_target_foreign_position(monkeypatch, ticket, magic):
    c = MT5Connector()
    c.trading_config.magic_number = 19
    c._symbol_name = "GOLD"
    monkeypatch.setattr(c, "_get_live_position_info", lambda t: dict(
        ticket=t, magic=magic, symbol="GOLD", type="SELL", volume=.1))
    send = Mock()
    monkeypatch.setattr(mt5, "order_send", send)
    assert not c.send_order(dict(action=mt5.TRADE_ACTION_DEAL, type=mt5.ORDER_TYPE_BUY,
                                 volume=.1, position=ticket)).success
    send.assert_not_called()


def test_shutdown_policy_missing_or_invalid(monkeypatch):
    settings = config._raw_config["trading"]
    monkeypatch.delitem(settings, "pending_orders_on_shutdown")
    assert config.trading.pending_orders_on_shutdown == "cancel"
    monkeypatch.setitem(settings, "pending_orders_on_shutdown", "canel")
    with pytest.raises(ValueError, match="pending_orders_on_shutdown"):
        _ = config.trading


@pytest.mark.parametrize("sig", [signal.CTRL_BREAK_EVENT] if os.name == "nt" else [signal.SIGINT, signal.SIGTERM])
def test_uvicorn_process_signal_waits_for_agent(tmp_path, sig):
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path
    ready = tmp_path / "ready"
    cleaned = tmp_path / "cleaned"
    script = """
import asyncio, sys
from pathlib import Path
import uvicorn
from run_all import supervise, DashboardServer
from fastapi import FastAPI
class Agent:
    def _request_shutdown(self):
        self.stop.set()
    async def start(self):
        self.stop = asyncio.Event()
        while not server.started:
            await asyncio.sleep(.01)
        Path(sys.argv[1]).touch()
        await self.stop.wait()
        await asyncio.sleep(.05)
        Path(sys.argv[2]).touch()
        return True
server = DashboardServer(uvicorn.Config(FastAPI(), host="127.0.0.1", port=0))
asyncio.run(supervise(Agent(), server))
"""
    proc = subprocess.Popen([sys.executable, "-c", script, str(ready), str(cleaned)],
                            cwd=Path(__file__).resolve().parents[1],
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
    try:
        deadline = time.monotonic() + 15
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert ready.exists()
        proc.send_signal(sig)
        assert proc.wait(timeout=10) == 0
        assert cleaned.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_placed_reservation_and_partial_fill_share_one_slot(tmp_path):
    from src.database_manager import OrderRequest
    db = DatabaseManager(f"sqlite:///{tmp_path}/partial.db")
    db.create_tables()
    visible = set()
    def reserve(fp):
        return db.reserve_risk_atomic(fp, "demo", 5, 1000, 100,
                                      lambda: (visible, 5, 5), 2)[0]
    assert reserve("first")
    with db.get_session() as session:
        session.add(OrderRequest(environment="demo", fingerprint="first", status="placed",
                                 mt5_ticket=8, magic_number=19, symbol="GOLD",
                                 order_type="BUY_LIMIT", volume=.1))
    visible.update(RiskManager._slot_ids([{"ticket": 8}], [{"ticket": 88, "identifier": 8}]))
    assert reserve("second")
    assert not reserve("third")


def test_backtest_open_gap_uses_executable_price_not_planned_entry():
    from src.backtesting.engine import BacktestEngine, BacktestDataProvider
    from src.smc_strategy import SignalDirection
    import pandas as pd
    e = BacktestEngine()
    e._broker_spec = dict(pip_size=.1, tick_value=1, tick_size=1,
                          volume_min=.1, volume_step=.1, volume_max=10.)
    e._cost_config = dict(spread_pips=2, slippage_pips=1)
    t = datetime.now(timezone.utc)
    candle = pd.DataFrame([dict(open=97., high=99., low=89., close=90.)], index=[t])
    e._backtest_provider = BacktestDataProvider({"m5": candle})
    e.current_state = NS(open_positions=[], equity=1000, current_index=0)
    setup = NS(entry_price=100, sl_price=92, tp_price=120, direction=SignalDirection.BUY,
               strategy=NS(value="test"))
    e._check_signals(candle, 0, NS(analyze_all_strategies=lambda: [setup]), NS(risk_percent=1, min_risk_reward=2))
    pos, = e.current_state.open_positions
    assert pos.entry_price == pytest.approx(97.2)
    observed, = e._backtest_provider.get_candles("m5")
    assert observed.high == observed.low == observed.close == 97
