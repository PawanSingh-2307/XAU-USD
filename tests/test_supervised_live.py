"""Synthetic REAL classification only; no native SDK is imported by the offline runner."""

import hashlib
import json
import sys
from types import SimpleNamespace as NS
from datetime import datetime, timezone, timedelta
import pytest
from test_execution_lifecycle import rig
from src.config_loader import config, LIVE_CONFIRMATION_PHRASE
from src import live_session as auth, database_manager as dm, order_executor as oe
from src import trade_manager as tm, risk_manager as rm


@pytest.fixture
def approved(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(
        type(config), "live_state_directory", property(lambda _: tmp_path)
    )
    # Bind a fresh, independent journal, never adopt a DEMO record.
    db = dm.DatabaseManager("sqlite:///" + str(tmp_path / "live.db"))
    db.create_tables()
    from src import entry_gate as eg

    for mod in [dm, oe, tm, rm, eg]:
        monkeypatch.setattr(mod, "db_manager", db)
    raw = config._raw_config
    monkeypatch.setitem(raw["trading"], "mode", "LIVE")
    monkeypatch.setitem(raw["trading"], "risk_percent", 0.5)
    for k, v in dict(
        login=987,
        server="SIM-REAL",
        allowed_account=987,
        password="inert",
        path="no-terminal",
        enabled=True,
        magic_number=876,
    ).items():
        monkeypatch.setitem(raw["live"], k, v)
    monkeypatch.setitem(raw["safety"], "demo_only", False)
    monkeypatch.setenv("LIVE_TRADING_CONFIRMATION", LIVE_CONFIRMATION_PHRASE)
    rig.account.login, rig.account.server, rig.account.trade_mode = (
        987,
        "SIM-REAL",
        rig.sdk.ACCOUNT_TRADE_MODE_REAL,
    )
    rig.connector.mt5_config, rig.connector.trading_config = config.mt5, config.trading
    contract = dict(
        point=0.01,
        digits=2,
        trade_tick_size=0.01,
        trade_contract_size=100,
        volume_min=0.01,
        volume_max=100,
        volume_step=0.01,
        trade_exemode=1,
        filling_mode=2,
    )
    for k, v in contract.items():
        setattr(rig.connector._symbol_info, k, v)
    monkeypatch.setattr(
        rig.sdk,
        "terminal_info",
        lambda: NS(connected=True, trade_allowed=True, tradeapi_disabled=False),
    )
    monkeypatch.setattr(rig.sdk, "order_calc_margin", lambda *a: 10.0, raising=False)
    executor = oe.OrderExecutor()
    monkeypatch.setattr(oe, "order_executor", executor)
    doc = dict(
        login=987,
        server="SIM-REAL",
        symbol="GOLD",
        magic=876,
        currency="USD",
        contract=contract,
        acceptance="INDEPENDENT WINDOWS DEMO AND LIVE RISK REVIEW APPROVED",
        settings_sha256=auth.settings_digest(config),
        release_sha256=auth.release_digest(),
        minimum_free_bytes=1,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    )
    file = tmp_path / "approval.json"
    file.write_text(json.dumps(doc))
    monkeypatch.setenv(
        "LIVE_REVIEW_SHA256", hashlib.sha256(file.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompt.split("type ")[1].split(" to authorize")[0],
    )
    assert not auth.armed()
    auth.arm(config, file)
    try:
        db.bind_journal("LIVE", 987, "SIM-REAL", "GOLD", 876)
        auth.bound()
        assert db.query_one(dm.AppSettings, key="kill_switch").value == "true"
        db.add(
            dm.AppSettings(
                key="unresolved_recon_live", value='{"tickets":[],"errors":""}'
            )
        )
        auth.recovered()
        yield NS(rig=rig, db=db, executor=executor)
    finally:
        auth.revoke()
        db.close()


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "currency",
        "contract",
        "netting",
        "revoke",
        "contest",
        "margin",
        "server",
        "login",
        "expired",
        "inside-other-process",
        "disk",
        "terminal",
        "permission",
    ],
)
def test_live_journal_to_sdk(approved, sample_signal, monkeypatch, fault):
    r, db, exe = approved.rig, approved.db, approved.executor
    assert not exe.execute_signal(sample_signal, gate=r.gate).success and not r.sent
    # Explicit reset of a disposable synthetic account's stop, through production persistence.
    assert rm.risk_manager.set_kill_switch(False, reason="simulated operator").ok
    if fault == "currency":
        r.account.currency = "EUR"
    if fault == "netting":
        r.account.margin_mode = 0
    if fault == "contest":
        r.account.trade_mode = r.sdk.ACCOUNT_TRADE_MODE_CONTEST
    if fault == "contract":
        r.connector._symbol_info.trade_contract_size = 1
    if fault == "revoke":
        auth.revoke()
    if fault == "margin":
        monkeypatch.setattr(r.sdk, "order_calc_margin", lambda *a: 1e9)
    if fault == "server":
        r.account.server = "a different synthetic server"
    if fault == "login":
        r.account.login += 1
    if fault in ("expired", "inside-other-process"):
        pid, expiry, doc, digest = auth._grant
        # Fixture finally revokes the simulated grant; do not restore it after teardown.
        auth._grant = (
            pid + int(fault == "inside-other-process"),
            expiry if fault != "expired" else datetime.now(timezone.utc) - timedelta(seconds=1),
            doc, digest,
        )
    if fault == "disk":
        monkeypatch.setattr(auth.shutil, "disk_usage", lambda _: NS(free=0))
    if fault == "terminal":
        monkeypatch.setattr(
            r.sdk,
            "terminal_info",
            lambda: NS(connected=False, trade_allowed=True, tradeapi_disabled=False),
        )
    if fault == "permission":
        r.account.trade_expert = False
    res = exe.execute_signal(sample_signal, gate=r.gate)
    assert bool(r.sent) == (fault is None), res.error
    if not fault:
        assert res.success, res.error
        assert r.sent[0]["magic"] == 876
        (req,) = db.query(dm.OrderRequest)
        assert (
            req.environment == "live"
            and req.status == "placed"
            and req.mt5_ticket == 91
        )
        assert not exe.execute_signal(sample_signal, gate=r.gate).success
        assert len(r.sent) == 1


