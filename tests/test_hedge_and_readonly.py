from types import SimpleNamespace as NS
import pytest
from test_execution_lifecycle import rig
from tools.mt5_readonly import probe


def test_ticket_scoped_protection_and_partial_close(rig, monkeypatch):
    exercise_hedge_tickets(rig, monkeypatch)


def exercise_hedge_tickets(rig, monkeypatch):
    c, sdk = rig.connector, rig.sdk
    spec = c._symbol_info
    for k, v in dict(
        volume_min=0.01,
        volume_max=100,
        volume_step=0.01,
        trade_stops_level=0,
        trade_freeze_level=0,
    ).items():
        setattr(spec, k, v)
    ours = c.trading_config.magic_number

    def pos(ticket, typ, magic):
        return NS(
            ticket=ticket,
            identifier=ticket + 5000,
            magic=magic,
            type=typ,
            symbol="GOLD",
            volume=0.25,
            sl=1990 if typ == 0 else 2010,
            tp=2030 if typ == 0 else 1970,
            price_open=2000,
        )

    book = {
        p.ticket: p
        for p in (
            pos(11, 0, ours),
            pos(12, 1, ours),
            pos(13, 0, 0),
            pos(14, 1, ours + 1),
        )
    }
    monkeypatch.setattr(
        sdk, "positions_get", lambda ticket: [book[ticket]] if ticket in book else []
    )

    def send(payload):
        result = rig.send(payload)
        target = book[payload["position"]]
        if payload["action"] == sdk.TRADE_ACTION_SLTP:
            target.sl = payload["sl"]
        else:
            target.volume = round(target.volume - payload["volume"], 2)
        return result

    monkeypatch.setattr(sdk, "order_send", send)
    assert c.modify_position(11, sl=1995).success
    assert c.modify_position(12, sl=2007).success
    assert not c.modify_position(12, sl=0.0).success
    assert not c.modify_position(13, sl=1995).success
    assert not c.close_position(14, 0.05).success
    assert c.close_position(12, 0.05).success
    assert [(p.ticket, p.sl, p.volume) for p in book.values()] == [
        (11, 1995, 0.25),
        (12, 2007, 0.20),
        (13, 1990, 0.25),
        (14, 2010, 0.25),
    ]
    assert rig.sent[-1]["position"] == 12 and rig.sent[-1]["type"] == sdk.ORDER_TYPE_BUY


def test_read_only_probe_never_submits_and_rechecks_identity(rig, monkeypatch):
    s, r = rig.sdk, rig.account
    values = dict(
        name="GOLD",
        visible=True,
        point=0.01,
        digits=2,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        trade_tick_size=0.01,
        trade_tick_value=1.0,
        trade_contract_size=100.0,
        trade_stops_level=0,
        trade_freeze_level=0,
        filling_mode=2,
        trade_exemode=1,
    )
    info = NS(**values)
    for k, v in dict(
        __version__="inert",
        TIMEFRAME_M5=5,
        COPY_TICKS_INFO=1,
        symbols_get=lambda: [info],
        symbol_info=lambda sym: info,
        terminal_info=lambda: NS(connected=True, trade_allowed=False, build=0),
        copy_ticks_range=lambda *a: [{"time": int(a[2].timestamp()), "time_msc": int(a[2].timestamp()*1000)}],
        copy_rates_from_pos=lambda *a: [{"time": int(__import__("time").time()//300)*300 - d} for d in (600,300)],
        order_calc_margin=lambda *a: 10,
    ).items():
        monkeypatch.setattr(s, k, v, raising=False)
    result = probe(s, r.login, r.server, "GOLD", 60)
    assert (
        result["account_verified"]
        and result["readonly_check_retcode"] == 0
        and result["one_tick_loss"] < 0
    )
    r.trade_mode = s.ACCOUNT_TRADE_MODE_REAL
    with pytest.raises(RuntimeError, match="DEMO"):
        probe(s, r.login, r.server, "GOLD", 60)
    assert not rig.sent


def test_gold_alias_does_not_select_wrong_contract(rig, monkeypatch):
    monkeypatch.setattr(rig.sdk, "symbols_get", lambda: [NS(name="XAUUSD")])
    monkeypatch.setattr(
        rig.sdk, "symbol_select", lambda *a: pytest.fail("unapproved symbol selected")
    )
    assert rig.connector.trading_config.symbol == "GOLD"
    assert not rig.connector.identify_symbol()


def test_demo_requires_separate_opt_in(rig, sample_signal, monkeypatch):
    monkeypatch.delenv("DEMO_TRADING_ENABLED")
    assert not rig.executor.execute_signal(sample_signal, gate=rig.gate).success
    assert rig.connector._safety_precheck()
    assert not rig.sent


def test_ack_without_matching_volume_keeps_exit_pending(rig, monkeypatch):
    from src.trade_manager import TradeManager
    from src.database_manager import PartialExitIntent

    m = TradeManager()
    m._managed_positions[17] = dict(
        direction="BUY",
        entry_price=2000.0,
        initial_risk_distance=10.0,
        volume=0.2,
        remaining_volume=0.2,
        partial_tps_taken=[],
    )
    sdk = rig.sdk
    c = rig.connector
    spec = c._symbol_info
    for k, v in dict(volume_min=0.01, volume_max=100, volume_step=0.01).items():
        setattr(spec, k, v)
    pos = NS(
        ticket=17,
        identifier=20,
        magic=c.trading_config.magic_number,
        type=sdk.POSITION_TYPE_BUY,
        volume=0.2,
        symbol="GOLD",
        price_open=2000,
        price_current=2020,
        sl=1990,
        tp=2030,
        profit=0,
        swap=0,
        comment="sim",
        time=1000,
    )
    rig.positions.append(pos)

    def ack(payload):
        result = rig.send(payload)
        result.volume = payload["volume"]
        return result  # broker snapshot is still unchanged

    monkeypatch.setattr(sdk, "order_send", ack)
    assert not m.check_partial_tp(17, 2025.0)
    assert len(rig.sent) == 1 and rig.db.query(PartialExitIntent)[0].status == "pending"
    assert not m.check_partial_tp(17, 2030.0) and len(rig.sent) == 1
