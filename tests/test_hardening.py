from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from src.config_loader import config
from src.mt5_connector import MT5Connector


def test_single_snapshot_quote(monkeypatch):
    conn = MT5Connector()
    now = datetime.now(timezone.utc)
    tick = dict(bid=100, ask=101, time=now)
    read = Mock(side_effect=[tick, dict(bid=500, ask=510, time=now-timedelta(hours=1))])
    monkeypatch.setattr(conn, "get_tick", read)
    assert conn.get_fresh_tick() is tick
    read.assert_called_once()
    assert conn.get_fresh_tick() is None


def test_missing_sweep_identity_cannot_reconfirm():
    from src.smc_strategy import smc_engine
    assert not smc_engine._check_sweep_level_present({"sweep": {}}, "BUY")[0]


def test_stale_structures_removed_when_refresh_fails(monkeypatch):
    from src.market_structure import MarketStructureAnalyzer
    obj = MarketStructureAnalyzer()
    obj.structure_cache["h4"] = NS(bias="bullish")
    monkeypatch.setattr(obj, "analyze_timeframe", lambda tf: None)
    obj.analyze_all_timeframes()
    assert obj.get_structure("h4") is None


def test_legacy_live_settings_do_not_enable_startup(monkeypatch):
    from src import main
    monkeypatch.setattr(main, "config", NS(trading=NS(mode="LIVE"), safety=NS(demo_only=False)))
    with pytest.raises(RuntimeError, match="DEMO"):
        main.TradingAgent._verify_selected_mode(None)


def test_nonfinite_manual_request_refused():
    from pydantic import ValidationError
    from dashboard.backend.main import TradeRequest
    with pytest.raises(ValidationError):
        TradeRequest(direction="BUY", entry_price=float("inf"), sl_price=99, tp_price=102)


def test_reserved_opening_claim_is_exact_and_single_use(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from src.database_manager import DatabaseManager, OrderRequest, RiskReservation
    db = DatabaseManager("sqlite:///" + str(tmp_path / "claims.db"))
    db.create_tables()
    payload = {"volume": 0.1, "fingerprint": "plan"}
    request_id = db.add(OrderRequest(symbol="GOLD", magic_number=1, order_type="BUY",
                                     volume=0.1, request_data=payload, fingerprint="plan"))
    assert not db.claim_opening(request_id, payload, .9)
    db.add(RiskReservation(fingerprint="plan", environment="demo", risk_amount=1, equity_at_reservation=100))
    assert not db.claim_opening(request_id, dict(payload, volume=1.0), .9)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: db.claim_opening(request_id, payload, .9), range(2))) == [False, True]
    assert not DatabaseManager(db.database_url).claim_opening(request_id, payload, .9)


def test_report_returns_use_daily_equity_and_costs():
    from src.backtesting.metrics import calculate_metrics, TradeMetrics
    start = datetime(2026, 11, 23)
    def trade(days, pnl):
        return TradeMetrics(start, start + timedelta(days=days), "BUY", 1, 1,
                            1, pnl + 1, pnl, 0, 0)
    result = calculate_metrics([trade(0, 10), trade(0, 10), trade(2, -6)], 100)
    assert result["daily_returns"] == {"2026-11-23": 20, "2026-11-25": -5}
    assert result["monthly_returns"] == {"2026-11": 14}
    assert result["expectancy"] == pytest.approx(14/3)
    assert 0 < result["sortino_ratio"] < float("inf")


def test_websocket_broadcast_serializes_tick_timestamp():
    import asyncio, json
    from dashboard.backend.main import ConnectionManager
    class Socket:
        async def send_json(self, payload):
            self.received = json.dumps(payload, allow_nan=False)
    manager, socket = ConnectionManager(), Socket()
    asyncio.run(manager.connect(socket))
    asyncio.run(manager.broadcast({"tick": {"time": datetime(2026, 11, 23, tzinfo=timezone.utc)}}))
    assert json.loads(socket.received)["tick"]["time"].startswith("2026-11-23T")


def test_cancel_requires_complete_unfilled_history(monkeypatch):
    from src import mt5_connector as mod
    c = MT5Connector()
    c._symbol_name = "GOLD"
    order = NS(time_setup=1000, ticket=91, symbol="GOLD", magic=c.trading_config.magic_number,
               state=2, volume_initial=0.2, volume_current=0.2)
    monkeypatch.setattr(mod.mt5, "ORDER_STATE_CANCELED", 2, raising=False)
    monkeypatch.setattr(mod.mt5, "ORDER_STATE_EXPIRED", 6, raising=False)
    monkeypatch.setattr(mod.mt5, "history_orders_get", lambda **_: [order], raising=False)
    monkeypatch.setattr(mod.mt5, "history_deals_get", lambda *args: [])
    assert c.confirms_unfilled_cancel(91)
    monkeypatch.setattr(mod.mt5, "history_deals_get", lambda *args: [NS(order=91)])
    assert not c.confirms_unfilled_cancel(91)
    monkeypatch.setattr(mod.mt5, "history_deals_get", lambda *args: [])
    order.volume_current = 0.1
    assert not c.confirms_unfilled_cancel(91)


def test_nonfinite_broker_exposure_cannot_reserve(tmp_path):
    from src.database_manager import DatabaseManager, RiskReservation
    db = DatabaseManager("sqlite:///" + str(tmp_path / "risk.db"))
    db.create_tables()
    ok, _ = db.reserve_risk_atomic("signal", "demo", 1, 100, 5,
                                   lambda: (set(), float("nan"), 0), 2)
    assert not ok
    assert db.query(RiskReservation) == []


def test_copying_an_expired_calendar_cannot_make_it_fresh(tmp_path):
    import json
    from src.news_filter import NewsFilter
    news = NewsFilter()
    news.calendar_path = tmp_path / "calendar.json"
    news.calendar_path.write_text(json.dumps({"events": [{"timestamp":"2001-01-01T12:00:00Z",
        "currency":"USD", "impact":"high", "event":"Historical event"}]}))
    import os, time
    past = int(time.time()) - 2
    os.utime(news.calendar_path, (past, past))
    with pytest.raises(ValueError, match="cover"):
        news._load_calendar_file()


@pytest.mark.parametrize("section,key,value", [("risk","max_open_positions",1.5),
    ("risk","daily_loss_limit_percent",float("nan")), ("trading","magic_number",0)])
def test_malformed_explicit_safety_cap_refuses_config(monkeypatch, section, key, value):
    monkeypatch.setitem(config._raw_config[section], key, value)
    with pytest.raises(ValueError, match=key):
        getattr(config, section)


def test_validator_fails_closed_without_broker_day(monkeypatch):
    from src.signal_validator import signal_validator, risk_manager
    monkeypatch.setattr(risk_manager, "_get_risk_day_start_utc", lambda: None)
    assert not signal_validator._check_daily_trade_limit()
