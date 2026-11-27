from datetime import datetime, timezone
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from src.config_loader import config
from src.risk_manager import RiskManager
from tools.identify_account import identify


@pytest.mark.parametrize("zone", ["Asia/Kolkata", "America/New_York", "Europe/Helsinki", "UTC"])
@pytest.mark.parametrize("stamp", ["2025-02-01T00:00:00", "2025-01-31T23:59:59.999999"])
def test_risk_day_independent_of_host_and_broker(zone, stamp):
    utc = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    assert RiskManager._get_risk_day_start_utc(utc.astimezone(ZoneInfo(zone))) == utc.replace(hour=0, minute=0, second=0, microsecond=0)


@pytest.mark.parametrize("mode,trade_mode,server,permitted",[
    ("DEMO",0,"verified",True),("LIVE",2,"verified",True),
    ("DEMO",1,"verified",False),("LIVE",2,"other",False)])
def test_auto_identification_only(mode,trade_mode,server,permitted,tmp_path):
    from unittest.mock import Mock
    path=tmp_path/"terminal"
    sdk=Mock(ACCOUNT_TRADE_MODE_REAL=2,ACCOUNT_TRADE_MODE_DEMO=0,ACCOUNT_MARGIN_MODE_RETAIL_HEDGING=2)
    sdk.account_info.return_value=NS(trade_mode=trade_mode,margin_mode=2,login=42,server=server)
    cfg=NS(live_allowed_account=42,get_account_info_for_mode=lambda _:{"login":42,"server":"verified","path":str(path)})
    if permitted:
        assert identify(sdk,cfg,path)==mode
    else:
        with pytest.raises(ValueError):
            identify(sdk,cfg,path)
    sdk.login.assert_not_called()
    sdk.order_send.assert_not_called()
    sdk.shutdown.assert_called_once()


def test_group_budget_counts_existing_and_all_inflight(tmp_path):
    from src.database_manager import DatabaseManager
    db=DatabaseManager("sqlite:///"+str(tmp_path/"risk.db"))
    db.create_tables()
    # $4 observed same-side/symbol risk, $5 per-candidate, $12 subgroup ceiling.
    # First fits; existing plus held plus second candidate would be $14.
    def reserve(fp):
        return db.reserve_risk_atomic(fp,"demo",5,1000,100,
                   lambda:(set(),4,0,set(),[(4,12)]),10)
    try:
        assert reserve("first")[0]
        assert not reserve("second")[0]
    finally:
        db.close()


def test_strategy_caps_reject_unknown_profile_keys(monkeypatch):
    monkeypatch.setitem(config._raw_config,"portfolio_limits",{"LIVE":{"max_posiitions":4}})
    with pytest.raises(ValueError,match="Unknown portfolio"):
        config.validate_execution_limits()


def test_exact_broker_grid_fine_step():
    result,adjusted=RiskManager()._adjust_lot_size(.0179, NS(volume_min=.01,volume_step=.0025,volume_max=1))
    assert result==.0175 and adjusted


def test_bad_source_time_denies_daily_baseline(monkeypatch):
    from src import risk_manager as rm, mt5_connector as connector
    start=RiskManager._get_risk_day_start_utc()
    monkeypatch.setattr(rm.mt5_connector,"get_account_info",lambda:NS(balance=10000))
    monkeypatch.setattr(connector.mt5,"history_deals_get",lambda *a:[
        NS(time=start.timestamp()-1,profit=-1000.,commission=0.,swap=0.)])
    assert RiskManager()._reconstruct_opening_balance_from_history(start) is None


def test_nonzero_rollover_baseline_preserved_not_relabelled(tmp_path,monkeypatch):
    from src import risk_manager as rm
    from src.database_manager import AppSettings, DatabaseManager
    db=DatabaseManager("sqlite:///"+str(tmp_path/"ledger.db"))
    db.create_tables()
    monkeypatch.setattr(rm,"db_manager",db)
    manager=rm.RiskManager()
    day=manager._get_risk_day_start_utc()
    env=manager.ENVIRONMENT
    db.add(AppSettings(key="daily_baseline_date_"+env,value=day.replace(hour=22).isoformat()))
    db.add(AppSettings(key="daily_baseline_balance_"+env,value="1250"))
    monkeypatch.setattr(manager,"_reconstruct_opening_balance_from_history",lambda start: None)
    try:
        assert manager._get_or_establish_daily_baseline(day) is None
        monkeypatch.setattr(manager,"_reconstruct_opening_balance_from_history",lambda start: 1500)
        assert manager._get_or_establish_daily_baseline(day)==1500
        assert db.query_one(AppSettings,key="daily_baseline_balance_"+env).value=="1250"
        monkeypatch.setattr(manager,"_reconstruct_opening_balance_from_history",lambda start: 1100)
        assert manager._get_or_establish_daily_baseline(day)==1500
    finally:
        db.close()


