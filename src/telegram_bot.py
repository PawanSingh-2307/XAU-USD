"""Telegram bot for notifications and remote control."""
import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, Callable, List
from dataclasses import dataclass
from enum import Enum

from telegram import Update, Bot
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes, MessageHandler, filters
)
from telegram.error import TelegramError, Conflict, InvalidToken, Forbidden, RetryAfter, NetworkError
from src.telegram_polling import claim

from src.config_loader import config
from src.mt5_connector import mt5_connector
from src.database_manager import db_manager, AccountSnapshot, ClosedTrade, OpenPosition
from src.risk_manager import risk_manager
from src import logger as app_logger
from src.logger import get_logger

logger = get_logger(__name__)


class BotState(Enum):
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    EMERGENCY = "emergency"


class TelegramBot:
    """Telegram bot for notifications and control."""

    def __init__(self):
        self.telegram_config = config.telegram
        self.bot_token = self.telegram_config.bot_token
        self.chat_id = self.telegram_config.chat_id
        self.parse_mode = self.telegram_config.parse_mode

        self._application: Optional[Application] = None
        self._bot: Optional[Bot] = None
        self._state = BotState.STOPPED
        self._authorized_users = {self.chat_id}
        self._command_handlers: Dict[str, Callable] = {}

        self._lifecycle = asyncio.Lock()
        self._lease = self._poller = None
        self._initialized = False
        self._poll_state = "stopped" if self.bot_token else "disabled"
        self._last_success = self._last_success_clock = None

    def polling_health(self):
        state = self._poll_state
        if state == "polling" and (not self._poller or self._poller.done()
                or time.monotonic() - self._last_success_clock > 45):
            state = "unresponsive"
        return {"state": state, "healthy": state == "polling",
                "last_success_utc": self._last_success}

    async def initialize(self):
        """Start the update consumer once. Initializing is not proof of a successful poll."""
        async with self._lifecycle:
            if self._application:
                return self._poller is not None and not self._poller.done()
            if not self.bot_token:
                self._poll_state = "disabled"
                return False
            try:
                self._lease = claim(config.live_state_directory.parent / "telegram-pollers", self.bot_token)
                if self._lease is None:
                    self._poll_state = "duplicate_local_owner"
                    logger.error("Telegram polling blocked: another local process owns this bot token.")
                    return False
                self._last_success = self._last_success_clock = None
                self._poll_state = "starting"
                self._application = Application.builder().token(self.bot_token).updater(None).build()
                self._bot = self._application.bot
                self._register_handlers()
                await self._application.initialize()
                self._initialized = True
                await self._application.start()
                if app_logger.telegram_handler:
                    app_logger.telegram_handler.set_bot(self._bot)
                self._poller = asyncio.create_task(self._poll(), name="telegram-command-poll")
                return True
            except BaseException as exc:
                self._poll_state = "initialization_failed"
                await self._dispose()
                if not isinstance(exc, Exception):
                    raise
                logger.error("Telegram polling initialization failed (%s)", type(exc).__name__)
                return False

    async def _poll(self):
        offset = None
        failures = 0
        try:
            while True:
                try:
                    updates = await self._bot.get_updates(offset=offset, timeout=10, read_timeout=5)
                    for update in updates:
                        await self._application.update_queue.put(update)
                        offset = update.update_id + 1
                    self._last_success_clock = time.monotonic()
                    self._last_success = datetime.now(timezone.utc).isoformat()
                    self._poll_state = "polling"
                    self._state = BotState.RUNNING
                    failures = 0
                except Conflict:
                    self._poll_state = "telegram_conflict"
                    logger.error("Telegram getUpdates conflict: stop the other poller or review the configured webhook. Command polling stopped; no automatic takeover.")
                    return
                except (InvalidToken, Forbidden):
                    self._poll_state = "access_refused"
                    logger.error("Telegram refused access; command polling stopped.")
                    return
                except (NetworkError, RetryAfter) as exc:
                    failures += 1
                    self._poll_state = "retrying"
                    self._state = BotState.STOPPED
                    if failures >= 6:
                        self._poll_state = "poll_failed"
                        logger.error("Telegram polling stopped after six consecutive failures.")
                        return
                    delay = min(60, 2 ** failures)
                    if isinstance(exc, RetryAfter):
                        cooldown = exc.retry_after
                        delay = max(delay, cooldown.total_seconds() if isinstance(cooldown, timedelta) else cooldown)
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._poll_state = "poll_failed"
            logger.error("Telegram polling stopped (%s)", type(exc).__name__)
        finally:
            self._state = BotState.STOPPED

    def _register_handlers(self):
        """Register read-only commands and the single emergency trigger."""
        self._application.add_handler(CommandHandler("start", self._cmd_start))
        self._application.add_handler(CommandHandler("status", self._cmd_status))
        self._application.add_handler(CommandHandler("balance", self._cmd_balance))
        self._application.add_handler(CommandHandler("positions", self._cmd_positions))
        self._application.add_handler(CommandHandler("history", self._cmd_history))
        self._application.add_handler(CommandHandler("performance", self._cmd_performance))
        self._application.add_handler(CommandHandler("market", self._cmd_market))
        self._application.add_handler(CommandHandler("risk", self._cmd_risk))
        self._application.add_handler(CommandHandler("kill", self._cmd_kill))
        self._application.add_handler(CommandHandler("help", self._cmd_help))

    def _is_authorized(self, update: Update) -> bool:
        """Check if user is authorized."""
        user = getattr(update, "effective_user", None)
        chat = getattr(update, "effective_chat", None)
        return bool(user and chat and chat.type == "private" and chat.id == self.chat_id
                    and user.id in self._authorized_users and not user.is_bot)

    async def _send_message(self, text: str, parse_mode: str = "HTML", reply_markup=None):
        """Send message to authorized chat."""
        if self._bot is None:
            logger.debug("Telegram notification unavailable")
            return
        try:
            await self._bot.send_message(
                chat_id=self.chat_id,
                text=app_logger.RedactingFormatter.scrub(text) + datetime.now(timezone.utc).strftime("\n%Y-%m-%d %H:%M:%S UTC"),
                parse_mode=parse_mode,
                reply_markup=reply_markup
            )
        except TelegramError as e:
            logger.error(f"Failed to send Telegram message: {e}")

    # --- Command Handlers ---

    async def _cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        from src.trading_controller import trading_controller
        status = trading_controller.status()
        emoji = {
            "running": "🟢", "paused": "🟡",
            "stopped": "🔴", "emergency": "🚨",
        }.get(status.state, "❔")

        await update.message.reply_text(
            f"{emoji} <b>XAU/USD SMC Trading Bot</b>\n\n"
            f"Agent state: <b>{status.state.upper()}</b>\n"
            f"Mode: {status.mode}\n"
            f"Kill switch: {'ACTIVE' if status.kill_switch else 'inactive'}\n\n"
            f"Use /help for available commands.",
            parse_mode="HTML",
        )

    async def _cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        from src.trading_controller import trading_controller
        controller = trading_controller.status()
        observation = trading_controller.entry_observation()
        gate = observation.get("last_gate") or {}
        polling = self.polling_health()
        account = mt5_connector.get_account_info() if controller.mt5_connected else None
        lines = [
            f"System status · {datetime.now(timezone.utc).isoformat()} UTC",
            f"Agent: {controller.state} · Mode: {controller.mode}",
            f"MT5 connected: {controller.mt5_connected}",
            f"Kill switch: {'active' if controller.kill_switch else 'inactive'}",
            f"Entries paused: {observation.get('paused')}",
            f"Last entry check: {gate.get('reason') or 'unavailable'}",
            f"Telegram polling: {polling['state']} · Last response UTC: {polling['last_success_utc'] or 'none'}",
        ]
        if account:
            lines.extend([f"Server: {account.server} · Account type: {account.trade_mode}",
                          f"Balance: {account.balance:,.2f} {account.currency}",
                          f"Equity: {account.equity:,.2f} {account.currency}",
                          f"Free margin: {account.free_margin:,.2f} {account.currency}"])
        await update.message.reply_text(app_logger.RedactingFormatter.scrub("\n".join(lines))[:4000])

    async def _cmd_market(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Read the same quote and candle observations as the entry gate."""
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return
        from src.market_data import market_data
        report = market_data.health_report()
        lines = [
            f"Market data · {report.get('checked_at_utc')} UTC",
            f"Symbol: {report.get('symbol') or 'unknown'} · State: {report['state']}",
            f"Bid: {report.get('bid')} · Ask: {report.get('ask')} · Spread: {report.get('spread')}",
            f"Tick UTC: {report.get('tick_utc')} · Age (seconds): {report.get('age_seconds')}",
            "Failed checks: " + (", ".join(report['reasons']) or "none"),
        ]
        lines.extend(f"{tf}: {facts['reason']}" for tf, facts in report["candles"].items() if not facts["ok"])
        await update.message.reply_text(app_logger.RedactingFormatter.scrub("\n".join(lines))[:4000])

    async def _cmd_balance(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        account = mt5_connector.get_account_info()
        if not account:
            await update.message.reply_text("❌ Account not connected")
            return

        text = f"💰 <b>Account Balance</b>\n\n"
        text += f"Currency: {account.currency}\n"
        text += f"Leverage: 1:{account.leverage}\n\n"
        text += f"Balance: <b>${account.balance:,.2f}</b>\n"
        text += f"Equity: <b>${account.equity:,.2f}</b>\n"
        text += f"Margin: ${account.margin:,.2f}\n"
        text += f"Free Margin: ${account.free_margin:,.2f}\n"
        text += f"Margin Level: {account.margin_level:.2f}%\n\n"

        # Daily P/L
        today_start = risk_manager._get_risk_day_start_utc()
        if today_start is None:
            raise RuntimeError("Broker-day boundary unavailable.")

        env = config.trading.mode.lower()

        with db_manager.get_session() as session:
            trades = session.query(ClosedTrade).filter(
                ClosedTrade.environment == env,
                ClosedTrade.time_close >= today_start,
                ClosedTrade.time_close < today_start + timedelta(days=1)
            ).all()

        daily_pl = sum(t.net_profit for t in trades)
        text += f"Daily P/L: <b>${daily_pl:+,.2f}</b>\n"

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_positions(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        positions = mt5_connector.get_positions()

        if positions is None:
            await update.message.reply_text("Broker positions unavailable.")
            return
        if not positions:
            await update.message.reply_text("📭 No open positions")
            return

        text = f"📈 <b>Open Positions ({len(positions)})</b>\n\n"

        for pos in positions:
            direction_emoji = "🟢" if pos["type"] == "BUY" else "🔴"
            pnl_emoji = "🟢" if pos["profit"] >= 0 else "🔴"

            text += f"{direction_emoji} <b>{pos['type']}</b> {pos['symbol']}\n"
            text += f"  Ticket: <code>{pos['ticket']}</code>\n"
            text += f"  Volume: {pos['volume']} lots\n"
            text += f"  Entry: {pos['price_open']:.5f}\n"
            text += f"  Current: {pos['price_current']:.5f}\n"
            text += f"  SL: {pos['sl']:.5f}\n"
            text += f"  TP: {pos['tp']:.5f}\n"
            text += f"  {pnl_emoji} P/L: ${pos['profit']:+,.2f}\n"
            text += f"  Swap: ${pos['swap']:+,.2f}\n"
            text += f"  Opened: {pos['time_open'].strftime('%Y-%m-%d %H:%M UTC')}\n\n"

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_history(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        env = config.trading.mode.lower()

        with db_manager.get_session() as session:
            trades = session.query(ClosedTrade).filter(
                ClosedTrade.environment == env
            ).order_by(ClosedTrade.time_close.desc()).limit(10).all()

        if not trades:
            await update.message.reply_text("📭 No trade history")
            return

        text = f"📜 <b>Recent Trades (Last 10)</b>\n\n"

        for trade in trades:
            direction_emoji = "🟢" if trade.direction == "BUY" else "🔴"
            pnl_emoji = "🟢" if trade.net_profit >= 0 else "🔴"

            text += f"{direction_emoji} <b>{trade.direction}</b> {trade.symbol}\n"
            text += f"  Ticket: <code>{trade.ticket}</code>\n"
            text += f"  Entry: {trade.price_open:.5f} → Exit: {trade.price_close:.5f}\n"
            text += f"  Volume: {trade.volume} lots\n"
            text += f"  {pnl_emoji} Net P/L: ${trade.net_profit:+,.2f}\n"
            text += f"  R-Multiple: {trade.realized_r:+.2f}R\n"
            text += f"  Strategy: {trade.strategy}\n"
            text += f"  Exit: {trade.exit_reason}\n"
            text += f"  Closed: {trade.time_close.strftime('%Y-%m-%d %H:%M UTC')}\n\n"

        await update.message.reply_text(text, parse_mode="HTML")

    async def _cmd_performance(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        env = config.trading.mode.lower()

        with db_manager.get_session() as session:
            trades = session.query(ClosedTrade).filter(
                ClosedTrade.environment == env
            ).all()

        if not trades:
            await update.message.reply_text("📭 No trades for performance calculation")
            return

        total = len(trades)
        winners = [t for t in trades if t.net_profit > 0]
        losers = [t for t in trades if t.net_profit < 0]

        win_rate = len(winners) / total * 100 if total > 0 else 0
        gross_profit = sum(t.net_profit for t in winners)
        gross_loss = abs(sum(t.net_profit for t in losers))
        net_profit = sum(t.net_profit for t in trades)
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')

        avg_win = gross_profit / len(winners) if winners else 0
        avg_loss = gross_loss / len(losers) if losers else 0
        expectancy = (win_rate / 100 * avg_win) - ((100 - win_rate) / 100 * avg_loss)

        text = f"📊 <b>Performance Statistics</b>\n\n"
        text += f"Total Trades: {total}\n"
        text += f"Winning: {len(winners)} | Losing: {len(losers)}\n"
        text += f"Win Rate: <b>{win_rate:.1f}%</b>\n"
        text += f"Profit Factor: <b>{profit_factor:.2f}</b>\n"
        text += f"Net Profit: <b>${net_profit:+,.2f}</b>\n"
        text += f"Gross Profit: ${gross_profit:,.2f}\n"
        text += f"Gross Loss: ${gross_loss:,.2f}\n"
        text += f"Avg Win: ${avg_win:,.2f}\n"
        text += f"Avg Loss: ${avg_loss:,.2f}\n"
        text += f"Expectancy: ${expectancy:,.2f}\n"

        await update.message.reply_text(text, parse_mode="HTML")
        
    async def _cmd_risk(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return
        from src.trading_controller import trading_controller
        observation = trading_controller.entry_observation()
        gate = observation.get("last_gate") or {}
        # Reading a status must not reserve risk or create an execution token.
        kill = risk_manager.get_kill_switch_state_strict()
        await update.message.reply_text(
            f"UTC {datetime.now(timezone.utc).isoformat()}\n"
            f"Kill switch: { {True: 'active', False: 'inactive'}.get(kill, 'unknown') }\n"
            f"Entries paused: {observation.get('paused')}\n"
            f"Last gate observation: {gate.get('reason') or 'unavailable'}"
        )

    async def _cmd_kill(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE,
    ):
        """Emergency: activate the durable kill switch.

        This is the ONLY state-changing Telegram command. It writes to
        the database, requires no live agent, blocks all new entries,
        and never closes positions.
        """
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        from src.risk_manager import risk_manager
        try:
            write = risk_manager.set_kill_switch(
                True, reason="Telegram /kill",
            )
        except Exception as exc:
            logger.exception("Telegram /kill failed.")
            await update.message.reply_text(
                "❌ Kill switch write failed.\n\n"
                "No action taken. Use the dashboard or host terminal.",
            )
            return

        try:
            active = risk_manager.is_kill_switch_active()
        except Exception:
            active = None

        if active is True and write.ok and write.active:
            await update.message.reply_text(
                "🚨 <b>KILL SWITCH ACTIVE</b>\n\n"
                "• New entries blocked\n"
                "• Open positions remain open\n"
                "• Clear from dashboard or DB",
                parse_mode="HTML",
            )
        else:
            await update.message.reply_text(
                "⚠️ Kill-switch write reported success, but read-back "
                "was inconclusive. Verify in dashboard.",
            )

    async def _cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self._is_authorized(update):
            await update.message.reply_text("❌ Unauthorized")
            return

        text = (
            "📖 <b>Available Commands</b>\n\n"
            "<b>Read-only</b>\n"
            "/start - Bot status overview\n"
            "/status - Detailed system status\n"
            "/balance - Account balance & equity\n"
            "/positions - Open positions\n"
            "/history - Recent trade history\n"
            "/performance - Performance statistics\n"
            "/market - Quote health and completed-candle blockers\n"
            "/risk - Kill switch and last entry gate observation\n"
            "/help - This help message\n\n"
            "<b>Emergency</b>\n"
            "/kill - Activate the durable kill switch. Blocks new "
            "entries. Does <b>not</b> close open positions. Clear via "
            "dashboard or DB.\n\n"
            "<i>All other control (pause, resume, close, shutdown) is "
            "performed on the agent host or via the local dashboard.</i>"
        )
        await update.message.reply_text(text, parse_mode="HTML")


    async def notify(self, title: str, message: str, emoji: str = "ℹ️"):
        """Send a notification."""
        text = f"{emoji} <b>{title}</b>\n\n{message}"
        await self._send_message(text)

    async def notify_startup(self):
        await self.notify("Bot Started", "XAU/USD SMC Trading Bot has started successfully.", "🚀")

    async def notify_mt5_connected(self):
        await self.notify("MT5 Connected", "Successfully connected to XM MetaTrader 5.", "🔗")

    async def notify_demo_verified(self):
        await self.notify("Demo Account Verified", "Account verified as DEMO. Entry permission is evaluated separately.", "✅")

    async def notify_shutdown(self):
        await self.notify("Bot Shutdown", "XAU/USD SMC Trading Bot has been shut down.", "🛑")

    async def notify_new_trade(self, signal, result):
        broker = result.order_result
        status = "Pending order accepted" if result.pending else "Market order acknowledged"
        observed = "No fill reported" if result.pending else (
            f"Broker price: {broker.price}; broker volume: {broker.volume}"
            if broker.price is not None and broker.volume is not None else "Fill details require reconciliation")
        text = (f"<b>{status}</b>\n{signal.direction.value} {signal.symbol} · {signal.strategy.value}\n"
                f"Planned entry: {signal.entry_price:.5f}  SL: {signal.sl_price:.5f}  TP: {signal.tp_price:.5f}\n"
                f"Requested lots: {result.position_size.lot_size}\n{observed}\n"
                f"Modeled stop risk: {result.position_size.risk_amount:.2f} in account currency\n"
                f"Order ticket: <code>{broker.ticket}</code>")
        await self._send_message(text)

    async def notify_sl_hit(self, ticket: int, direction: str, price: float, pnl: float):
        emoji = "🔴"
        text = (
            f"{emoji} <b>Stop Loss Hit</b>\n\n"
            f"Ticket: <code>{ticket}</code>\n"
            f"Direction: {direction}\n"
            f"Exit Price: {price:.5f}\n"
            f"P/L: ${pnl:+,.2f}"
        )
        await self._send_message(text)

    async def notify_tp_hit(self, ticket: int, direction: str, price: float, pnl: float):
        text = (
            f"🟢 <b>Take Profit Hit</b>\n\n"
            f"Ticket: <code>{ticket}</code>\n"
            f"Direction: {direction}\n"
            f"Exit Price: {price:.5f}\n"
            f"P/L: ${pnl:+,.2f}"
        )
        await self._send_message(text)

    async def notify_break_even(self, ticket: int, new_sl: float):
        text = (
            f"🔵 <b>Break-Even Activated</b>\n\n"
            f"Ticket: <code>{ticket}</code>\n"
            f"New SL: {new_sl:.5f}"
        )
        await self._send_message(text)

    async def notify_trailing_stop(self, ticket: int, new_sl: float, r_multiple: float):
        text = (
            f"🔵 <b>Trailing Stop Updated</b>\n\n"
            f"Ticket: <code>{ticket}</code>\n"
            f"New SL: {new_sl:.5f}\n"
            f"Current R: {r_multiple:.2f}"
        )
        await self._send_message(text)

    async def notify_partial_tp(self, ticket: int, volume: float, r_multiple: float, pnl: float):
        text = (
            f"🟢 <b>Partial Take Profit</b>\n\n"
            f"Ticket: <code>{ticket}</code>\n"
            f"Volume Closed: {volume} lots\n"
            f"R-Multiple: {r_multiple:.2f}\n"
            f"P/L: ${pnl:+,.2f}"
        )
        await self._send_message(text)

    async def notify_order_rejected(self, signal, reason: str):
        text = (
            f"❌ <b>Order Rejected</b>\n\n"
            f"Direction: {signal.direction.value}\n"
            f"Reason: {reason}"
        )
        await self._send_message(text)

    async def notify_connection_lost(self):
        await self.notify("MT5 Connection Lost", "Lost connection to MetaTrader 5. Attempting reconnection...", "⚠️")

    async def notify_reconnected(self):
        await self.notify("MT5 Reconnected", "Successfully reconnected to MetaTrader 5.", "✅")

    async def notify_daily_report(self):
        """Send daily P/L report."""
        account = mt5_connector.get_account_info()
        if not account:
            return

        today_start = risk_manager._get_risk_day_start_utc()
        if today_start is None:
            raise RuntimeError("Broker-day boundary unavailable.")

        env = config.trading.mode.lower()

        with db_manager.get_session() as session:
            trades = session.query(ClosedTrade).filter(
                ClosedTrade.environment == env,
                ClosedTrade.time_close >= today_start,
                ClosedTrade.time_close < today_start + timedelta(days=1)
            ).all()

        if not trades:
            return

        total_pl = sum(t.net_profit for t in trades)
        winners = [t for t in trades if t.net_profit > 0]
        losers = [t for t in trades if t.net_profit < 0]

        text = (
            f"📊 <b>Daily Report</b>\n\n"
            f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}\n"
            f"Trades: {len(trades)} (W: {len(winners)} | L: {len(losers)})\n"
            f"Net P/L: <b>${total_pl:+,.2f}</b>\n"
            f"Balance: ${account.balance:,.2f}\n"
            f"Equity: ${account.equity:,.2f}"
        )
        await self._send_message(text)

    async def notify_risk_limit(self, limit_type: str, details: str):
        text = (
            f"⚠️ <b>Risk Limit Reached</b>\n\n"
            f"Type: {limit_type}\n"
            f"Details: {details}\n"
            f"New trades paused."
        )
        await self._send_message(text)

    async def notify_emergency_shutdown(self, reason: str):
        text = (
            f"🚨 <b>EMERGENCY SHUTDOWN</b>\n\n"
            f"Reason: {reason}\n"
            f"All trading stopped."
        )
        await self._send_message(text)

    async def notify_error(self, error: str):
        text = f"❌ <b>Error</b>\n\n{error}"
        await self._send_message(text)

    def get_state(self) -> BotState:
        return self._state

    def is_running(self) -> bool:
        return self.polling_health()["healthy"]

    def is_paused(self) -> bool:
        return self._state == BotState.PAUSED

    async def _dispose(self):
        # Stop acquisition before draining queued updates. Retain the lease until
        # cleanup completes; conflicts never trigger an automatic restart.
        if self._poller:
            self._poller.cancel()
            await asyncio.gather(self._poller, return_exceptions=True)
            self._poller = None
        app = self._application
        if app:
            if app.running:
                await app.stop()
            if self._initialized:
                await app.shutdown()
            self._initialized = False
            if app_logger.telegram_handler:
                app_logger.telegram_handler.set_bot(None)
        self._application = self._bot = None
        if self._lease is not None:
            self._lease.close()
            self._lease = None
        self._state = BotState.STOPPED

    async def shutdown(self):
        async with self._lifecycle:
            self._poll_state = "stopping"
            await self._dispose()
            self._poll_state = "stopped" if self.bot_token else "disabled"


telegram_bot = TelegramBot()