def test_lost_live_ack_blocks_replay_after_disposal(
    approved, sample_signal, monkeypatch
):
    r, db, exe = approved.rig, approved.db, approved.executor
    assert rm.risk_manager.set_kill_switch(False, reason="synthetic exercise").ok

    def lose(payload):
        r.send(payload)
        return None

    monkeypatch.setattr(r.sdk, "order_send", lose)
    result = exe.execute_signal(sample_signal, gate=r.gate)
    assert result.uncertain and len(r.sent) == 1
    auth.revoke()
    db.close()
    reopened = dm.DatabaseManager(db.database_url)
    try:
        assert reopened.query(dm.OrderRequest)[0].status == "uncertain"
        (held,) = reopened.query(dm.RiskReservation)
        assert held.status == "active" and held.environment == "live"
        assert not exe.execute_signal(sample_signal, gate=r.gate).success
        assert len(r.sent) == 1
    finally:
        reopened.close()


@pytest.mark.parametrize("permission", ["active", "expired", "revoked"])
def test_protective_hedged_positions_while_live_entry_stop_is_active(
    approved, monkeypatch, permission
):
    from test_hedge_and_readonly import exercise_hedge_tickets

    assert rm.risk_manager.is_kill_switch_active()
    if permission == "revoked":
        auth.revoke()
    elif permission == "expired":
        pid, _, doc, digest = auth._grant
        auth._grant = pid, datetime.now(timezone.utc) - timedelta(seconds=1), doc, digest
    assert auth.armed() == (permission == "active")
    exercise_hedge_tickets(approved.rig, monkeypatch)
    assert rm.risk_manager.is_kill_switch_active()


@pytest.mark.parametrize(
    "event", ["missing", "timeout", "exception", "journal", "partially-filled"]
)
def test_live_evidence_recovery(approved, sample_signal, monkeypatch, event):
    from src import entry_gate as eg
    from test_execution_lifecycle import (
        exercise_accepted_then_lost_response,
        exercise_remainder_cancel_and_delayed_deal_after_restart,
    )

    r = approved.rig
    r.db, r.executor = approved.db, approved.executor
    path = approved.db.database_url

    def reopen():
        db = dm.DatabaseManager(path)
        db.create_tables()
        db.bind_journal("LIVE", 987, "SIM-REAL", "GOLD", 876)
        for mod in (dm, oe, tm, rm, eg):
            monkeypatch.setattr(mod, "db_manager", db)
        return db

    r.reopen = reopen
    assert rm.risk_manager.set_kill_switch(False, reason="disposable inert session").ok
    if event == "partially-filled":
        exercise_remainder_cancel_and_delayed_deal_after_restart(
            r, sample_signal, monkeypatch
        )
    else:
        exercise_accepted_then_lost_response(r, sample_signal, monkeypatch, event)
    assert dm.db_manager.query(dm.OrderRequest)[0].environment == "live"
    dm.db_manager.close()


def test_quote_change_during_audit_denies_final_live_dispatch(approved, sample_signal, monkeypatch):
    r = approved.rig
    assert rm.risk_manager.set_kill_switch(False, reason="inert negative test").ok
    from src import mutation_audit
    original = mutation_audit.append_event
    before = r.sdk.symbol_info_tick
    def record(key, stage, facts):
        original(key, stage, facts)
        if stage == "intent":
            quote = before("GOLD")
            quote.ask = quote.bid + 100
            monkeypatch.setattr(r.sdk, "symbol_info_tick", lambda _: quote)
    monkeypatch.setattr(mutation_audit, "append_event", record)
    result = approved.executor.execute_signal(sample_signal, gate=r.gate)
    assert not result.success and not r.sent
    assert "spread" in result.error.lower()
