from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import json

import pytest
from src.mt5_time import decode, SOURCES
from src.live_session import release_digest


def raw(date):
    return datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp()


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize("date,hour", [("2026-01-05T12:00",10),("2026-07-05T12:00",9)])
def test_explicit_european_wall_profile(source,date,hour):
    stamp = decode(raw(date)*1000+123,source,{source:"Europe/Helsinki"},milliseconds=True)
    assert (stamp.hour, stamp.microsecond) == (hour,123000)
    with pytest.raises(ValueError):
        decode(stamp,source)


@pytest.mark.parametrize("date",["2026-03-29T03:30","2026-10-25T03:30"])
def test_dst_discontinuities_deny(date):
    with pytest.raises(ValueError):
        decode(raw(date),"rate",{"rate":"Europe/Helsinki"})


@pytest.mark.parametrize("name",["src/gate.py","dashboard/frontend/dist/a.js","dashboard/frontend/dist/a.css",
    "dashboard/frontend/dist/.vite/manifest.json","requirements-windows.lock","requirements.txt",
    "dashboard/frontend/package-lock.json","tools/install.ps1","run_all.py"])
def test_digest_tracks_content(tmp_path,name):
    p=tmp_path/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text("one")
    before=release_digest(tmp_path)
    p.write_text("two")
    assert before!=release_digest(tmp_path)
    before=release_digest(tmp_path)
    for name in (".env","runtime.db","agent.log"):
        (tmp_path/name).write_text("excluded")
    assert before==release_digest(tmp_path)


def test_audit_shared_across_releases(tmp_path,monkeypatch):
    from src import mutation_audit as audit
    from src.config_loader import config
    monkeypatch.setattr(type(config),"live_state_directory",property(lambda _:tmp_path/"state"/"live"))
    for release in ("one","two"):
        d=tmp_path/release
        d.mkdir()
        monkeypatch.chdir(d)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: audit.append_event(str(i), release, {}),range(12)))
    records=list(map(json.loads,audit.journal_path().read_text().splitlines()))
    assert len(records)==24 and [r["phase"] for r in records]==["one"]*12+["two"]*12
    with audit.journal_path().open("ab") as stream:
        stream.write(b"{")
    with pytest.raises(OSError,match="Torn"):
        audit.append_event("next","intent",{})


@pytest.mark.parametrize("minutes",[1,5,15,30,60,240])
def test_rates_match_live_utc_and_remain_ordered(minutes):
    zones={"rate":"Europe/Helsinki","tick":"Europe/Helsinki"}
    epoch=raw("2026-11-27T12:00")
    bars=[decode(epoch+i*minutes*60,"rate",zones) for i in range(3)]
    assert bars[0]==decode(epoch*1000,"tick",zones,milliseconds=True)
    assert [(b-a).total_seconds() for a,b in zip(bars,bars[1:])]==[minutes*60]*2


@pytest.mark.parametrize("age,expected",[(59,True),(61,False),(-1,False)])
def test_quote_age_never_accepts_future_or_longer_override(age,expected):
    from datetime import timedelta
    from src.mt5_connector import MT5Connector
    c=MT5Connector()
    assert c.validate_tick(dict(bid=1,ask=2,time=datetime.now(timezone.utc)-timedelta(seconds=age)),120) is expected
    assert not c.validate_tick(dict(bid=1,ask=2))


def test_probe_settings_nonoverriding_from_root(tmp_path,monkeypatch):
    from tools.mt5_readonly import environment
    for key in ("LOGIN","SERVER","PATH"):
        monkeypatch.delenv("DEMO_MT5_"+key,raising=False)
    with pytest.raises(ValueError,match="Missing DEMO_MT5_"):
        environment(tmp_path)
    (tmp_path/".env").write_text("DEMO_MT5_LOGIN=42\nDEMO_MT5_SERVER=file\nDEMO_MT5_PATH=test\n")
    monkeypatch.setenv("DEMO_MT5_SERVER","process")
    assert environment(tmp_path)==(42,"process","test")


@pytest.mark.parametrize("fail",[1,2,None])
def test_independent_attachments_shutdown_on_failure(monkeypatch,fail):
    from tools import mt5_readonly as tool
    from unittest.mock import Mock
    sdk=Mock()
    sdk.initialize.side_effect=[i!=fail for i in (1,2)]
    monkeypatch.setattr(tool,"probe",lambda *a,**kw:{"ok":True})
    if fail:
        with pytest.raises(RuntimeError,match="attach"):
            tool.attachments(sdk,42,"test","test","GOLD",60,{})
    else:
        assert len(tool.attachments(sdk,42,"test","test","GOLD",60,{}))==2
    assert sdk.shutdown.call_count==sdk.initialize.call_count==(fail or 2)
    sdk.order_send.assert_not_called()


@pytest.mark.parametrize("state",["fresh","stale","future","missing"])
def test_calendar_file_clock(tmp_path,state):
    from datetime import timedelta
    from src.news_filter import NewsFilter
    import os,time
    n=NewsFilter()
    n.calendar_path=tmp_path/"calendar.json"
    if state=="missing":
        with pytest.raises(FileNotFoundError):
            n._load_calendar_file()
        return
    event=dict(timestamp=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
               currency="USD",impact="high",event="synthetic")
    n.calendar_path.write_text(json.dumps({"events":[event]}))
    epoch=int(time.time())+{"fresh":-10,"stale":-int(n.max_file_age.total_seconds())-10,"future":10}[state]
    os.utime(n.calendar_path,(epoch,epoch))
    if state=="fresh":
        assert n._load_calendar_file()
    else:
        with pytest.raises(ValueError,match="modification"):
            n._load_calendar_file()


def test_journal_omits_sensitive_input(tmp_path,monkeypatch):
    from src import mutation_audit as audit
    path=tmp_path/"journal.jsonl"
    monkeypatch.setattr(audit,"AUDIT_PATH",path)
    audit.append_event("sample","intent",{"password":"secret-one","request":{"order":12,"comment":"secret-two"}})
    assert "secret" not in path.read_text()
    assert json.loads(path.read_text())["request"]=={"order":12}
