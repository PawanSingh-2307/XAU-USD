import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
import pytest
from src.quote_health import snapshot

NOW = datetime(2026,11,27,14,0,tzinfo=timezone.utc)
def report(delta, **overrides):
    t=NOW.timestamp()+delta
    fields=dict(time=t,time_msc=t*1000,bid=2040.,ask=2040.12)
    fields.update(overrides)
    info=NS(select=True,visible=True,trade_mode=4,point=.01,trade_tick_size=.01,
            trade_contract_size=100,trade_tick_value=1.,volume_min=.01,volume_max=50,volume_step=.001)
    return snapshot("GOLD",NS(**fields),info,NS(connected=True,trade_allowed=False),
                    NS(trade_allowed=False),NOW,{},60)

@pytest.mark.parametrize("delta,code",[(7199,"FUTURE_DATED_TICK"),(-61,"STALE_TICK"),(-60,"OK")])
def test_report_explains_decision_without_assuming_broker_offset(delta,code):
    r=report(delta)
    assert r["state"]==code and r["age_seconds"]==-delta
    assert r["ok"]==(code=="OK")
    assert r["terminal_algo_trading"] is False
    json.dumps(r,allow_nan=False)


def test_clock_disagreement_and_invalid_prices_reported_together():
    r=report(-2,time=1,ask=float('nan'),bid=-1)
    assert set(r["reasons"])=={"TIMESTAMP_INCONSISTENCY","INVALID_BID","INVALID_ASK"}
    assert r["last_successful_quote_utc"] is None
    json.dumps(r,allow_nan=False)


def test_empty_feed_does_not_mean_market_closed():
    r=snapshot(None,None,None,None,None,NOW,{},60)
    assert {"TERMINAL_DISCONNECTED","SYMBOL_NOT_SELECTED","NO_TICK_AVAILABLE"}<=set(r["reasons"])
    assert not any("CLOSED" in code for code in r["reasons"])


@pytest.mark.parametrize("operator_hold,reconciled,probe_ok,expected_paused",[
    (True,True,True,True),(False,False,True,True),(False,True,False,True),(False,True,True,False)])
def test_recovery_requires_operator_permission_reconciliation_and_gate(monkeypatch,operator_hold,reconciled,probe_ok,expected_paused):
    import asyncio
    from unittest.mock import Mock
    from src import main
    a=main.TradingAgent()
    a._operator_hold=operator_hold
    a._paused=True
    a._entry_gate=Mock()
    a._entry_gate.probe.return_value=NS(ok=probe_ok,reason="synthetic refusal")
    monkeypatch.setattr(main,"mt5_connector",Mock())
    monkeypatch.setattr(a,"_verify_current_connection",lambda:None)
    monkeypatch.setattr(a,"_save_account_snapshot",lambda:None)
    monkeypatch.setattr(main.trade_manager,"reconcile_with_broker",lambda:reconciled)
    monkeypatch.setattr(main.trade_manager,"get_unresolved_tickets",lambda:set())
    monkeypatch.setattr(main.order_executor,"get_stuck_cancellations",lambda:[])
    asyncio.run(a._health_check())
    assert a._paused is expected_paused
    assert a._entry_gate.probe.call_count==int(reconciled and not operator_hold)


@pytest.mark.parametrize("field,source",[("time","deal"),("time","position"),("time_update","position"),("time_setup","order")])
def test_historical_fields_keep_precision_and_reject_conflicting_clocks(field,source):
    from src.mt5_time import record_time
    row=NS(**{field:1795788000,field+"_msc":1795788000123})
    assert record_time(row,field,source).microsecond==123000
    setattr(row,field+"_msc",1795787999999)
    with pytest.raises(ValueError,match="Inconsistent"):
        record_time(row,field,source)


def test_clock_evidence_distinguishes_consistent_future_from_inconsistent_time():
    ahead = report(7199)
    assert ahead["timestamp_fields_consistent"] is True
    assert ahead["tick_epoch_milliseconds"] - ahead["system_epoch_milliseconds"] == 7199000
    assert not ahead["ok"]
    broken = report(-1,time_msc=NOW.timestamp()*1000)
    assert broken["timestamp_fields_consistent"] is False and broken["tick_epoch_seconds"] is None


def test_invalid_receipt_does_not_replace_last_processed_sample(monkeypatch):
    from src import mt5_connector as module
    from unittest.mock import Mock
    connector = module.MT5Connector()
    connector._initialized = True
    connector._symbol_name = "GOLD"
    clock = int(datetime.now(timezone.utc).timestamp())
    sdk = Mock()
    sdk.symbol_info_tick.return_value = NS(time=clock,time_msc=clock*1000,bid=20,ask=21,
                                          flags=0,volume=1,last=20)
    monkeypatch.setattr(module,"mt5",sdk)
    assert connector.get_fresh_tick() is not None
    sdk.symbol_info_tick.return_value.time_msc = 0
    assert connector.get_fresh_tick() is None
    sdk.symbol_info_tick.return_value = None
    r=connector.quote_health()
    assert "NO_TICK_AVAILABLE" in r["reasons"] and r["last_received_tick"]["raw_tick"]["time_msc"] == 0
    assert r["last_processed_tick"]["tick_utc"] == datetime.fromtimestamp(clock,timezone.utc).isoformat()
    assert r["sample_elapsed_seconds"] >= 0
