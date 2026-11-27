"""Exercise production journal, reservation, gate, connector and recovery together.

Upstream signal validation, sizing, session and market conditions are supplied;
account identity, quotes, submission claim and all database writes are real code.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import Mock
import time

import pytest
from sqlalchemy import text
from src import database_manager as dm, entry_gate as eg, order_executor as oe
from src import mt5_connector as mc, risk_manager as rm, trade_manager as tm
from src.config_loader import config


@pytest.fixture
def rig(tmp_path, monkeypatch):
    path = "sqlite:///" + str(tmp_path / "journal.sqlite")
    def reopen():
        db = dm.DatabaseManager(path)
        db.create_tables()
        for module in (dm, oe, eg, rm, tm):
            monkeypatch.setattr(module, "db_manager", db)
        return db
    db = reopen()
    db.add(dm.AppSettings(key="unresolved_recon_demo", value='{"tickets":[],"errors":""}'))
    account = NS(login=int(config.mt5.login), server=config.mt5.server, trade_mode=0,
                 name="Synthetic", company="Test", currency="USD", margin=0., margin_level=0.,
                 margin_free=10000., equity=10000., balance=10000., leverage=100,
                 trade_allowed=True, trade_expert=True, margin_mode=2)
    connector = mc.MT5Connector()
    connector._initialized = True
    connector._symbol_name = "GOLD"
    connector._symbol_info = NS(name="GOLD", point=.01, digits=2, tick_value=1., tick_size=.01, trade_tick_size=.01, trade_stops_level=0, volume_step=.01, volume_min=.01, volume_max=100., filling_mode=2)
    for module in (eg, oe, rm, tm):
        monkeypatch.setattr(module, "mt5_connector", connector)
    orders, positions, deals, history, sent = [], [], [], [], []
    sdk = mc.mt5
    def get_orders(**kw):
        return [o for o in orders if "ticket" not in kw or o.ticket == kw["ticket"]]
    for name, func in dict(account_info=lambda: account, terminal_info=lambda: NS(connected=True, trade_allowed=True, tradeapi_disabled=False),
            symbol_info_tick=lambda _: NS(bid=2001., ask=2001.1, last=2001., volume=1,
                                         time=time.time(), time_msc=time.time()*1000, flags=0),
            symbol_info=lambda _: connector._symbol_info, orders_get=get_orders, positions_get=lambda **kw: positions,
            history_deals_get=lambda *args, **kw: deals, history_orders_get=lambda **kw: history,
            order_calc_margin=lambda *args: 10.,
            order_calc_profit=lambda side, symbol, volume, entry, stop: (stop-entry)*volume*100*(1 if side==0 else -1),
            order_check=lambda payload: NS(retcode=0), last_error=lambda: (0, "offline")).items():
        monkeypatch.setattr(sdk, name, func, raising=(name != "order_calc_margin"))
    def send(payload):
        sent.append(payload.copy())
        return NS(retcode=sdk.TRADE_RETCODE_PLACED if payload["action"] == sdk.TRADE_ACTION_PENDING
                  else sdk.TRADE_RETCODE_DONE, comment="ok", order=91, deal=0, volume=.1, price=2000.)
    monkeypatch.setattr(sdk, "order_send", send)
    # Inputs upstream of this integration boundary.
    monkeypatch.setattr(oe.signal_validator, "validate_signal", lambda *a, **k: NS(valid=True))
    monkeypatch.setattr(rm.risk_manager, "calculate_position_size", lambda *a: NS(lot_size=.1, risk_amount=50., equity=10000.))
    monkeypatch.setattr(eg.session_filter, "is_trading_allowed", lambda: True)
    monkeypatch.setattr(eg.market_data, "is_weekend_protection_active", lambda: False)
    monkeypatch.setattr(eg.market_data, "is_market_data_reliable", lambda: (True, "fixture"))
    monkeypatch.setattr(eg.market_data, "get_spread_status", lambda: (1., "ok"))
    monkeypatch.setattr(eg.news_filter, "should_block_trading", lambda: {"block": False})
    monkeypatch.setattr(rm.risk_manager, "check_risk_limits", lambda: {"ok": True})
    return NS(db=db, reopen=reopen, executor=oe.OrderExecutor(), gate=eg.EntryGate(lambda: False, lambda: False),
              orders=orders, positions=positions, history=history, deals=deals, sent=sent, send=send,
              sdk=sdk, account=account, connector=connector)


def pending(tag):
    return NS(ticket=91, symbol="GOLD", magic=config.trading.magic_number, type=2,
              volume_initial=.1, volume_current=.1, price_open=2000., sl=1995., tp=2010.,
              comment=tag, time_setup=time.time(), time_expiration=0)


@pytest.mark.parametrize("failure", ["missing", "timeout", "exception", "journal"])
def test_accepted_then_lost_response(rig, sample_signal, monkeypatch, failure):
    exercise_accepted_then_lost_response(rig, sample_signal, monkeypatch, failure)


def exercise_accepted_then_lost_response(rig, sample_signal, monkeypatch, failure):
    def send(payload):
        result = rig.send(payload)  # the simulated broker accepted the mutation
        if failure == "missing":
            return None
        if failure == "timeout":
            return NS(retcode=10012, comment="timeout", order=0, deal=0, volume=0, price=0)
        if failure == "exception":
            raise ConnectionError("lost reply")
        return result
    if failure == "journal":
        with rig.db.engine.begin() as conn:
            conn.execute(text("CREATE TRIGGER lose_reply BEFORE UPDATE OF response_data ON order_requests "
                              "BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END"))
    monkeypatch.setattr(rig.sdk, "order_send", send)
    result = rig.executor.execute_signal(sample_signal, gate=rig.gate)
    assert len(rig.sent) == 1, result.error
    assert not result.success and result.uncertain
    assert "fingerprint" not in rig.sent[0]
    tag = rig.sent[0]["comment"]
    rig.db.close()
    db = rig.reopen()
    executor = oe.OrderExecutor()
    with db.get_session() as session:
        req = session.query(dm.OrderRequest).one()
        assert req.status == ("sent" if failure == "journal" else "uncertain")
        assert req.request_data["comment"] == tag and req.comment.startswith("SMC_")
        # Move past the recovery grace period, keeping broker time consistent.
        req.timestamp = datetime.utcnow() - timedelta(minutes=6)
        timestamp = req.timestamp
    assert executor.has_unresolved_reconciliation()
    assert not executor.execute_signal(sample_signal, gate=rig.gate).success
    # No evidence, then a similar order with a different execution ID.
    executor.reconcile_pending_orders()
    other = pending("unrelated")
    other.time_setup -= 360
    rig.orders.append(other)
    executor._reconcile_uncertain_and_stuck_requests()
    assert executor.has_unresolved_reconciliation()
    assert db.query(dm.RiskReservation)[0].status == "active"
    other.comment = tag
    executor._reconcile_uncertain_and_stuck_requests()
    req = db.query(dm.OrderRequest)[0]
    assert req.status == "placed" and req.mt5_ticket == 91
    assert db.query(dm.RiskReservation)[0].status == "active"
    rig.orders.clear()
    other.state = rig.sdk.ORDER_STATE_CANCELED
    rig.history.append(other)
    executor.reconcile_pending_orders()
    assert db.query(dm.OrderRequest)[0].status == "cancelled"
    assert db.query(dm.RiskReservation)[0].status == "released"
    assert len(rig.sent) == 1


def test_kill_survives_restart_and_owned_cancel_allowed(rig, sample_signal):
    assert rm.risk_manager.set_kill_switch(True, "test").ok
    rig.db.close()
    db = rig.reopen()
    assert rm.RiskManager().is_kill_switch_active()
    result = oe.OrderExecutor().execute_signal(sample_signal, gate=rig.gate)
    assert not result.success and "kill switch" in result.error.lower() and not rig.sent
    rig.orders.append(pending("owned"))
    assert rig.connector.delete_order(91).success
    assert [p["action"] for p in rig.sent] == [rig.sdk.TRADE_ACTION_REMOVE]
    assert db.query_one(dm.AppSettings, key="kill_switch").value == "true"


@pytest.mark.parametrize("quota", ["max_daily_trades", "max_pending_orders", "max_positions"])
def test_concurrent_admission_at_last_slot(rig, sample_signal, monkeypatch, quota):
    monkeypatch.setattr(rm.risk_manager.trading_config, quota, 1)
    def enter(i):
        signal = deepcopy(sample_signal)
        signal.entry_price -= i * .01
        return rig.executor.execute_signal(signal, gate=rig.gate)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(enter, range(8)))
    assert sum(r.success for r in results) == len(rig.sent) == 1
    assert len(rig.db.query(dm.RiskReservation)) == 1


def test_remainder_cancel_and_delayed_deal_after_restart(rig, sample_signal, monkeypatch):
    exercise_remainder_cancel_and_delayed_deal_after_restart(rig, sample_signal, monkeypatch)


def exercise_remainder_cancel_and_delayed_deal_after_restart(rig, sample_signal, monkeypatch):
    assert rig.executor.execute_signal(sample_signal, gate=rig.gate).pending
    order = pending(rig.sent[0]["comment"])
    order.volume_current = .06
    rig.orders.append(order)
    pos = NS(ticket=3003, identifier=2002, magic=order.magic, symbol="GOLD", volume=.04,
             type=0, price_open=2000., price_current=2001., sl=1995., tp=2010.,
             swap=0., profit=4., comment=order.comment, time=time.time(), time_update=0)
    rig.positions.append(pos)
    rig.executor.reconcile_pending_orders()
    assert rig.db.query(dm.OrderRequest)[0].status == "placed"
    assert rig.db.query(dm.RiskReservation)[0].status == "active"
    rig.orders.clear()
    order.state = rig.sdk.ORDER_STATE_CANCELED
    rig.history.append(order)
    rig.db.close()
    db = rig.reopen()
    executor = oe.OrderExecutor()
    monkeypatch.setattr(oe, "trade_manager", tm.TradeManager())
    executor.reconcile_pending_orders()
    assert db.query(dm.OrderRequest)[0].status == "uncertain"
    assert db.query(dm.RiskReservation)[0].status == "active"
    rig.deals.append(NS(ticket=810, order=91, position_id=2002, magic=order.magic, symbol="GOLD",
                        type=0, entry=0, volume=.04, price=2000., commission=0., profit=0.,
                        swap=0., comment=order.comment, time=time.time()))
    with db.get_session() as session:
        session.query(dm.OrderRequest).one().timestamp -= timedelta(minutes=6)
    executor.reconcile_pending_orders()
    request = db.query(dm.OrderRequest)[0]
    assert request.status == "filled" and request.mt5_ticket == 91
    recorded = db.query(dm.OpenPosition)[0]
    assert (recorded.ticket, recorded.remaining_volume, recorded.sl) == (3003, .04, 1995.)
    assert db.query(dm.ExecutedOrder)[0].order_request_id == request.id
    assert db.query(dm.RiskReservation)[0].status == "released"
    assert len(rig.sent) == 1


def test_backup_retains_stop_and_outstanding_request(rig, sample_signal, tmp_path):
    from tools.database_backup import backup, verify
    assert rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    assert rm.risk_manager.set_kill_switch(True).active
    copy = tmp_path / "saved.db"
    backup(tmp_path / "journal.sqlite", copy)
    verify(copy)
    with pytest.raises(FileExistsError):
        backup(tmp_path / "journal.sqlite", copy)
    restored = dm.DatabaseManager(f"sqlite:///{copy}")
    restored.create_tables()
    assert restored.query_one(dm.AppSettings, key="kill_switch").value == "true"
    assert restored.query(dm.OrderRequest)[0].mt5_ticket == 91
    assert restored.query(dm.RiskReservation)[0].status == "active"


def test_migration_preserves_unresolved_duplicates(tmp_path):
    from sqlalchemy.exc import IntegrityError
    db = dm.DatabaseManager(f"sqlite:///{tmp_path}/legacy.db")
    db.create_tables()
    with db.engine.begin() as conn:
        conn.execute(text("DROP INDEX uq_order_requests_active_fp"))
    for status in ("sent", "uncertain"):
        db.add(dm.OrderRequest(magic_number=1, symbol="GOLD", order_type="0",
                               volume=.1, fingerprint="legacy", status=status))
    with pytest.raises(IntegrityError):
        db.create_tables()
    assert sorted(r.status for r in db.query(dm.OrderRequest)) == ["sent", "uncertain"]


@pytest.mark.parametrize("mode", [1, 2])
def test_account_switch_refuses_both_entry_and_cancel(rig, sample_signal, mode):
    rig.account.trade_mode = mode
    assert not rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    rig.orders.append(pending("owned"))
    assert not rig.connector.delete_order(91).success
    assert not rig.sent


def test_last_moment_emergency_stop_blocks_reserved_send(rig, sample_signal, monkeypatch):
    def preflight(payload):
        assert rm.risk_manager.set_kill_switch(True).active
        return NS(retcode=0)
    monkeypatch.setattr(rig.sdk, "order_check", preflight)
    result = rig.executor.execute_signal(sample_signal, gate=rig.gate)
    assert not rig.sent and not result.success
    assert rig.db.query(dm.RiskReservation)[0].status == "active"


def test_candle_series_to_plan_fill_and_closed_ledger(rig, monkeypatch):
    """Deterministic displacement/FVG replay; use real signal validation and sizing."""
    import asyncio
    import math
    from collections import deque
    from datetime import timezone
    from src import main, market_data as md, smc_strategy as smc, signal_validator as sv
    from src.market_data import Candle

    bars = {}
    now = datetime.now(timezone.utc)
    for frame, minutes in md.market_data._TF_MINUTES.items():
        group = []
        for i in range(150):
            price = 2100 + i*.15 + 3*math.sin(i*math.pi/8)
            o, c = price-.15, price
            if frame == "m5":
                o, c = 2000., 2000.
                if i == 147:
                    o, c = 2000., 2014.
                if i >= 148:
                    o, c = 2014., 2014.
            group.append(Candle(now - timedelta(minutes=(149-i)*minutes), o, max(o,c)+.5,
                                min(o,c)-.5, c, volume=20))
        bars[frame] = deque(group)
    monkeypatch.setattr(md.market_data, "_candle_cache", bars)
    monkeypatch.setattr(md, "mt5_connector", rig.connector)
    from src import liquidity, order_blocks, fair_value_gaps
    for module in (smc, liquidity, order_blocks, fair_value_gaps):
        monkeypatch.setattr(module, "mt5_connector", rig.connector)
    monkeypatch.setattr(smc.smc_engine, "strategies", ["displacement_fvg"])
    monkeypatch.setattr(main, "db_manager", rig.db)
    monkeypatch.setattr(sv, "db_manager", rig.db)
    monkeypatch.setattr(sv, "mt5_connector", rig.connector)
    monkeypatch.setattr(main, "order_executor", rig.executor)
    manager = tm.TradeManager()
    monkeypatch.setattr(oe, "trade_manager", manager)
    monkeypatch.setattr(sv.market_data, "is_trading_session", lambda: True)
    # Restore the real upstream subsystems that the narrower transport tests isolate.
    validator, risk = sv.SignalValidator(), rm.RiskManager()
    for module in (oe, main):
        monkeypatch.setattr(module, "signal_validator", validator)
    for module in (oe, eg, sv):
        monkeypatch.setattr(module, "risk_manager", risk)
    rig.db.add(dm.AccountSnapshot(balance=10000., equity=10000., environment="demo"))
    for name, value in dict(contract_size=100., volume_min=.01, volume_max=100., volume_step=.01,
                            margin_initial=1000., filling_mode=2).items():
        setattr(rig.connector._symbol_info, name, value)
    monkeypatch.setattr(rig.sdk, "symbol_info", lambda _: rig.connector._symbol_info)
    agent = main.TradingAgent()
    agent._entry_gate = rig.gate
    assert rig.gate.check().ok, rig.gate.check().reason
    asyncio.run(agent._trading_cycle())
    plans = rig.db.query(dm.TradePlan)
    assert len(plans) == 1
    plan = plans[0]
    assert plan.status == "WAITING" and plan.setup_state["displacement"]["direction"] == "bullish"
    quote = rig.sdk.symbol_info_tick("GOLD")
    quote.ask = plan.entry_price
    quote.bid = quote.ask - .05
    monkeypatch.setattr(rig.sdk, "symbol_info_tick", lambda _: quote)
    def fill(payload):
        result = rig.send(payload)
        rig.positions.append(NS(ticket=91, identifier=555, time=time.time(), type=0,
            price_open=payload["price"], price_current=payload["price"], volume=payload["volume"],
            sl=payload["sl"], tp=payload["tp"], magic=payload["magic"], comment=payload["comment"],
            symbol="GOLD", profit=0., swap=0.))
        return result
    monkeypatch.setattr(rig.sdk, "order_send", fill)
    asyncio.run(agent._process_trade_plans())
    recorded = rig.db.query_one(dm.TradePlan, id=plan.id)
    assert recorded.status == "EXECUTED", recorded.invalidated_reason
    assert recorded.reconfirmation["ask"] == plan.entry_price
    assert rig.db.query(dm.TradingSignal)[0].plan_id == plan.id
    assert len(rig.sent) == 1 and manager.get_position_state(91)["current_sl"] == rig.sent[0]["sl"]
    p = rig.positions.pop()
    for i, (entry, price, profit) in enumerate([(0, p.price_open, 0.), (1, p.tp, 100.)]):
        rig.deals.append(NS(ticket=100+i, order=91+i, position_id=555, magic=p.magic, symbol="GOLD",
                            type=i, entry=entry, volume=p.volume, price=price, commission=-.5,
                            swap=0., profit=profit, comment=p.comment, time=time.time()+i))
    assert manager.reconcile_with_broker()
    closed = rig.db.query(dm.ClosedTrade)
    assert [(t.ticket, t.strategy, t.net_profit) for t in closed] == [(91, "displacement_fvg", 99.)]
    asyncio.run(agent._trading_cycle())
    assert len(rig.db.query(dm.TradePlan)) == len(rig.sent) == 1


def test_verified_copy_migration_refuses_identity_change(rig, tmp_path):
    from tools.prepare_journal import prepare
    from tools.database_backup import backup
    source, adopted, refused = [tmp_path / name for name in ("saved.db", "adopted.db", "refused.db")]
    backup(tmp_path / "journal.sqlite", source)
    identity = (42, "DEMO-server", "GOLD", 123)
    with pytest.raises(RuntimeError, match="Legacy"):
        prepare(source, refused, identity, False)
    assert not refused.exists()
    prepare(source, adopted, identity, True)
    with pytest.raises(RuntimeError, match="another account"):
        prepare(adopted, refused, (43, *identity[1:]), True)
    assert not refused.exists()
    assert rig.db.query_one(dm.AppSettings, key="broker_identity_v1") is None


def test_audit_json_redacts_exception_and_preserves_newlines(monkeypatch):
    import logging
    import json
    from src.logger import JournalFormatter
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test_private_secret")
    record = logging.LogRecord("connector", logging.ERROR, "", 1, 'a"b\n%s', ("test_private_secret",), None)
    assert json.loads(JournalFormatter().format(record))["message"] == 'a"b\n[redacted]'


def test_closed_ledger_broker_day_rolls_across_month():
    from src.backtesting.metrics import calculate_metrics, TradeMetrics
    when = datetime(2025, 2, 1, 1)
    t = TradeMetrics(when, when, "SELL", 100., 101., 1., -1., -2., -.1, 0.)
    m = calculate_metrics([t], 100., rollover=2)
    assert m["monthly_returns"] == {"2025-01": -2.}
    assert m["daily_returns"] == {"2025-01-31": -2.}
    assert m["largest_win"] == 0 and m["largest_loss"] == -2


def test_journal_requires_local_operator_and_omits_payload(rig, sample_signal, monkeypatch):
    import asyncio
    import httpx
    from dashboard.backend import main
    monkeypatch.setattr(main, "db_manager", rig.db)
    assert rig.executor.execute_signal(sample_signal, gate=rig.gate).pending
    async def query():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                     base_url="http://localhost") as client:
            assert (await client.get("/api/execution-journal")).status_code == 401
            response = await client.get("/api/execution-journal", headers={"Authorization":"Bearer offline-test"})
            assert response.status_code == 200
            data = response.json()
            assert data["reservations"] == 1 and data["requests"][0]["status"] == "placed"
            assert rig.sent[0]["comment"] not in response.text and "request_data" not in response.text
    asyncio.run(query())


def test_shutdown_fails_with_empty_broker_list_and_outstanding_request(rig, sample_signal, tmp_path, monkeypatch):
    import asyncio
    from src import main
    assert rig.executor.execute_signal(sample_signal, gate=rig.gate).pending
    monkeypatch.setattr(main, "order_executor", rig.executor)
    monkeypatch.setattr(main, "mt5_connector", rig.connector)
    agent = main.TradingAgent()
    agent._lock_file = tmp_path / "agent.lock"
    assert agent._acquire_instance_lock()
    agent._mt5_started = True
    events = []
    monkeypatch.setattr(agent, "_save_account_snapshot", lambda: events.append("snapshot"))
    monkeypatch.setattr(rig.connector, "shutdown", lambda: events.append("disconnect"))
    with pytest.raises(RuntimeError, match="pending or unresolved requests"):
        asyncio.run(agent.shutdown())
    assert events == ["snapshot", "disconnect"] and not agent._lock_file.exists()
    assert rig.db.query(dm.RiskReservation)[0].status == "active"


def test_partial_market_acknowledgement_does_not_free_reservation(rig, sample_signal, monkeypatch):
    monkeypatch.setattr(rm.risk_manager, "calculate_position_size", lambda *a: NS(lot_size=.1, risk_amount=61., equity=10000.))
    def partial(payload):
        result = rig.send(payload)
        result.retcode = rig.sdk.TRADE_RETCODE_DONE_PARTIAL
        result.volume = .04
        return result
    monkeypatch.setattr(rig.sdk, "order_send", partial)
    result = rig.executor.execute_signal(sample_signal, gate=rig.gate, market_entry=True)
    assert result.uncertain and not result.success, result.error
    assert len(rig.sent) == 1
    assert rig.db.query(dm.OrderRequest)[0].status == "uncertain"
    assert rig.db.query(dm.RiskReservation)[0].status == "active"

def test_account_switch_during_broker_preflight_never_sends(rig, sample_signal, monkeypatch):
    def switch(payload):
        rig.account.trade_mode = 2
        return NS(retcode=0)
    monkeypatch.setattr(rig.sdk, "order_check", switch)
    assert not rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    assert not rig.sent

def test_netting_blocks_entries_and_position_changes_but_allows_owned_cancel(rig, sample_signal):
    rig.account.margin_mode = 0
    result = rig.executor.execute_signal(sample_signal, gate=rig.gate)
    assert not result.success and not rig.sent
    assert "ownership" in rig.connector._safety_precheck(position=True)
    rig.orders.append(pending("owned"))
    assert rig.connector.delete_order(91).success
    assert [p["action"] for p in rig.sent] == [rig.sdk.TRADE_ACTION_REMOVE]

def test_native_mutation_events_are_durable_and_do_not_expose_tokens(rig, sample_signal, tmp_path, monkeypatch):
    import json
    from src import mutation_audit as audit
    path = tmp_path / "mutation.jsonl"
    monkeypatch.setattr(audit, "AUDIT_PATH", path)
    def send(payload):
        before = json.loads(path.read_text())
        assert before["phase"] == "intent" and before["request"]["volume"] == payload["volume"]
        return rig.send(payload)
    monkeypatch.setattr(rig.sdk, "order_send", send)
    assert rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    intent, response = map(json.loads, path.read_text().splitlines())
    assert intent["id"] == response["id"] and intent["request_id"] == rig.db.query(dm.OrderRequest)[0].id
    assert response["phase"] == "response" and response["order"] == 91
    assert "fingerprint" not in path.read_text() and "comment" not in path.read_text()


def test_audit_response_failure_is_uncertain(rig, sample_signal, monkeypatch):
    from src import mutation_audit
    def fail(correlation, phase, details):
        if phase == "response":
            raise OSError("simulated audit disk full")
    monkeypatch.setattr(mutation_audit, "append_event", fail)
    result = rig.executor.execute_signal(sample_signal, gate=rig.gate)
    assert result.uncertain and not result.success and len(rig.sent) == 1
    assert rig.db.query(dm.RiskReservation)[0].status == "active"

@pytest.mark.parametrize("estimate", [None, float("nan"), 5., -60.])
def test_boundary_requires_independent_terminal_loss_within_reservation(rig, sample_signal, monkeypatch, estimate):
    monkeypatch.setattr(rig.sdk, "order_calc_profit", lambda *args: estimate)
    assert not rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    assert not rig.sent
    assert rig.db.query(dm.OrderRequest)[0].status == "rejected"
