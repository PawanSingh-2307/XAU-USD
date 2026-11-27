import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock


def test_market_command_authorizes_before_sampling_and_reports_all_failures(monkeypatch):
    from src.telegram_bot import TelegramBot
    from src.market_data import market_data
    bot = TelegramBot()
    bot.chat_id = 72
    bot._authorized_users = {72}
    msg = NS(reply_text=AsyncMock())
    update = NS(message=msg, effective_user=NS(id=72, is_bot=False), effective_chat=NS(type="group", id=72))
    sample = Mock(return_value=dict(state="STALE_TICK", reasons=["STALE_TICK","INCOMPLETE_CANDLE_DATA"],
                                    candles={"m15":{"ok":False,"reason":"missing bars"}}))
    monkeypatch.setattr(market_data, "health_report", sample)
    asyncio.run(bot._cmd_market(update, None))
    sample.assert_not_called()
    update.effective_chat.type = "private"
    asyncio.run(bot._cmd_market(update, None))
    sample.assert_called_once()
    text = msg.reply_text.await_args.args[0]
    assert "STALE_TICK, INCOMPLETE_CANDLE_DATA" in text and "m15: missing bars" in text


def test_status_discloses_degraded_command_channel_and_last_gate(monkeypatch):
    from src.telegram_bot import TelegramBot
    from src.trading_controller import trading_controller
    bot = TelegramBot()
    monkeypatch.setattr(bot, "_is_authorized", lambda update:True)
    bot._poll_state = "telegram_conflict"
    monkeypatch.setattr(trading_controller,"status",lambda:NS(state="running",mode="DEMO",mt5_connected=False,kill_switch=True))
    monkeypatch.setattr(trading_controller,"entry_observation",lambda:dict(paused=True,last_gate={"reason":"Missing risk baseline"}))
    msg = NS(reply_text=AsyncMock())
    asyncio.run(bot._cmd_status(NS(message=msg), None))
    text = msg.reply_text.await_args.args[0]
    assert "Telegram polling: telegram_conflict" in text and "Missing risk baseline" in text
