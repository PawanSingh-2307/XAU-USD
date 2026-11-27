import sqlite3
from types import SimpleNamespace as NS
from datetime import datetime, timezone
import pytest


def test_newer_sqlite_version_is_never_migrated(tmp_path):
    from src.database_manager import DatabaseManager
    path = tmp_path/"future.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("pragma user_version=77")
    manager=DatabaseManager("sqlite:///"+str(path))
    try:
        with pytest.raises(RuntimeError,match="Unsupported journal schema"):
            manager.create_tables()
        with sqlite3.connect(path) as db:
            assert not db.execute("select name from sqlite_master").fetchall()
            assert db.execute("pragma user_version").fetchone()==(77,)
    finally:
        manager.close()


def test_telegram_forbids_authorized_user_in_another_chat():
    from src.telegram_bot import TelegramBot
    bot=TelegramBot()
    bot.chat_id=71
    bot._authorized_users={71}
    update=NS(effective_chat=NS(type="private",id=71),effective_user=NS(id=71,is_bot=False))
    assert bot._is_authorized(update)
    update.effective_chat=NS(type="group",id=-1234)
    assert not bot._is_authorized(update)
    assert not bot._is_authorized(NS())


def test_rate_budget_refills_and_reductions_are_exempt():
    from src.dashboard_auth import ControlBudget, _LIMITED
    b=ControlBudget(2,10)
    assert b.allow(42) and b.allow(42) and not b.allow(51.99)
    assert b.allow(52)
    for action in ["emergency_stop","close_all","revoke_live","kill_switch","pause"]:
        assert "/api/control/"+action not in _LIMITED


def test_gate_token_expires_with_elapsed_time(monkeypatch):
    from src import gate_token
    start=1_000.
    monkeypatch.setattr(gate_token.time,"monotonic",lambda:start)
    token=gate_token.issue()
    start+=31
    monkeypatch.setattr(gate_token.time,"time",lambda:0)
    assert not gate_token.consume(token)


@pytest.mark.parametrize("configured,actual,demo,accepted",[
    ("DEMO","DEMO",True,True),("LIVE","REAL",False,True),("LIVE","CONTEST",False,False),
    ("DEMO","REAL",False,False),("LIVE","DEMO",True,False)])
def test_monitor_verifies_profile_without_granting_authority(monkeypatch,configured,actual,demo,accepted):
    from dashboard.backend import main
    account=NS(is_demo=demo,trade_mode=actual,login=42,server="test")
    monkeypatch.setattr(main,"config",NS(trading=NS(mode=configured),mt5=NS(login=42,server="test")))
    monkeypatch.setattr(main,"mt5_connector",NS(is_connected=lambda:True,update_account_info=lambda:True,get_account_info=lambda:account))
    assert (main._current_account() is account)==accepted


def test_manual_request_cannot_claim_strategy_budget():
    import asyncio
    from fastapi import HTTPException
    from dashboard.backend.main import TradeRequest,execute_trade
    with pytest.raises(HTTPException) as denied:
        asyncio.run(execute_trade(TradeRequest(direction="buy",entry_price=2000,sl_price=1990,
                                              tp_price=2020,strategy="displacement_fvg")))
    assert denied.value.status_code==400
