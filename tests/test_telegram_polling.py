import asyncio
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from telegram.error import Conflict, NetworkError
from src import telegram_bot as mod
from src.telegram_polling import claim


def test_crashed_process_releases_token_only_lease(tmp_path):
    # Separate interpreter simulates another launcher/release.
    script = ("import sys,os;from pathlib import Path;from src.telegram_polling import claim;"
              "lease=claim(Path(sys.argv[1]),'mock-token');"
              "os._exit(2 if lease is None else 0)")
    lease = claim(tmp_path,"mock-token")
    def probe():
        return subprocess.run([sys.executable,"-c",script,str(tmp_path)]).returncode
    assert probe()==2
    other=claim(tmp_path,"different-token")
    assert other is not None
    other.close()
    lease.close()
    assert probe()==0 and probe()==0


def fake(monkeypatch, tmp_path):
    bot = mod.TelegramBot()
    bot.bot_token = "test-only-token"
    app=Mock(running=False)
    app.bot=Mock()
    app.update_queue=asyncio.Queue()
    app.initialize=AsyncMock()
    app.start=AsyncMock(side_effect=lambda:setattr(app,"running",True))
    app.stop=AsyncMock(side_effect=lambda:setattr(app,"running",False))
    app.shutdown=AsyncMock()
    builder=Mock()
    builder.token.return_value.updater.return_value.build.return_value=app
    monkeypatch.setattr(mod,'Application',SimpleNamespace(builder=lambda:builder))
    monkeypatch.setattr(mod,'config',SimpleNamespace(live_state_directory=tmp_path/'live',telegram=bot.telegram_config))
    return bot,app


def test_async_conflict_stops_and_does_not_compete(monkeypatch,tmp_path,caplog):
    async def scenario():
        bot,app=fake(monkeypatch,tmp_path)
        release=asyncio.Event()
        calls=[]
        async def poll(**kwargs):
            calls.append(kwargs["offset"])
            if len(calls)==1:
                return [SimpleNamespace(update_id=73)]
            await release.wait()
            raise Conflict("private_token_should_not_be_logged")
        app.bot.get_updates=AsyncMock(side_effect=poll)
        assert await asyncio.gather(bot.initialize(),bot.initialize())==[True,True]
        app.initialize.assert_awaited_once()
        await asyncio.sleep(0)
        assert calls==[None,74] and bot.polling_health()["healthy"]
        release.set()
        await bot._poller
        assert bot.polling_health()["state"]=="telegram_conflict" and not bot.is_running()
        assert not await bot.initialize()
        assert "private_token_should_not_be_logged" not in caplog.text
        await bot.shutdown()
        await bot.shutdown()
        app.stop.assert_awaited_once()
        app.shutdown.assert_awaited_once()
        lease=claim(tmp_path/'telegram-pollers',bot.bot_token)
        assert lease is not None
        lease.close()
    asyncio.run(scenario())


def test_no_success_or_silent_stall_is_not_healthy(monkeypatch,tmp_path):
    async def scenario():
        bot,app=fake(monkeypatch,tmp_path)
        entered=asyncio.Event()
        async def wait(**kwargs):
            entered.set()
            await asyncio.Event().wait()
        app.bot.get_updates=AsyncMock(side_effect=wait)
        assert await bot.initialize()
        await entered.wait()
        assert not bot.polling_health()["healthy"]
        bot._last_success_clock=mod.time.monotonic()-60
        bot._poll_state="polling"
        assert bot.polling_health()["state"]=="unresponsive"
        await bot.shutdown()
        assert not bot.polling_health()["healthy"]
    asyncio.run(scenario())


def test_duplicate_token_never_builds_second_client(monkeypatch,tmp_path):
    async def scenario():
        bot,app=fake(monkeypatch,tmp_path)
        lease=claim(tmp_path/'telegram-pollers',bot.bot_token)
        try:
            assert not await bot.initialize()
            assert bot.polling_health()["state"]=="duplicate_local_owner"
            app.initialize.assert_not_called()
        finally:
            lease.close()
    asyncio.run(scenario())


def test_network_failures_are_bounded_and_observable(monkeypatch,tmp_path):
    async def scenario():
        bot,app=fake(monkeypatch,tmp_path)
        app.bot.get_updates=AsyncMock(side_effect=NetworkError("test network offline"))
        delays=[]
        async def backoff(seconds):
            assert bot.polling_health()["state"]=="retrying"
            delays.append(seconds)
        monkeypatch.setattr(mod.asyncio,"sleep",backoff)
        assert await bot.initialize()
        await bot._poller
        assert delays==[2,4,8,16,32]
        assert app.bot.get_updates.await_count==6 and bot.polling_health()["state"]=="poll_failed"
        await bot.shutdown()
    asyncio.run(scenario())


def test_failed_start_releases_claim(monkeypatch,tmp_path):
    async def scenario():
        bot,app=fake(monkeypatch,tmp_path)
        app.start=AsyncMock(side_effect=RuntimeError("failure"))
        assert not await bot.initialize()
        assert not bot.polling_health()["healthy"]
        app.shutdown.assert_awaited_once()
        lease=claim(tmp_path/"telegram-pollers",bot.bot_token)
        assert lease is not None
        lease.close()
    asyncio.run(scenario())