def test_group_cap_serializes_racing_reservations(tmp_path):
    from src.database_manager import DatabaseManager
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    db=DatabaseManager("sqlite:///"+str(tmp_path/"groups.db"))
    db.create_tables()
    barrier=Barrier(2)
    def reserve(i):
        barrier.wait(5)
        return db.reserve_risk_atomic(str(i),"demo",4,1000,100,
                  lambda:(set(),1,0,set(),[(1,8)]),100)[0]
    try:
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(reserve,range(2)))==[False,True]
    finally:
        db.close()


def test_manual_strategy_cap_blocks_before_reserving(monkeypatch):
    monkeypatch.setitem(config._raw_config,"portfolio_limits",{"DEMO":{"strategy_per_trade_percent":{"manual":0.25}}})
    rm=RiskManager()
    assert rm.try_reserve("fp","demo",3,1000,symbol="GOLD",direction="BUY",strategy="manual")[0] is False


@pytest.mark.parametrize("loss_value,expected",[(1.35,1.35),(None,None),(float("nan"),None),(0,None)])
def test_other_symbol_uses_deposit_currency_loss_value(monkeypatch,loss_value,expected):
    from src import mt5_connector as mc
    info=NS(point=.01,trade_contract_size=100,trade_tick_size=.01,
            trade_tick_value=1.01,trade_tick_value_loss=loss_value)
    monkeypatch.setattr(mc.mt5,"symbol_info",lambda s:info)
    monkeypatch.setattr(mc.mt5,"symbol_select",lambda *a:True)
    specs=mc.MT5Connector().get_symbol_specs("OTHER")
    assert (specs and specs["tick_value"])==expected


@pytest.mark.parametrize("cap,expected",[("symbol_risk_percent",9),("direction_risk_percent",6)])
def test_scoped_cap_uses_matching_foreign_and_manual_exposure(monkeypatch,cap,expected):
    from src import risk_manager as module
    rm=RiskManager()
    positions=[{"ticket":1,"type":"BUY","symbol":"GOLD","magic":0,"risk":2},
               {"ticket":2,"type":"SELL","symbol":"GOLD","magic":42,"risk":3},
               {"ticket":3,"type":"SELL","symbol":"OTHER","risk":10}]
    orders=[{"ticket":4,"type":"BUY_LIMIT","symbol":"GOLD","risk":4}]
    monkeypatch.setattr(module.mt5_connector,"get_all_positions",lambda:positions)
    monkeypatch.setattr(module.mt5_connector,"get_all_orders",lambda:orders)
    monkeypatch.setattr(rm,"_calculate_account_open_positions_risk",lambda rows:sum(r["risk"] for r in rows))
    monkeypatch.setattr(rm,"_calculate_account_pending_orders_risk",lambda rows:sum(r["risk"] for r in rows))
    monkeypatch.setitem(config._raw_config,"portfolio_limits",{"DEMO":{cap:1}})
    scratch=[]
    def reserve(**kw):
        scratch.append(kw["broker_exposure"]())
        return True,None
    monkeypatch.setattr(module.db_manager,"reserve_risk_atomic",reserve)
    assert rm.try_reserve("scoped","demo",1,1000,symbol="GOLD",direction="BUY",strategy="manual")[0]
    assert scratch[0][4]==[(expected,10)]


@pytest.mark.parametrize("equity,ok",[(975,True),(950,False),(1049,True),(1050,False)])
def test_daily_loss_and_profit_limits(monkeypatch,equity,ok):
    manager=RiskManager()
    monkeypatch.setattr(manager,"_get_or_establish_daily_baseline",lambda start:1000)
    monkeypatch.setitem(config._raw_config,"portfolio_limits",{"DEMO":{"daily_profit_percent":5}})
    assert manager._check_daily_loss(equity) is ok
