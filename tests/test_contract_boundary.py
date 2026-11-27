from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from src.broker_grid import floor_volume, snap_price
from test_execution_lifecycle import rig


def test_nonstandard_contract_grids():
    assert floor_volume(.0189,.01,50,.001)==Decimal(".018")
    assert floor_volume(.029,.015,50,.01)==Decimal(".025")
    assert floor_volume(.009,.01,50,.001) is None
    assert snap_price(2200.123,.25,up=True)==2200.25
    assert snap_price(2200.123,.25,up=False)==2200


@pytest.mark.parametrize("fault",["margin","quote","kill"])
def test_demo_refuses_change_during_intent_flush(rig,sample_signal,monkeypatch,fault):
    from src import mutation_audit,risk_manager
    original=mutation_audit.append_event
    def changed(correlation, phase, details):
        original(correlation,phase,details)
        if phase=="intent":
            if fault=="margin":
                monkeypatch.setattr(rig.sdk,"order_calc_margin",lambda *a: 1e15)
            elif fault=="kill":
                assert risk_manager.risk_manager.set_kill_switch(True,reason="synthetic").ok
            else:
                quote=rig.sdk.symbol_info_tick("GOLD")
                quote.time-=100
                quote.time_msc-=100000
                monkeypatch.setattr(rig.sdk,"symbol_info_tick",lambda _:quote)
    monkeypatch.setattr(mutation_audit,"append_event",changed)
    assert not rig.executor.execute_signal(sample_signal,gate=rig.gate).success
    assert not rig.sent


def test_no_implicit_account_switch(rig,tmp_path,monkeypatch):
    c=rig.connector
    path=tmp_path/"fake-terminal"
    path.touch()
    c.mt5_config.path=str(path)
    c._initialized=False
    monkeypatch.setattr(rig.sdk,"initialize",lambda **kw:True)
    monkeypatch.setattr(rig.sdk,"account_info",lambda:NS(login=c.mt5_config.login+1,server=c.mt5_config.server))
    monkeypatch.setattr(rig.sdk,"login",lambda **kw:pytest.fail("Implicit account switch"))
    assert not c.initialize()

def test_terminal_permission_off_blocks_opening(rig,sample_signal,monkeypatch):
    monkeypatch.setattr(rig.sdk,"terminal_info",lambda:NS(connected=True,trade_allowed=False,tradeapi_disabled=False))
    result=rig.executor.execute_signal(sample_signal,gate=rig.gate)
    assert not result.success and not rig.sent


@pytest.mark.parametrize("side,requested,expected",[(0,1995.02,1995.25),(1,2010.49,2010.25)])
def test_protective_tightening_uses_trade_tick_not_digits(rig,monkeypatch,side,requested,expected):
    c=rig.connector
    pos=NS(ticket=11,symbol="GOLD",magic=c.trading_config.magic_number,sl=1990 if side==0 else 2015,
           tp=2020 if side==0 else 1990,type=side)
    monkeypatch.setattr(rig.sdk,"positions_get",lambda **kw:[pos])
    c._symbol_info.trade_tick_size=.25
    c._symbol_info.trade_freeze_level=0
    payload,error=c._protected_request(11,requested,None)
    assert error is None and payload["sl"]==expected and payload["tp"]==pos.tp
