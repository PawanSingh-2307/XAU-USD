"""MT5 Connector for XM MetaTrader 5 integration."""

import os
import math
import threading
from uuid import uuid4
import hashlib
from src.broker_grid import floor_volume, snap_price
from src.quote_health import snapshot, tick_stamp, raw_fields
from src.mt5_time import decode, query_time, record_time
from src import mutation_audit, live_session
import time
from decimal import Decimal, ROUND_DOWN
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
from dataclasses import dataclass
from enum import Enum


from src.config_loader import config, LIVE_CONFIRMATION_PHRASE
# Historical processes never load the native trading SDK or account credentials.
if config.trading.mode == "BACKTEST":
    mt5 = None
else:
    import MetaTrader5 as mt5
from src.logger import get_logger

logger = get_logger(__name__)


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    AUTHENTICATED = "authenticated"
    ERROR = "error"


@dataclass
class AccountInfo:
    login: int
    server: str
    name: str
    company: str
    currency: str
    balance: float
    equity: float
    margin: float
    free_margin: float
    margin_level: float
    leverage: int
    trade_mode: str
    trade_allowed: bool
    trade_expert: bool
    margin_mode: str
    is_demo: bool


@dataclass
class SymbolInfo:
    name: str
    bid: float
    ask: float
    spread: float
    point: float
    digits: int
    trade_mode: int
    volume_min: float
    volume_max: float
    volume_step: float
    contract_size: float
    tick_value: float
    tick_size: float
    swap_long: float
    swap_short: float
    margin_initial: float
    margin_maintenance: float
    session_deals: int
    session_buy_orders: int
    session_sell_orders: int
    volume_limit: float


@dataclass
class OrderResult:
    success: bool
    ticket: Optional[int] = None
    order_id: Optional[int] = None
    volume: Optional[float] = None
    price: Optional[float] = None
    error_code: Optional[int] = None
    error_message: Optional[str] = None
    retcode: Optional[int] = None
    comment: Optional[str] = None
    deal_id: Optional[int] = None
    uncertain: bool = False


class MT5Connector:
    """Manages MT5 connection and trading operations."""

    _protection_lock = threading.Lock()

    # FIX C-02: retcodes that mean the broker's outcome is not known.
    # A None result from order_send() is also uncertain.
    _UNCERTAIN_RETCODES = frozenset({
        mt5.TRADE_RETCODE_ERROR,        # 10011
        mt5.TRADE_RETCODE_TIMEOUT,      # 10012
        mt5.TRADE_RETCODE_CONNECTION,   # 10031
    }) if mt5 is not None else frozenset()

    _DEFINITE_REJECTIONS = frozenset({
            mt5.TRADE_RETCODE_INVALID, mt5.TRADE_RETCODE_INVALID_VOLUME,
            mt5.TRADE_RETCODE_INVALID_PRICE, mt5.TRADE_RETCODE_INVALID_STOPS,
            mt5.TRADE_RETCODE_MARKET_CLOSED, mt5.TRADE_RETCODE_NO_MONEY,
            mt5.TRADE_RETCODE_PRICE_CHANGED, mt5.TRADE_RETCODE_REQUOTE,
    }) if mt5 is not None else frozenset()

    def __init__(self):
        self.mt5_config = None if config.trading.mode == "BACKTEST" else config.mt5
        self.trading_config = config.trading

        self.state = ConnectionState.DISCONNECTED
        self._account_info: Optional[AccountInfo] = None
        self._symbol_info: Optional[SymbolInfo] = None
        self._last_good_quote = None
        self._last_received_tick = self._last_processed_tick = None
        self._symbol_name: Optional[str] = None
        self._last_error: Optional[str] = None
        self._reconnect_attempts = 0
        self._initialized = False
    # ---------------------------------------------------------
    # Connection
    # ---------------------------------------------------------

    def initialize(self) -> bool:
        """Initialize MT5, ensure the configured account is active, verify."""

        logger.info("Initializing MT5 connection...")

        if config.trading.mode != "DEMO" and not (config.trading.mode == "LIVE" and live_session.armed()):
            self._last_error = "Only DEMO terminal connections are supported."
            return False

        terminal_path = self.mt5_config.path

        if not terminal_path or not os.path.exists(terminal_path):
            return self._connection_failure(
                f"MT5 terminal not found: {terminal_path!r}"
            )

        if self._initialized:
            try:
                mt5.shutdown()
            except Exception:
                logger.exception("Prior MT5 shutdown raised.")
            self._initialized = False

    # Step 1: attach to the terminal WITHOUT credentials. This is the
    # pre-existing successful path when the user has already logged
    # into the terminal manually.
        if not mt5.initialize(
            path=terminal_path,
            timeout=self.mt5_config.timeout,
        ):
            return self._connection_failure(
                f"MT5 initialization failed: {mt5.last_error()}"
            )

        self._initialized = True
        self.state = ConnectionState.CONNECTING

        expected_login = int(self.mt5_config.login)
        expected_server = str(self.mt5_config.server)

        account = mt5.account_info()

        attached_ok = (
            account is not None
            and int(account.login) == expected_login
            and str(account.server) == expected_server
        )

        if not attached_ok:
            return self._connection_failure(
                "Configured account is not attached. Stop and reconcile the previous account "
                "before an operator selects the intended terminal account."
            )

        if not self._verify_account_identity(account):
            return False

        if not self.verify_connection():
            error = self._last_error or "MT5 verification failed"
            return self._connection_failure(error)

        self.state = ConnectionState.AUTHENTICATED
        self._reconnect_attempts = 0
        self._last_error = None

        logger.info(
            "MT5 authenticated | server=%s | symbol=%s",
            account.server,
            self._symbol_name,
        )

        return True

    def _verify_account_identity(self, account) -> bool:
        """FIX #4 / #5: enforce DEMO<->demo and LIVE<->real at connect."""
        expected_login = int(self.mt5_config.login)
        expected_server = str(self.mt5_config.server)

        if int(account.login) != expected_login:
            return self._connection_failure(
                "Connected login does not match configured login"
            )

        if str(account.server) != expected_server:
            return self._connection_failure(
                f"Connected server {account.server!r} does not match "
                f"configured server {expected_server!r}"
            )

        mode = config.trading.mode.upper()
        is_demo = account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO

        if mode == "DEMO" and not is_demo:
            return self._connection_failure(
                "Trading mode DEMO but connected account is REAL."
            )

        if mode == "LIVE" and account.trade_mode != mt5.ACCOUNT_TRADE_MODE_REAL:
            return self._connection_failure(
                "Trading mode LIVE but connected account is DEMO."
            )

        return True

    def _connection_failure(self, message: str) -> bool:
        self._last_error = message
        self.state = ConnectionState.ERROR

        logger.error(message)

        try:
            mt5.shutdown()
        except Exception:
            logger.exception("MT5 shutdown during failure handling raised.")

        self._initialized = False
        self._account_info = None
        self._last_good_quote = None
        self._last_received_tick = self._last_processed_tick = None
        self._symbol_info = None
        self._symbol_name = None

        return False

    def login(self) -> bool:
        """Compatibility check; never switch an attached broker account."""
        if not self._initialized or config.trading.mode != "DEMO":
            return False
        account = mt5.account_info()
        return bool(account and self._verify_account_identity(account) and self.verify_connection())

    def verify_connection(self) -> bool:
        """Verify account, permissions, and trading symbol."""

        if not self._initialized:
            self._last_error = "MT5 is not initialized"
            return False

        if mt5.terminal_info() is None:
            self._last_error = f"Terminal unavailable: {mt5.last_error()}"
            return False

        if not self.update_account_info():
            self._last_error = "Could not retrieve account information"
            return False

        account = self._account_info

        logger.info(
             "Server=%s | Currency=%s | "
            "Balance=%.2f | Equity=%.2f | Demo=%s | Trading=%s",
            account.server,
            account.currency,
            account.balance,
            account.equity,
            account.is_demo,
            account.trade_allowed,
        )

        # FIX #4: DEMO<->demo and LIVE<->real in every mode.
        if not self._verify_account_identity(mt5.account_info()):
            return False

        if config.safety.demo_only and not account.is_demo:
            self._last_error = (
                "Real account detected. Demo-only safety is enabled."
            )
            logger.critical(self._last_error)
            return False

        # FIX #6: trade permissions are always required, not only in DEMO.
        if not account.trade_allowed:
            self._last_error = "Trading is disabled on this account"
            logger.critical(self._last_error)
            return False

        if not account.trade_expert:
            self._last_error = "Expert Advisor trading is disabled"
            logger.critical(self._last_error)
            return False

        if not self.identify_symbol():
            return False

        if not self.verify_symbol():
            return False

        self.state = ConnectionState.AUTHENTICATED
        return True

    # ---------------------------------------------------------
    # Account information
    # ---------------------------------------------------------

    def _trade_mode_to_str(self, mode: int) -> str:
        modes = {
            mt5.ACCOUNT_TRADE_MODE_DEMO: "DEMO",
            mt5.ACCOUNT_TRADE_MODE_CONTEST: "CONTEST",
            mt5.ACCOUNT_TRADE_MODE_REAL: "REAL",
        }
        return modes.get(mode, "UNKNOWN")

    def _margin_mode_to_str(self, mode: int) -> str:
        modes = {
            mt5.ACCOUNT_MARGIN_MODE_RETAIL_NETTING: "RETAIL_NETTING",
            mt5.ACCOUNT_MARGIN_MODE_EXCHANGE: "EXCHANGE",
            mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING: "RETAIL_HEDGING",
        }
        return modes.get(mode, "UNKNOWN")

    def update_account_info(self) -> bool:
        """Refresh account data directly from MT5."""

        if not self._initialized:
            return False

        account = mt5.account_info()

        if account is None:
            self._last_error = (
                f"Account information unavailable: {mt5.last_error()}"
            )
            return False

        self._account_info = AccountInfo(
            login=account.login,
            server=account.server,
            name=account.name,
            company=account.company,
            currency=account.currency,
            balance=account.balance,
            equity=account.equity,
            margin=account.margin,
            free_margin=account.margin_free,
            margin_level=account.margin_level,
            leverage=account.leverage,
            trade_mode=self._trade_mode_to_str(account.trade_mode),
            trade_allowed=account.trade_allowed,
            trade_expert=account.trade_expert,
            margin_mode=self._margin_mode_to_str(account.margin_mode),
            is_demo=account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO,
        )

        return True

    def get_account_info(self) -> Optional[AccountInfo]:
        return self._account_info

    # ---------------------------------------------------------
    # Symbol discovery and specifications
    # ---------------------------------------------------------

    @staticmethod
    def _normalize_symbol_name(name: str) -> str:
        return (
            name.upper()
            .replace("/", "")
            .replace("_", "")
            .replace(".", "")
        )

    def identify_symbol(self) -> bool:
        """Identify a gold symbol without selecting unrelated instruments."""

        logger.info("Identifying XAU/USD symbol...")

        symbols = mt5.symbols_get()

        # FIX: distinguish MT5 error from "no symbols"
        if symbols is None:
            self._last_error = (
                f"Could not retrieve symbols: {mt5.last_error()}"
            )
            logger.error(self._last_error)
            return False

        if len(symbols) == 0:
            self._last_error = "Broker returned an empty symbol list"
            logger.error(self._last_error)
            return False

        candidates = [s for s in symbols if s.name == self.trading_config.symbol]

        for symbol in candidates:
            if symbol.trade_mode == mt5.SYMBOL_TRADE_MODE_DISABLED:
                continue

            if not mt5.symbol_select(symbol.name, True):
                continue

            info = mt5.symbol_info(symbol.name)

            if info is None:
                continue

            if info.trade_tick_size <= 0 or info.point <= 0:
                continue

            self._symbol_name = symbol.name

            logger.info("Selected gold symbol: %s", self._symbol_name)
            return True

        self._last_error = "No valid tradable XAUUSD/GOLD symbol found"
        logger.error(self._last_error)
        return False

    def verify_symbol(self) -> bool:
        """Load and verify broker symbol specifications."""

        if not self._symbol_name:
            self._last_error = "No symbol selected"
            return False

        if not mt5.symbol_select(self._symbol_name, True):
            self._last_error = (
                f"Could not select symbol {self._symbol_name}: "
                f"{mt5.last_error()}"
            )
            return False

        info = mt5.symbol_info(self._symbol_name)

        if info is None:
            self._last_error = (
                f"Symbol information unavailable: {self._symbol_name}"
            )
            return False

        if info.trade_mode == mt5.SYMBOL_TRADE_MODE_DISABLED:
            self._last_error = f"Trading disabled for {self._symbol_name}"
            return False

        if (
            info.volume_min <= 0
            or info.volume_step <= 0
            or info.volume_max < info.volume_min
            or info.trade_tick_size <= 0
        ):
            self._last_error = "Invalid broker symbol specifications"
            return False

        tick = mt5.symbol_info_tick(self._symbol_name)

        if tick is None or tick.bid <= 0 or tick.ask <= 0:
            self._last_error = "No valid live quote for selected symbol"
            return False

        self._symbol_info = SymbolInfo(
            name=info.name,
            bid=tick.bid,
            ask=tick.ask,
            spread=tick.ask - tick.bid,
            point=info.point,
            digits=info.digits,
            trade_mode=info.trade_mode,
            volume_min=info.volume_min,
            volume_max=info.volume_max,
            volume_step=info.volume_step,
            contract_size=info.trade_contract_size,
            tick_value=info.trade_tick_value,
            tick_size=info.trade_tick_size,
            swap_long=info.swap_long,
            swap_short=info.swap_short,
            margin_initial=info.margin_initial,
            margin_maintenance=info.margin_maintenance,
            session_deals=info.session_deals,
            session_buy_orders=info.session_buy_orders,
            session_sell_orders=info.session_sell_orders,
            volume_limit=info.volume_limit,
        )

        logger.info(
            "Symbol=%s | Digits=%s | Point=%s | Tick size=%s | "
            "Tick value=%s | Min lot=%s | Max lot=%s | Step=%s | "
            "Pip size=%s",
            info.name,
            info.digits,
            info.point,
            info.trade_tick_size,
            info.trade_tick_value,
            info.volume_min,
            info.volume_max,
            info.volume_step,
            self.pip_size_for(self._symbol_info),
        )

        return True

    @staticmethod
    def pip_size_for(symbol_info: SymbolInfo) -> float:
        """FIX #10/#18: central broker-aware pip-size derivation.

        Gold is conventionally quoted like JPY: pip = 10 * point.
        Standard 3/5-digit FX also uses 10 * point.
        2/4-digit FX uses 1 point.
        Return 0.0 if the broker spec is invalid or missing.
        """
        try:
            point = float(symbol_info.point)
        except (TypeError, ValueError, AttributeError):
            return 0.0
        if point <= 0:
            return 0.0

        try:
            digits = int(symbol_info.digits)
        except (TypeError, ValueError, AttributeError):
            digits = 0

        # `.name` may be absent on minimal test stubs. Absence is not an
        # error; it only disables the gold-specific rule.
        try:
            name = str(symbol_info.name).upper()
        except (AttributeError, TypeError):
            name = ""

        if "XAU" in name or "GOLD" in name:
            return point * 10
        if digits in (3, 5):
            return point * 10
        return point

    def get_symbol_info(self) -> Optional[SymbolInfo]:
        if not self._symbol_info or not self._symbol_name:
            return None

        tick = mt5.symbol_info_tick(self._symbol_name)

        if tick is not None:
            self._symbol_info.bid = tick.bid
            self._symbol_info.ask = tick.ask
            self._symbol_info.spread = tick.ask - tick.bid

        return self._symbol_info

    def get_symbol_name(self) -> Optional[str]:
        return self._symbol_name

    # ---------------------------------------------------------
    # Market data
    # ---------------------------------------------------------

    def quote_health(self):
        """Read-only diagnostic. Never initialize a terminal to answer a health request."""
        symbol = self._symbol_name
        errors = []
        def sample(name, *args):
            if not self._initialized or mt5 is None:
                return None
            try:
                return getattr(mt5, name)(*args)
            except Exception:
                errors.append(name)
                return None
        started = time.monotonic()
        terminal = sample("terminal_info")
        account = sample("account_info")
        info = sample("symbol_info",symbol) if symbol else None
        tick = sample("symbol_info_tick",symbol) if symbol else None
        report = snapshot(symbol, tick, info, terminal, account, datetime.now(timezone.utc),
                          config.data.timestamp_zones, config.data.max_tick_age_seconds, self._last_good_quote)
        report["sample_elapsed_seconds"] = time.monotonic() - started
        if tick is not None:
            self._last_received_tick = {"received_at_utc": report["checked_at_utc"],
                                        "symbol": symbol, "raw_tick": report["raw_tick"]}
        report["last_received_tick"] = self._last_received_tick
        report["last_processed_tick"] = self._last_processed_tick
        if errors:
            report["reasons"].append("UNKNOWN_MARKET_DATA_FAILURE")
            report.update(ok=False,state=report["reasons"][0],failed_reads=errors,
                          last_successful_quote_utc=self._last_good_quote)
        if report["ok"]:
            self._last_good_quote = report["tick_utc"]
        return report

    def get_tick(self) -> Optional[Dict[str, Any]]:
        if not self._symbol_name:
            return None

        tick = mt5.symbol_info_tick(self._symbol_name)

        if tick is None:
            logger.warning("Could not retrieve latest tick: %s", mt5.last_error())
            return None

        self._last_received_tick = {"received_at_utc": datetime.now(timezone.utc).isoformat(),
                                    "raw_tick": raw_fields(tick), "symbol": self._symbol_name}

        # Inferring a clock offset from this quote can make an hours-old
        # cached price appear current. Use independently configured time.
        try:
            stamp = tick_stamp(tick, config.data.timestamp_zones)
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            return None

        return {
            "symbol": self._symbol_name,
            "bid": tick.bid,
            "ask": tick.ask,
            "last": tick.last,
            "volume": tick.volume,
            "time": stamp,
            "time_msc": round(stamp.timestamp() * 1000),
            "flags": tick.flags,
            "spread": tick.ask - tick.bid,
        }

    # ---------------------------------------------------------
    # M-05: Tick freshness (fail-closed entry support)
    # ---------------------------------------------------------

    def _get_max_tick_age_seconds(self) -> float:
        """Read config.data.max_tick_age_seconds; safe default 60s."""
        try:
            value = getattr(config.data, "max_tick_age_seconds", 60)
        except Exception:
            return 60.0

        if isinstance(value, bool):
            return 60.0

        try:
            value = float(value)
        except (TypeError, ValueError):
            return 60.0

        if not math.isfinite(value) or value <= 0:
            return 60.0

        return value

    def _tick_age_seconds(
        self, tick: Optional[Dict[str, Any]]
    ) -> Optional[float]:
        """Return tick age in seconds, or None if tick/time unavailable."""
        if tick is None:
            return None
        tick_time = tick.get("time")
        if tick_time is None:
            return None
        try:
            age = (
                datetime.now(timezone.utc) - tick_time
            ).total_seconds()
        except (TypeError, ValueError, AttributeError):
            return None
        if not math.isfinite(age):
            return None
        return age

    def is_tick_fresh(
        self, max_age_seconds: Optional[float] = None
    ) -> bool:
        """Return True only when the most recent tick is within the
        configured age window.

        Fail-closed:
        - No tick available -> False
        - Tick time missing or non-numeric -> False
        - Age exceeds threshold -> False

        Future timestamps are rejected, including small positive clock errors.
        """
        return self.get_fresh_tick(max_age_seconds) is not None

    def get_fresh_tick(
        self, max_age_seconds: Optional[float] = None
    ) -> Optional[Dict[str, Any]]:
        """Return the current tick only if fresh; otherwise None.

        Callers that require reliability (entry gate, execution
        pre-checks) MUST use this method, not get_tick().
        """
        tick = self.get_tick()
        if not self.validate_tick(tick, max_age_seconds):
            return None
        self._last_processed_tick = {"processed_at_utc": datetime.now(timezone.utc).isoformat(),
                                     "tick_utc": tick["time"].isoformat(), "symbol": self._symbol_name,
                                     "bid": tick["bid"], "ask": tick["ask"]}
        return tick

    def validate_tick(self, tick: Optional[Dict[str, Any]], max_age_seconds: Optional[float] = None) -> bool:
        """Check the exact quote the caller will consume, without a second read."""
        age = self._tick_age_seconds(tick)
        limit = self._get_max_tick_age_seconds() if max_age_seconds is None else max_age_seconds
        if age is None or not math.isfinite(limit) or limit <= 0 or not 0 <= age <= min(limit, 60):
            return False
        try:
            bid, ask = float(tick["bid"]), float(tick["ask"])
        except (TypeError, KeyError, ValueError):
            return False
        return math.isfinite(ask) and 0 < bid <= ask

    def get_tick_raw(self) -> Optional[Dict[str, Any]]:
        """Return the current tick without any freshness check.

        Alias for get_tick() provided so call sites that
        intentionally bypass freshness (audit logging, dashboards)
        declare their intent explicitly.
        """
        return self.get_tick()

    @staticmethod
    def _timeframe_map():
        return {
            1: mt5.TIMEFRAME_M1,
            5: mt5.TIMEFRAME_M5,
            15: mt5.TIMEFRAME_M15,
            30: mt5.TIMEFRAME_M30,
            60: mt5.TIMEFRAME_H1,
            240: mt5.TIMEFRAME_H4,
            1440: mt5.TIMEFRAME_D1,
        }

    @staticmethod
    def _rates_to_dict(rates) -> List[Dict]:
        return [
            {
                "time": decode(rate[0], "rate", config.data.timestamp_zones),
                "open": float(rate[1]),
                "high": float(rate[2]),
                "low": float(rate[3]),
                "close": float(rate[4]),
                "tick_volume": int(rate[5]),
                "spread": int(rate[6]),
                "real_volume": int(rate[7]),
            }
            for rate in rates
        ]

    def get_rates(
        self,
        timeframe: int,
        count: int,
        from_date: Optional[datetime] = None,
    ) -> Optional[List[Dict]]:
        if not self._symbol_name:
            return None

        if count <= 0:
            logger.error("Candle count must be positive")
            return None

        mt5_tf = self._timeframe_map().get(timeframe)

        if mt5_tf is None:
            logger.error("Unsupported timeframe: %s", timeframe)
            return None

        if from_date is not None:
            rates = mt5.copy_rates_from(
                self._symbol_name, mt5_tf, query_time(from_date, "rate", config.data.timestamp_zones), count
            )
        else:
            rates = mt5.copy_rates_from_pos(
                self._symbol_name, mt5_tf, 0, count
            )

        if rates is None:
            logger.error("Failed to get rates: %s", mt5.last_error())
            return None

        try:
            return self._rates_to_dict(rates)
        except (TypeError, ValueError, OverflowError, OSError):
            logger.error("Unusable MT5 rates or ambiguous broker clock")
            return None

    def get_rates_range(
        self,
        timeframe: int,
        from_date: datetime,
        to_date: datetime,
    ) -> Optional[List[Dict]]:
        if not self._symbol_name:
            return None

        if from_date >= to_date:
            logger.error("Invalid historical date range")
            return None

        mt5_tf = self._timeframe_map().get(timeframe)

        if mt5_tf is None:
            logger.error("Unsupported timeframe: %s", timeframe)
            return None

        rates = mt5.copy_rates_range(
            self._symbol_name,
            mt5_tf,
            query_time(from_date, "rate", config.data.timestamp_zones),
            query_time(to_date, "rate", config.data.timestamp_zones),
        )

        if rates is None:
            logger.error("Failed to get rates range: %s", mt5.last_error())
            return None

        try:
            return self._rates_to_dict(rates)
        except (TypeError, ValueError, OverflowError, OSError):
            logger.error("Unusable MT5 rates or ambiguous broker clock")
            return None

    # ---------------------------------------------------------
    # Position and order queries
    # ---------------------------------------------------------

    def get_positions(self) -> Optional[List[Dict]]:
        """Return bot-owned positions, or None if the query failed.

        FIX #1: returning None (not []) on MT5 error so callers can
        distinguish "no positions" from "could not query".
        """

        if not self._symbol_name:
            return None

        positions = mt5.positions_get(symbol=self._symbol_name)

        if positions is None:
            logger.error(
                "Could not retrieve positions: %s", mt5.last_error()
            )
            return None

        result = []

        for pos in positions:
            if pos.magic != self.trading_config.magic_number:
                continue

            result.append({
                "ticket": pos.ticket,
                "identifier": getattr(pos, "identifier", pos.ticket),
                "magic": pos.magic,
                "magic_number": pos.magic,
                "symbol": pos.symbol,
                "type": (
                    "BUY"
                    if pos.type == mt5.POSITION_TYPE_BUY
                    else "SELL"
                ),
                "volume": pos.volume,
                "price_open": pos.price_open,
                "price_current": pos.price_current,
                "sl": pos.sl,
                "tp": pos.tp,
                "swap": pos.swap,
                "profit": pos.profit,
                "commission": getattr(pos, "commission", 0.0),
                "comment": pos.comment,
                "time_open": record_time(pos, "time", "position", config.data.timestamp_zones),
                "time_update": (
                    record_time(pos, "time_update", "position", config.data.timestamp_zones)
                    if getattr(pos, "time_update", 0)
                    else None
                ),
            })

        return result

    def get_orders(self) -> Optional[List[Dict]]:
        """Return bot-owned pending orders, or None if the query failed."""

        if not self._symbol_name:
            return None

        orders = mt5.orders_get(symbol=self._symbol_name)

        if orders is None:
            logger.error(
                "Could not retrieve pending orders: %s", mt5.last_error()
            )
            return None

        result = []

        for order in orders:
            if order.magic != self.trading_config.magic_number:
                continue

            result.append({
                "ticket": order.ticket,
                "magic": order.magic,
                "symbol": order.symbol,
                "type": self._order_type_to_str(order.type),
                "volume": order.volume_initial,
                "price_open": order.price_open,
                "sl": order.sl,
                "tp": order.tp,
                "comment": order.comment,
                "time_setup": record_time(order, "time_setup", "order", config.data.timestamp_zones),
                "time_expiration": (
                    decode(order.time_expiration, "order", config.data.timestamp_zones)
                    if order.time_expiration
                    else None
                ),
            })

        return result

    # ---------------------------------------------------------
    # H-01: account-wide exposure (manual + other-EA + other-symbol)
    # ---------------------------------------------------------

    def get_all_positions(self) -> Optional[List[Dict]]:
        """Return ALL account positions (any symbol, any magic).

        H-01: risk calculations must include manual positions and
        positions opened by other EAs, on any symbol. This method does
        NOT filter by configured symbol or magic number.

        Returns None if the MT5 query failed or any position record
        could not be normalised; callers MUST treat None as
        "exposure unknown" and fail closed.
        """
        try:
            positions = mt5.positions_get()
        except Exception:
            logger.exception("Account-wide position query raised.")
            return None

        if positions is None:
            logger.error(
                "Could not retrieve account-wide positions: %s",
                mt5.last_error(),
            )
            return None

        result: List[Dict] = []

        for pos in positions:
            try:
                result.append({
                    "ticket": pos.ticket,
                    "identifier": getattr(pos, "identifier", pos.ticket),
                    "magic": pos.magic,
                    "magic_number": pos.magic,
                    "symbol": pos.symbol,
                    "type": (
                        "BUY"
                        if pos.type == mt5.POSITION_TYPE_BUY
                        else "SELL"
                    ),
                    "volume": float(pos.volume),
                    "price_open": float(pos.price_open),
                    "price_current": float(pos.price_current),
                    "sl": float(pos.sl),
                    "tp": float(pos.tp),
                    "swap": float(pos.swap),
                    "profit": float(pos.profit),
                    "commission": float(
                        getattr(pos, "commission", 0.0) or 0.0
                    ),
                    "comment": pos.comment,
                    "time_open": record_time(pos, "time", "position", config.data.timestamp_zones),
                    "time_update": (
                        record_time(pos, "time_update", "position", config.data.timestamp_zones)
                        if getattr(pos, "time_update", 0)
                        else None
                    ),
                })
            except Exception:
                logger.exception(
                    "Could not normalise account position "
                    "ticket=%s.",
                    getattr(pos, "ticket", None),
                )
                return None

        return result

    def get_all_orders(self) -> Optional[List[Dict]]:
        """Return ALL account pending orders (any symbol, any magic).

        H-01: pending orders — including manual orders and orders
        placed by other EAs / on other symbols — must be counted in
        exposure. Returns None on query or normalisation failure.
        """
        try:
            orders = mt5.orders_get()
        except Exception:
            logger.exception("Account-wide order query raised.")
            return None

        if orders is None:
            logger.error(
                "Could not retrieve account-wide pending orders: %s",
                mt5.last_error(),
            )
            return None

        result: List[Dict] = []

        for order in orders:
            try:
                result.append({
                    "ticket": order.ticket,
                    "magic": order.magic,
                    "symbol": order.symbol,
                    "type": self._order_type_to_str(order.type),
                    "volume": float(order.volume_initial),
                    "price_open": float(order.price_open),
                    "sl": float(order.sl),
                    "tp": float(order.tp),
                    "comment": order.comment,
                    "time_setup": record_time(order, "time_setup", "order", config.data.timestamp_zones),
                    "time_expiration": (
                        decode(order.time_expiration, "order", config.data.timestamp_zones)
                        if order.time_expiration
                        else None
                    ),
                })
            except Exception:
                logger.exception(
                    "Could not normalise account pending order "
                    "ticket=%s.",
                    getattr(order, "ticket", None),
                )
                return None

        return result

    def get_symbol_specs(
        self, symbol: str
    ) -> Optional[Dict[str, Any]]:
        """Return broker specs needed for exposure calculation.

        H-01: risk for positions/orders on other symbols must be
        computed with *that symbol's* broker economics, not the
        configured symbol's. Returns None on any failure so the
        caller can fail closed.

        Notes:
        - Calls symbol_select so that a pending order on a symbol not
          currently in Market Watch can still be resolved.
        - Returns None (not the raw object) so callers cannot
          accidentally proceed on a partial spec.
        """
        if not symbol:
            return None

        try:
            if not mt5.symbol_select(symbol, True):
                # Not fatal: the symbol may already be selected; we
                # still verify via symbol_info below.
                logger.warning(
                    "symbol_select returned False for %s; "
                    "proceeding to symbol_info read.",
                    symbol,
                )
            info = mt5.symbol_info(symbol)
        except Exception:
            logger.exception(
                "Symbol spec query raised for %s.", symbol
            )
            return None

        if info is None:
            logger.error(
                "Could not retrieve symbol spec for %s: %s",
                symbol, mt5.last_error(),
            )
            return None

        try:
            tick_size = float(info.trade_tick_size)
            tick_value = float(info.trade_tick_value_loss)  # adverse tick in deposit currency
            point = float(info.point)
            contract_size = float(info.trade_contract_size)
        except (AttributeError, TypeError, ValueError):
            logger.error(
                "Symbol spec for %s has non-numeric fields.", symbol
            )
            return None

        if not all(math.isfinite(v) and v > 0 for v in (tick_size,tick_value,point,contract_size)):
            logger.error(
                "Symbol spec for %s has invalid tick size/value "
                "(tick_size=%s, tick_value=%s).",
                symbol, tick_size, tick_value,
            )
            return None

        return {
            "symbol": symbol,
            "point": point,
            "tick_size": tick_size,
            "tick_value": tick_value,
            "contract_size": contract_size,
        }

    def get_history_deals(
        self,
        from_date: datetime,
        to_date: Optional[datetime] = None,
    ) -> Optional[List[Dict]]:
        """Return bot-owned historical deals, or None if the query failed.

        FIX #1: returns None on MT5 error rather than [].
        """

        if to_date is None:
            to_date = datetime.now(timezone.utc)

        try:
            zones = config.data.timestamp_zones
            deals = mt5.history_deals_get(query_time(from_date, "deal", zones),
                                          query_time(to_date, "deal", zones))
        except (ValueError, TypeError, OSError, KeyError, OverflowError):
            logger.error("Cannot establish UTC deal history boundaries")
            return None

        if deals is None:
            logger.error(
                "Could not retrieve deal history: %s", mt5.last_error()
            )
            return None

        result = []

        for deal in deals:
            if deal.magic != self.trading_config.magic_number:
                continue

            try:
                stamp = record_time(deal, "time", "deal", zones)
            except (AttributeError, TypeError, ValueError, KeyError, OverflowError, OSError):
                logger.error("Untrusted deal clock; history unavailable")
                return None

            result.append({
                "ticket": deal.ticket,
                "order": deal.order,
                "position_id": getattr(deal, "position_id", None),
                "magic": deal.magic,
                "symbol": deal.symbol,
                "type": self._deal_type_to_str(deal.type),
                "entry": self._deal_entry_to_str(
                    getattr(deal, "entry", None)
                ),                "volume": deal.volume,
                "price": deal.price,
                "commission": deal.commission,
                "swap": deal.swap,
                "profit": deal.profit,
                "comment": deal.comment,
                "time": stamp,
            })

        return result

    def confirms_partial_remainder(self, ticket: int, requested: float, position: dict) -> bool:
        """Prove which volume filled and that the remainder cannot still execute."""
        try:
            rows = mt5.history_orders_get(ticket=ticket)
            if not rows or len(rows) != 1:
                return False
            order = rows[0]
            if (order.ticket != ticket or order.magic != self.trading_config.magic_number
                    or order.symbol != self._symbol_name
                    or order.state not in (mt5.ORDER_STATE_CANCELED, mt5.ORDER_STATE_EXPIRED)
                    or order.volume_initial != requested or not 0 < order.volume_current < requested):
                return False
            pid = int(position.get("identifier") or position["ticket"])
            deals = mt5.history_deals_get(position=pid)
            if not deals:
                return False
            entries = [d for d in deals if d.order == ticket and d.position_id == pid
                       and d.symbol == order.symbol and d.magic == order.magic and d.entry == mt5.DEAL_ENTRY_IN]
            if len(entries) != len(deals) or any(not math.isfinite(d.volume) or d.volume <= 0 for d in entries):
                return False  # mixed orders, exits or reversal need independent reconciliation
            filled = math.fsum(d.volume for d in entries)
            return (math.isclose(requested - order.volume_current, filled, rel_tol=0, abs_tol=1e-9)
                    and math.isclose(position["volume"], filled, rel_tol=0, abs_tol=1e-9))
        except Exception:
            logger.exception("Partial-fill evidence unavailable for order %s", ticket)
            return False

    def confirms_unfilled_cancel(self, ticket: int) -> bool:
        """Disappearance or cancellation of a remainder does not prove zero fills."""
        try:
            orders = mt5.history_orders_get(ticket=int(ticket))
            if not orders or len(orders) != 1:
                return False
            order = orders[0]
            unfilled = (order.ticket == ticket and order.symbol == self._symbol_name
                    and order.magic == self.trading_config.magic_number
                    and order.state in (mt5.ORDER_STATE_CANCELED, mt5.ORDER_STATE_EXPIRED)
                    and 0 < order.volume_current == order.volume_initial)
            if not unfilled:
                return False
            start = record_time(order, "time_setup", "order", config.data.timestamp_zones)
            deals = mt5.history_deals_get(query_time(start, "deal", config.data.timestamp_zones), query_time(datetime.now(timezone.utc) + timedelta(minutes=1), "deal", config.data.timestamp_zones))
            return deals is not None and not any(int(d.order) == ticket for d in deals)
        except Exception:
            logger.exception("Order history unavailable for ticket %s", ticket)
            return False

    def _order_type_to_str(self, type_id: int) -> str:
        types = {
            mt5.ORDER_TYPE_BUY: "BUY",
            mt5.ORDER_TYPE_SELL: "SELL",
            mt5.ORDER_TYPE_BUY_LIMIT: "BUY_LIMIT",
            mt5.ORDER_TYPE_SELL_LIMIT: "SELL_LIMIT",
            mt5.ORDER_TYPE_BUY_STOP: "BUY_STOP",
            mt5.ORDER_TYPE_SELL_STOP: "SELL_STOP",
            mt5.ORDER_TYPE_BUY_STOP_LIMIT: "BUY_STOP_LIMIT",
            mt5.ORDER_TYPE_SELL_STOP_LIMIT: "SELL_STOP_LIMIT",
        }
        return types.get(type_id, "UNKNOWN")

    def _deal_type_to_str(self, type_id: int) -> str:
        types = {
            mt5.DEAL_TYPE_BUY: "BUY",
            mt5.DEAL_TYPE_SELL: "SELL",
            mt5.DEAL_TYPE_BALANCE: "BALANCE",
            mt5.DEAL_TYPE_CREDIT: "CREDIT",
        }
        return types.get(type_id, "UNKNOWN")

    @staticmethod
    def _deal_entry_to_str(type_id) -> str:
        mapping = {
            mt5.DEAL_ENTRY_IN: "IN",
            mt5.DEAL_ENTRY_OUT: "OUT",
            mt5.DEAL_ENTRY_INOUT: "INOUT",
            mt5.DEAL_ENTRY_OUT_BY: "OUT_BY",
        }
        return mapping.get(type_id, "UNKNOWN")

    # ---------------------------------------------------------
    # Trading safety and execution helpers
    # ---------------------------------------------------------

    def _trading_precheck(self) -> Optional[str]:
        """FIX #2/#3: refresh account and re-verify login/server and
        mode-to-account-type before every trade."""

        if not self._initialized:
            return "MT5 is not initialized"

        terminal = mt5.terminal_info()
        if terminal is None or not getattr(terminal, "connected", False):
            return "MT5 terminal is disconnected"
        if not getattr(terminal, "trade_allowed", False) or getattr(terminal, "tradeapi_disabled", True):
            return "Terminal AlgoTrading or external API trading permission is disabled"

        if not self.update_account_info():
            return "Could not refresh MT5 account information"

        account = self._account_info
        expected_login = int(self.mt5_config.login)
        expected_server = str(self.mt5_config.server)

        if int(account.login) != expected_login:
            return (
                "Account mismatch: connected login differs from configured login"
            )

        if str(account.server) != expected_server:
            return (
                f"Server mismatch: connected server {account.server!r} "
                f"does not match configured server {expected_server!r}"
            )

        mode = config.trading.mode.upper()
        if mode == "LIVE":
            error = live_session.verify(config, mt5, account, self._symbol_name, opening=True)
            if error:
                return error
        elif mode != "DEMO":
            return "Unsupported execution mode."
        if mode == "DEMO" and not config.demo_trading_enabled:
            return "DEMO broker mutations have not been explicitly authorized"
        if mode == "DEMO" and not account.is_demo:
            return (
                f"Trading mode DEMO but connected account is "
                f"{account.trade_mode}"
            )

        if mode == "LIVE" and account.is_demo:
            return (
                f"Trading mode LIVE but connected account is "
                f"{account.trade_mode}"
            )

        if config.safety.demo_only and not account.is_demo:
            return "Demo-only safety: real account trading is blocked"

        if account.margin_mode != "RETAIL_HEDGING":
            return "Verified hedging account required for isolated position ownership."

        if not account.trade_allowed:
            return "Trading is disabled on the account"

        if not account.trade_expert:
            return "Expert Advisor trading is disabled"

        return None

    # ------------------------------------------------------------------
    # N-H03: operation classification and safety precheck
    # ------------------------------------------------------------------

    def _classify_operation(self, payload: Dict[str, Any]) -> str:
        """N-H03: classify a request as increase / reduce / protect /
        unknown.

        Explicit classification instead of implicit order-type
        inference. Prevents:
          * Same-side DEAL+position (pyramid) masquerading as close.
          * Volume > position volume masquerading as close.
          * Pending orders with a `position` field (ambiguous).

        Returns one of: "increase" | "reduce" | "protect" | "unknown".
        """
        action = payload.get("action")
        position = payload.get("position")

        if action == mt5.TRADE_ACTION_DEAL:
            if position is None:
                return "increase"
            # DEAL + position: must be a genuine close/partial-close.
            side = payload.get("type")
            try:
                ticket = int(position)
                volume = float(payload.get("volume"))
            except (TypeError, ValueError, OverflowError):
                return "unknown"
            if ticket <= 0 or not math.isfinite(volume) or volume <= 0:
                return "unknown"
            pos = self._get_live_position_info(ticket)
            if (not pos or pos["ticket"] != ticket
                    or pos["magic"] != self.trading_config.magic_number
                    or pos["symbol"] != (payload.get("symbol") or self._symbol_name)
                    or pos["symbol"] != self._symbol_name
                    or not 0 < volume <= pos["volume"]):
                return "unknown"
            opposite = {"BUY": mt5.ORDER_TYPE_SELL, "SELL": mt5.ORDER_TYPE_BUY}
            if pos["type"] not in opposite or side != opposite[pos["type"]]:
                return "unknown"
            return "reduce"

        if action == mt5.TRADE_ACTION_PENDING:
            if position is not None:
                logger.critical(
                    "N-H03: PENDING with position=%s is ambiguous; "
                    "refusing.", position,
                )
                return "unknown"
            return "increase"

        if action == mt5.TRADE_ACTION_SLTP:
            return "protect"

        if action == mt5.TRADE_ACTION_REMOVE:
            return "reduce"

        return "unknown"

    def _get_live_position_info(self, ticket: int) -> Optional[Dict[str, Any]]:
        """N-H03: ticket-specific position lookup. Returns normalized
        dict or None on failure / not-found.
        """
        try:
            positions = mt5.positions_get(ticket=int(ticket))
        except Exception:
            logger.exception(
                "N-H03: position lookup raised for ticket %s.", ticket,
            )
            return None
        if not positions or len(positions) != 1:
            return None
        pos = positions[0]
        if pos.type not in (mt5.POSITION_TYPE_BUY, mt5.POSITION_TYPE_SELL):
            return None
        try:
            return {
                "ticket": int(pos.ticket),
                "type": (
                    "BUY"
                    if pos.type == mt5.POSITION_TYPE_BUY
                    else "SELL"
                ),
                "volume": float(pos.volume),
                "magic": int(pos.magic),
                "symbol": pos.symbol,
            }
        except Exception:
            logger.exception(
                "N-H03: position normalization failed for ticket %s.",
                ticket,
            )
            return None

    def _safety_precheck(self, *, position=False) -> Optional[str]:
        """N-H03: narrow precheck for exposure-reducing / protective ops.

        Enforces ONLY identity + connectivity. Everything that exists
        solely to authorize *new* exposure — DEMO/LIVE mode, demo_only,
        trade_allowed, trade_expert, reconciliation, LIVE authorization,
        gate token — is deliberately NOT checked here.

        Identity is still enforced per the finding: if the destination
        account cannot be unambiguously identified, do not send an
        ambiguous request. Fail closed and report clearly.

        Returns None on success, reason string on failure.
        """
        if not self._initialized:
            return "MT5 is not initialized."

        if mt5.terminal_info() is None:
            return "MT5 terminal is not running."

        if not self.update_account_info():
            return "Could not refresh MT5 account information."

        account = self._account_info
        if account is None:
            return "MT5 account information unavailable."

        try:
            expected_login = int(self.mt5_config.login)
            actual_login = int(account.login)
            expected_server = str(self.mt5_config.server)
            actual_server = str(account.server)
        except (TypeError, ValueError):
            return "Account identity fields are invalid."

        if actual_login != expected_login:
            return (
                "Account mismatch on safety operation."
            )

        if actual_server != expected_server:
            return (
                f"Server mismatch on safety operation: connected "
                f"server {actual_server!r} != configured "
                f"{expected_server!r}."
            )

        if config.trading.mode == "LIVE":
            return live_session.verify(config, mt5, account, self._symbol_name, opening=False)
        if config.trading.mode != "DEMO" or account.is_demo is not True:
            return "DEMO-only build: broker mutations require a verified demo account."

        if not config.demo_trading_enabled:
            return "DEMO broker mutations have not been explicitly authorized"
        if position and account.margin_mode != "RETAIL_HEDGING":
            return "Cannot verify isolated position ownership on a netting or unknown account."
        return None

    def _warn_on_mode_mismatch_for_safety_op(self) -> None:
        """N-H03: non-blocking warning when reducing exposure on an
        account whose mode differs from configured.
        """
        account = self._account_info
        if account is None:
            return
        mode = str(config.trading.mode).upper()
        is_demo = bool(getattr(account, "is_demo", False))
        if mode == "DEMO" and not is_demo:
            logger.warning(
                "N-H03: reducing exposure on REAL account while "
                "configured DEMO — allowing safety operation.",
            )
        elif mode == "LIVE" and is_demo:
            logger.warning(
                "N-H03: reducing exposure on DEMO account while "
                "configured LIVE — allowing safety operation.",
            )

    def _assert_live_opening_authorized(
        self,
        request_id: Optional[int] = None,
    ) -> Optional[str]:
        """Independent LIVE authorization check at the submission
        boundary.

        Returns None if authorized. Returns a blocking reason otherwise.
        Only called for opening actions (TRADE_ACTION_DEAL / PENDING
        with no `position` key). Closing and risk-reducing actions
        bypass this method entirely.

        DEMO mode returns None immediately — DEMO opening safety is
        enforced separately by _trading_precheck (demo_only / mode
        match / account identity).
        """
        mode = str(config.trading.mode).upper()
        if mode != "LIVE":
            return None

        # 1. LIVE_TRADING_ENABLED must be explicitly on.
        if not getattr(config, "live_trading_enabled", False):
            return "LIVE_TRADING_ENABLED is not true."

        # 2. LIVE_TRADING_CONFIRMATION must EXACTLY match the expected
        #    phrase. M-13: non-empty is not sufficient. The startup
        #    check requires an exact match; the submission boundary
        #    must repeat that exact-match check, otherwise any
        #    non-empty string satisfies the boundary while failing
        #    startup — a bypass.
        confirmation = getattr(config, "live_trading_confirmation", None)
        if (
            confirmation is None
            or str(confirmation).strip() != LIVE_CONFIRMATION_PHRASE
        ):
            return "LIVE_TRADING_CONFIRMATION is missing or incorrect."

        # 3. LIVE_ALLOWED_ACCOUNT must contain the connected login.
        allowed = getattr(config, "live_allowed_account", None)
        if allowed is None:
            return "LIVE_ALLOWED_ACCOUNT is not configured."
        if isinstance(allowed, (list, tuple, set)):
            allowed_set = {int(a) for a in allowed if a is not None}
        elif isinstance(allowed, str):
            allowed_set = set()
            for part in allowed.split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    allowed_set.add(int(part))
                except ValueError:
                    return (
                        f"LIVE_ALLOWED_ACCOUNT contains non-integer "
                        f"entry {part!r}."
                    )
        else:
            try:
                allowed_set = {int(allowed)}
            except (TypeError, ValueError):
                return "LIVE_ALLOWED_ACCOUNT has invalid type."

        account = self._account_info
        if account is None:
            return "Account information unavailable at submission boundary."

        if int(account.login) not in allowed_set:
            return (
                 "Account is not in "
                "LIVE_ALLOWED_ACCOUNT."
            )

        # 4. Connected server must match the configured LIVE server.
        if str(account.server) != str(self.mt5_config.server):
            return (
                f"Connected server {account.server!r} does not match "
                f"configured LIVE server {self.mt5_config.server!r}."
            )

        # 5. DEMO-only must never be bypassed.
        if getattr(config.safety, "demo_only", False):
            return (
                "DEMO-only safety is enabled; LIVE opening is "
                "blocked regardless of other settings."
            )

        # 6. Kill switch must be readable and inactive.
        try:
            from src.risk_manager import risk_manager as _rm
            ks_state = _rm.get_kill_switch_state_strict()
        except Exception as exc:
            logger.exception(
                "Kill-switch state unreadable at LIVE boundary."
            )
            return f"Kill-switch state unreadable: {exc}"
        if ks_state is None:
            return "Kill-switch state unreadable (fail-closed)."
        if ks_state is True:
            return "Kill switch is ACTIVE."

        # 7. No unresolved reconciliation blocking new entries.
        # M-14: expanded status coverage — every non-terminal
        # submission outcome that has not yet been definitively
        # reconciled blocks new LIVE openings. The current request is
        # excluded so its own 'pending' state does not self-block.
        try:
            from src.order_executor import order_executor as _oe
            if _oe.has_unresolved_reconciliation(
                exclude_request_id=request_id
            ):
                return "Unresolved order reconciliation in progress."
        except Exception as exc:
            logger.exception(
                "Reconciliation state unreadable at LIVE boundary."
            )
            return f"Reconciliation state unreadable: {exc}"

        return None

    def _assert_reconciliation_clear(self, request_id=None) -> Optional[str]:
        """H-05: enforce verified broker reconciliation at the opening
        boundary, for both DEMO and LIVE.

        Runs for every opening action (TRADE_ACTION_DEAL or
        TRADE_ACTION_PENDING with no `position` key). Closing and
        management actions (`position` set, TRADE_ACTION_SLTP,
        TRADE_ACTION_REMOVE) bypass this entirely.

        Returns None when reconciliation is verified clean, or a
        blocking reason string otherwise. Fails closed on any
        exception, missing marker, or unreadable state.
        """
        try:
            from src.trade_manager import trade_manager as _tm
            unresolved = _tm.get_unresolved_tickets_strict()
        except Exception as exc:
            logger.exception(
                "Reconciliation state unreadable at opening boundary."
            )
            return f"Reconciliation state unreadable: {exc}"

        if unresolved is None:
            return "Reconciliation state unknown (fail-closed)."

        if unresolved:
            return (
                f"Unresolved broker reconciliation: tickets "
                f"{unresolved}."
            )

        from src.order_executor import order_executor
        if order_executor.has_unresolved_reconciliation(exclude_request_id=request_id):
            return "Prior submission outcome unresolved or unreadable."
        return None

    def _get_raw_symbol_info(self, symbol: Optional[str] = None):
        symbol = symbol or self._symbol_name

        if not symbol:
            return None

        return mt5.symbol_info(symbol)

    def _normalize_volume(self, volume: float, symbol: str) -> Optional[float]:
        """Round volume down to the broker's volume step."""

        info = self._get_raw_symbol_info(symbol)

        if info is None:
            return None

        try:
            if volume > info.volume_max:
                return None
            normalized = floor_volume(volume, info.volume_min, info.volume_max, info.volume_step)
            return float(normalized) if normalized is not None else None

        except Exception as exc:
            logger.error("Volume normalization failed: %s", exc)
            return None

    def _get_filling_mode(self, symbol: str) -> Optional[int]:
        # SYMBOL_FILLING_MODE is a bit mask. The Python wheel exports the
        # ORDER_FILLING enum (0,1,2), not the symbol capability flags (1,2).
        info = self._get_raw_symbol_info(symbol)
        flags = getattr(info, "filling_mode", None)
        if type(flags) is not int or flags < 0:
            return None
        if flags & 1:
            return mt5.ORDER_FILLING_FOK
        if flags & 2:
            return mt5.ORDER_FILLING_IOC
        return None

    def _validate_owned_position(self, ticket: int):
        """Return (position, error).

        FIX #7: distinguish MT5 query failure from "position not found"
        so that close_position / modify_position are not silently
        skipped during an outage.
        """

        try:
            positions = mt5.positions_get(ticket=int(ticket))
        except Exception as exc:
            logger.exception("Position query raised for %s: %s", ticket, exc)
            return None, f"MT5 position query failed: {exc}"

        if positions is None:
            error = mt5.last_error()
            logger.error(
                "MT5 position query failed for %s: %s", ticket, error
            )
            return None, f"MT5 position query failed: {error}"

        if len(positions) == 0:
            return None, "Position not found"

        if len(positions) != 1:
            return None, "Ambiguous broker position lookup"
        position = positions[0]

        if int(ticket) <= 0 or int(position.ticket) != int(ticket):
            return None, "Position ticket mismatch"

        if position.magic != self.trading_config.magic_number:
            return None, "Position does not belong to this bot"

        if not self._symbol_name or position.symbol != self._symbol_name:
            return None, (
                "Position symbol does not match configured symbol"
            )

        return position, None

    def _dispatch_request(
        self,
        request: Dict,
        gate_token: Optional[str] = None,
        request_id: Optional[int] = None,
    ) -> OrderResult:
        if isinstance(request, dict) and request.get("position"):
            # Keep compare + send ordered for competing in-process modifiers.
            with self._protection_lock:
                return self._send_order_request(request, gate_token, request_id)
        return self._send_order_request(request, gate_token, request_id)

    def _send_order_request(self, request, gate_token=None, request_id=None):
        """Send an MT5 request with classification-aware safety checks.

        N-H03: precheck is classification-aware.
          * increase  -> `_trading_precheck()` (strict; enforces
                          mode, demo_only, trade flags)
          * reduce    -> `_safety_precheck()` (identity + connectivity
                          only; protective ops must not be blocked by
                          entry-only restrictions)
          * protect   -> `_safety_precheck()`
          * unknown   -> refuse
        """
        if not isinstance(request, dict):
            return OrderResult(
                success=False,
                error_message="Order request must be a dictionary",
            )

        payload = dict(request)
        classification = self._classify_operation(payload)

        if classification == "unknown":
            logger.critical(
                "N-H03: refusing unclassifiable request | action=%s "
                "position=%s type=%s",
                payload.get("action"),
                payload.get("position"),
                payload.get("type"),
            )
            return OrderResult(
                success=False,
                error_message=(
                    "Request refused: operation could not be "
                    "classified as a well-formed increase, close, "
                    "delete, or SL/TP modification."
                ),
            )

        if classification == "increase":
            safety_error = self._trading_precheck()
        else:
            safety_error = self._safety_precheck()
            if safety_error is None:
                self._warn_on_mode_mismatch_for_safety_op()

        if safety_error:
            logger.error(
                "Trading request blocked (%s): %s",
                classification, safety_error,
            )
            return OrderResult(success=False, error_message=safety_error)

        if classification == "protect":
            try:
                checked, error = self._protected_request(
                    payload.get("position"), payload.get("sl"), payload.get("tp")
                )
            except (TypeError, ValueError, OverflowError) as exc:
                return OrderResult(success=False, error_message=f"Invalid SLTP request: {exc}")
            if error is not None:
                return error
            if payload.get("symbol", checked["symbol"]) != checked["symbol"]:
                return OrderResult(success=False, error_message="Position symbol mismatch")
            payload = checked

        action = payload.get("action")
        symbol = payload.get("symbol") or self._symbol_name

        # N-H03: opening actions are those classified as increase.
        is_opening_action = (classification == "increase")
        if is_opening_action:
            # H-05: verified reconciliation is mandatory for ALL opening
            # actions (DEMO and LIVE). This is the actual submission
            # boundary — an earlier gate check is insufficient.
            recon_block = self._assert_reconciliation_clear(request_id=request_id)
            if recon_block:
                logger.critical(
                    "Opening blocked at boundary: %s", recon_block,
                )
                return OrderResult(
                    success=False,
                    error_message=(
                        f"Opening blocked at boundary: {recon_block}"
                    ),
                )

            live_block = self._assert_live_opening_authorized(
                request_id=request_id
            )
            if live_block:
                logger.critical(
                    "LIVE opening blocked at boundary: %s", live_block,
                )
                return OrderResult(
                    success=False,
                    error_message=(
                        f"LIVE opening blocked at boundary: {live_block}"
                    ),
                )

        # FIX C-03 residual: an opening action requires a valid, single-use
        # token issued by EntryGate.check(). This closes the design gap
        # where a future direct call to send_order() could bypass the
        # central entry gate. Close (`position` set) and non-open actions
        # do not require a token, so emergency exits always work.
        if (
            action in (
                mt5.TRADE_ACTION_DEAL,
                mt5.TRADE_ACTION_PENDING,
            )
            and not payload.get("position")
        ):
            from src.gate_token import consume as _consume_gate_token
            if not _consume_gate_token(gate_token):
                logger.critical(
                    "Opening action blocked: missing/invalid/expired/"
                    "replayed gate token. action=%s",
                    action,
                )
                return OrderResult(
                    success=False,
                    error_message=(
                        "Opening action requires a valid gate token; "
                        "none provided, expired, or already used."
                    ),
                )

        if not symbol:
            return OrderResult(
                success=False,
                error_message="No trading symbol specified",
            )

        if self._symbol_name and symbol != self._symbol_name:
            return OrderResult(
                success=False,
                error_message="Request symbol differs from configured symbol",
            )

        payload["symbol"] = symbol
        payload["magic"] = self.trading_config.magic_number

        if not payload.get("comment"):
            payload["comment"] = "SMC_BOT"

        if action == mt5.TRADE_ACTION_DEAL:
            # M-12: enforce quote freshness at the actual submission
            # boundary. A stale tick here would silently price the
            # order at an unverifiable level; fail closed instead.
            tick = self.get_fresh_tick()

            if tick is None:
                return OrderResult(
                    success=False,
                    error_message=(
                        "No FRESH market quote available at submission "
                        "boundary; refusing to submit."
                    ),
                )

            try:
                tick_bid = float(tick.get("bid") or 0)
                tick_ask = float(tick.get("ask") or 0)
            except (TypeError, ValueError):
                tick_bid = 0.0
                tick_ask = 0.0

            if tick_bid <= 0 or tick_ask <= 0:
                return OrderResult(
                    success=False,
                    error_message=(
                        "Fresh market quote has invalid bid/ask."
                    ),
                )

            order_type = payload.get("type")

            if order_type == mt5.ORDER_TYPE_BUY:
                payload["price"] = tick_ask
            elif order_type == mt5.ORDER_TYPE_SELL:
                payload["price"] = tick_bid
            else:
                return OrderResult(
                    success=False,
                    error_message="Invalid market order direction",
                )

            if is_opening_action:
                # Only submit at a quote within the actual reserved risk.
                # Keep the projected loss to the stop within the sizing distance.
                try:
                    sized = float(payload.pop("sizing_price"))
                    sl, tp = float(payload["sl"]), float(payload["tp"])
                    price = payload["price"]
                    buy = order_type == mt5.ORDER_TYPE_BUY
                    room = (sized - price) if buy else (price - sized)
                    point = float(self.get_symbol_info().point)
                    if not (math.isfinite(sized) and math.isfinite(point) and point > 0
                            and room >= 0 and (0 < sl < price < tp if buy else 0 < tp < price < sl)):
                        raise ValueError("quote outside approved risk or protection")
                    payload["deviation"] = min(int(payload["deviation"]), int(room / point))
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    return OrderResult(False, error_message="Final quote exceeds sized risk or lacks valid protection.")
            payload.setdefault("deviation", 20)
            payload["type_filling"] = self._get_filling_mode(symbol)
            if payload["type_filling"] is None:
                return OrderResult(False, error_message="Unsupported broker filling policy.")

        elif action == mt5.TRADE_ACTION_PENDING:
            order_type = payload.get("type")
            if order_type not in (
                mt5.ORDER_TYPE_BUY_LIMIT,
                mt5.ORDER_TYPE_SELL_LIMIT,
                mt5.ORDER_TYPE_BUY_STOP,
                mt5.ORDER_TYPE_SELL_STOP,
                mt5.ORDER_TYPE_BUY_STOP_LIMIT,
                mt5.ORDER_TYPE_SELL_STOP_LIMIT,
            ):
                return OrderResult(
                    success=False,
                    error_message="Invalid pending order type",
                )

            if "price" not in payload or payload["price"] is None:
                return OrderResult(
                    success=False,
                    error_message="Pending order requires a price",
                )

            payload.setdefault("type_filling", mt5.ORDER_FILLING_RETURN)
            payload.setdefault("type_time", mt5.ORDER_TIME_GTC)

        if action == mt5.TRADE_ACTION_REMOVE:
            owned = self._owned_cancel_request(payload.get("order"))
            if isinstance(owned, OrderResult):
                return owned
            payload = owned

        payload.pop("fingerprint", None)
        if is_opening_action:
            info = self._get_raw_symbol_info(symbol)
            try:
                tick_size = info.trade_tick_size
                for field in ("price", "sl", "tp", "stoplimit"):
                    if field in payload and (payload[field] <= 0 or snap_price(payload[field],tick_size,up=False) != payload[field]):
                        return OrderResult(False, error_message="Opening price outside broker tick grid")
                if floor_volume(payload["volume"], info.volume_min, info.volume_max, info.volume_step) != Decimal(str(payload["volume"])):
                    return OrderResult(False,error_message="Opening volume outside broker grid")
                if action == mt5.TRADE_ACTION_PENDING:
                    quote = self.get_fresh_tick()
                    if quote is None:
                        return OrderResult(False,error_message="Fresh pending-order quote unavailable")
                    if payload["type"] in (mt5.ORDER_TYPE_BUY_STOP_LIMIT, mt5.ORDER_TYPE_SELL_STOP_LIMIT):
                        return OrderResult(False,error_message="Stop-limit requires independent trigger and execution risk; unsupported")
                    entry_price = payload["price"]
                    buy = payload["type"] in (mt5.ORDER_TYPE_BUY_LIMIT, mt5.ORDER_TYPE_BUY_STOP)
                    limit_order = payload["type"] in (mt5.ORDER_TYPE_BUY_LIMIT, mt5.ORDER_TYPE_SELL_LIMIT)
                    sign = 1 if buy else -1
                    opposite = quote["ask"] if buy else quote["bid"]
                    distances = [(opposite-entry_price) * sign * (1 if limit_order else -1),
                                 (entry_price-payload["sl"])*sign, (payload["tp"]-entry_price)*sign]
                    spacing = info.trade_stops_level * info.point
                    if not math.isfinite(spacing) or spacing < 0 or min(distances) <= 0 or min(distances) + 1e-12 < spacing:
                        return OrderResult(False,error_message="Pending order invalid against current quote or broker stop distance")
            except (ArithmeticError, KeyError, ValueError, TypeError, AttributeError):
                return OrderResult(False,error_message="Invalid broker order grid or contract")

            # Ask the terminal to validate the native payload (including
            # volume, margin and stops) before consuming the durable claim.
            try:
                check = mt5.order_check(payload)
                if check is None or check.retcode != 0:
                    return OrderResult(False, error_message="Broker preflight refused or unavailable.")
            except Exception:
                logger.exception("Broker preflight failed before submission.")
                return OrderResult(False, error_message="Broker preflight failed.")
        if is_opening_action:
            from src.database_manager import db_manager, RiskQuoteMismatch
            try:
                buy_types = (mt5.ORDER_TYPE_BUY, mt5.ORDER_TYPE_BUY_LIMIT, mt5.ORDER_TYPE_BUY_STOP,
                             mt5.ORDER_TYPE_BUY_STOP_LIMIT)
                side = mt5.ORDER_TYPE_BUY if payload["type"] in buy_types else mt5.ORDER_TYPE_SELL
                # Market orders may fill within the approved deviation. Use the
                # original adverse sizing limit; pending orders use their specified price.
                entry = float(request["sizing_price"] if action == mt5.TRADE_ACTION_DEAL else payload["price"])
                margin_floor = config.portfolio_policy.get("min_free_margin_percent")
                tick = self.get_fresh_tick()
                pip = self.pip_size_for(self.get_symbol_info())
                free = self._account_info.free_margin
                margin = mt5.order_calc_margin(side, symbol, payload["volume"], entry)
                if (not tick or not (0 < pip < math.inf) or
                        not (0 <= tick["ask"]-tick["bid"] <= config.trade_management.max_spread_pips * pip)
                        or margin is None or not (0 < margin <= free < math.inf)
                        or not free - margin >= self._account_info.equity * (margin_floor or 0) / 100):
                    return OrderResult(False, error_message="Final spread, margin or quote unavailable or outside limits")
                estimate = mt5.order_calc_profit(side, symbol, payload["volume"], entry, payload["sl"])
                if estimate is None or not math.isfinite(estimate) or estimate >= 0:
                    return OrderResult(False, error_message="Terminal could not verify monetary risk at stop.")
                broker_loss = -float(estimate)
            except Exception:
                logger.exception("Terminal risk calculation unavailable before submission")
                return OrderResult(False, error_message="Terminal risk estimate unavailable.")
            try:
                if not db_manager.claim_opening(request_id, request, broker_loss):
                    return OrderResult(False, uncertain=bool(request_id),
                                       error_message="Opening intent is absent, changed, unreserved, or already sent.")
            except RiskQuoteMismatch as exc:
                return OrderResult(False, error_message=str(exc))
            except Exception:
                logger.exception("Could not confirm durable submission claim.")
                return OrderResult(False, uncertain=True, error_message="Submission claim unavailable.")
        final_error = (self._trading_precheck() if is_opening_action else
                       self._safety_precheck(position=True) if payload.get("position") else self._safety_precheck())
        if not final_error and is_opening_action and config.trading.mode == "LIVE":
            final_error = self._assert_live_opening_authorized(request_id=request_id)
        if final_error:
            return OrderResult(False, error_message=final_error)
        if classification == "reduce" and payload.get("position") and self._classify_operation(payload) != "reduce":
            return OrderResult(False, error_message="Owned position changed before close")
        correlation = uuid4().hex
        # An allowlist keeps passwords, tokens and arbitrary broker comments out
        # of this independent forensic journal. SQLite remains authoritative.
        facts = {k: payload[k] for k in ("action", "position", "order", "symbol", "type", "volume",
                                        "price", "sl", "tp", "deviation", "magic") if k in payload}
        intent = {"account": hashlib.sha256(f"{self.mt5_config.server}:{self.mt5_config.login}".encode()).hexdigest(), "mode": config.trading.mode, "request_id": request_id, "operation": classification, "request": facts}
        try:
            mutation_audit.append_event(correlation, "intent", intent)
        except (OSError, TypeError, ValueError):
            logger.critical("Broker audit intent unavailable id=%s op=%s", correlation, classification, exc_info=True)
            if is_opening_action:
                return OrderResult(False, error_message="Cannot persist broker audit intent.")
            # A disk failure must not disable otherwise verified emergency reductions.
        try:
            if is_opening_action or config.trading.mode == "LIVE":
                # Revoke serializes with the final dispatch. It cannot retract an
                # already submitted request; that outcome must be reconciled.
                with live_session.mutation_lock:
                    last = self._trading_precheck() if is_opening_action else self._safety_precheck(position=bool(payload.get("position")))
                    if not last and is_opening_action:
                        from src.risk_manager import risk_manager
                        if risk_manager.get_kill_switch_state_strict() is not False:
                            last = "Kill switch active or unavailable before dispatch"
                        else:
                            last = self._assert_reconciliation_clear(request_id=request_id)
                        if not last and config.trading.mode == "LIVE":
                            last = self._assert_live_opening_authorized(request_id=request_id)
                    if not last and is_opening_action:
                        # SQLite/audit I/O may have taken long enough to stale the preflight.
                        tick = self.get_fresh_tick()
                        pip = self.pip_size_for(self.get_symbol_info())
                        if not tick or not (0 < pip < math.inf and 0 <= tick["ask"] - tick["bid"] <= config.trade_management.max_spread_pips * pip):
                            last = "Quote is stale or spread changed before dispatch"
                        elif action == mt5.TRADE_ACTION_DEAL and (
                            tick["ask"] > entry if side == mt5.ORDER_TYPE_BUY else tick["bid"] < entry
                        ):
                            last = "Final executable quote exceeds sizing price"
                        else:
                            margin = mt5.order_calc_margin(side, symbol, payload["volume"], entry)
                            loss = mt5.order_calc_profit(side, symbol, payload["volume"], entry, payload["sl"])
                            if (margin is None or not 0 < margin <= self._account_info.free_margin < math.inf
                                    or not self._account_info.free_margin - margin >= self._account_info.equity * (margin_floor or 0) / 100
                                    or loss is None or not 0 < -loss <= broker_loss):
                                last = "Terminal margin or monetary risk changed before dispatch"
                    if not last and classification == "protect":
                        _, refusal = self._protected_request(payload["position"], payload["sl"], payload["tp"])
                        if refusal:
                            last = refusal.error_message
                    if not last and classification == "reduce":
                        if payload.get("position") and self._classify_operation(payload) != "reduce":
                            last = "Owned position changed before dispatch"
                        elif action == mt5.TRADE_ACTION_REMOVE:
                            cancel = self._owned_cancel_request(payload["order"])
                            if isinstance(cancel, OrderResult):
                                last = cancel.error_message
                    if is_opening_action and config.trading.mode == "LIVE" and not live_session.armed():
                        last = "LIVE approval expired before dispatch"
                    if last:
                        mutation_audit.append_event(correlation,"blocked",{"mode":config.trading.mode})
                        return OrderResult(False,error_message=last)
                    result = mt5.order_send(payload)
            else:
                result = mt5.order_send(payload)
        except Exception:
            logger.exception("Broker mutation raised after intent id=%s", correlation)
            result = None
        outcome = {"retcode": getattr(result, "retcode", None), "order": getattr(result, "order", None),
                   "deal": getattr(result, "deal", None), "volume": getattr(result, "volume", None),
                   "price": getattr(result, "price", None)}
        try:
            mutation_audit.append_event(correlation, "no_response" if result is None else "response", outcome)
        except (OSError, TypeError, ValueError):
            logger.critical("Broker response not journaled id=%s; reconciliation required", correlation, exc_info=True)
            return OrderResult(False, uncertain=True, error_message="Broker mutation outcome not journaled.")


        if result is None:
            error = mt5.last_error()
            logger.error(
                "MT5 order_send returned None (ambiguous outcome): %s",
                error,
            )
            return OrderResult(
                success=False,
                error_code=error[0] if error else None,
                error_message=(
                    str(error) if error else "order_send returned None"
                ),
                uncertain=True,
            )

        accepted_codes = {
            mt5.TRADE_RETCODE_DONE,
            mt5.TRADE_RETCODE_DONE_PARTIAL,
        }

        if action == mt5.TRADE_ACTION_PENDING:
            accepted_codes.add(mt5.TRADE_RETCODE_PLACED)

        if type(getattr(result, "retcode", None)) is not int:
            return OrderResult(False, uncertain=True, error_message="Broker response missing a valid result code")
        comment = getattr(result, "comment", "")
        success = result.retcode in accepted_codes
        # A new/unknown broker code is not evidence that no trade occurred.
        uncertain = not success and result.retcode not in self._DEFINITE_REJECTIONS

        if not success:
            if uncertain:
                logger.warning(
                    "MT5 request outcome UNCERTAIN | retcode=%s | comment=%s",
                    result.retcode,
                    comment,
                )
            else:
                logger.error(
                    "MT5 request rejected | retcode=%s | comment=%s",
                    result.retcode,
                    comment,
                )

            return OrderResult(
                success=False,
                ticket=getattr(result, "order", None),
                order_id=getattr(result, "order", None),
                volume=getattr(result, "volume", None),
                price=getattr(result, "price", None),
                error_code=result.retcode,
                error_message=comment,
                retcode=result.retcode,
                comment=comment,
                deal_id=getattr(result, "deal", None),
                uncertain=uncertain,
            )

        logger.info(
            "MT5 request accepted | order=%s | deal=%s | "
            "volume=%s | price=%s | retcode=%s",
            getattr(result, "order", None),
            getattr(result, "deal", None),
            getattr(result, "volume", None),
            getattr(result, "price", None),
            result.retcode,
        )

        return OrderResult(
            success=True,
            ticket=getattr(result, "order", None),
            order_id=getattr(result, "order", None),
            volume=getattr(result, "volume", None),
            price=getattr(result, "price", None),
            retcode=result.retcode,
            comment=comment,
            deal_id=getattr(result, "deal", None),
        )

    # ---------------------------------------------------------
    # Trading operations
    # ---------------------------------------------------------

    def send_order(
        self,
        request: Dict,
        gate_token: Optional[str] = None,
        request_id: Optional[int] = None,
    ) -> OrderResult:
        """Send a market, pending, or supported trade-management request.

        M-14: ``request_id`` is forwarded so the LIVE boundary check
        can exclude the current request from the unresolved-status
        block. Callers that do not supply it still get the full
        boundary check — they simply cannot self-exclude.
        """
        if not isinstance(request, dict):
            return OrderResult(
                success=False,
                error_message="Order request must be a dictionary",
            )
        if request.get("action") == mt5.TRADE_ACTION_REMOVE:
            return self.delete_order(request.get("order"))
        return self._dispatch_request(
            request,
            gate_token=gate_token,
            request_id=request_id,
        )

    def modify_position(
        self,
        ticket: int,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
    ) -> OrderResult:
        """Modify SL/TP after verifying ownership and broker constraints."""

        return self._dispatch_request({
            "action": mt5.TRADE_ACTION_SLTP, "position": ticket, "sl": sl, "tp": tp,
        })

    def _protected_request(self, ticket, sl, tp):
        if sl is None and tp is None:
            return None, OrderResult(
                success=False,
                error_message="No SL or TP modification supplied",
            )

        position, error = self._validate_owned_position(ticket)

        if error:
            return None, OrderResult(success=False, error_message=error)

        info = self._get_raw_symbol_info(position.symbol)
        tick = mt5.symbol_info_tick(position.symbol)

        if info is None or tick is None:
            return None, OrderResult(
                success=False,
                error_message=(
                    "Could not retrieve symbol specifications or tick"
                ),
            )

        point = info.point
        stops_distance = info.trade_stops_level * point
        freeze_distance = info.trade_freeze_level * point

        is_buy = position.type == mt5.POSITION_TYPE_BUY

        tick_size = getattr(info, "trade_tick_size", None)
        if not isinstance(tick_size, (int, float)) or not math.isfinite(tick_size) or tick_size <= 0:
            return None, OrderResult(False, error_message="Cannot establish protective price tick size")
        new_sl = position.sl if sl is None else snap_price(sl, tick_size, up=is_buy)
        new_tp = position.tp if tp is None else snap_price(tp, tick_size, up=not is_buy)
        if not all(math.isfinite(v) and v >= 0 for v in (new_sl, new_tp)):
            return None, OrderResult(success=False, error_message="Invalid SL/TP price")
        if config.trading.mode == "LIVE" and not live_session.armed():
            if new_tp != position.tp or new_sl == position.sl or not new_sl:
                return None, OrderResult(False, error_message="Expired entry authority permits only a tighter SL with unchanged TP")
        if position.sl > 0 and new_sl == 0:
            return None, OrderResult(success=False, error_message="Cannot remove protective stop")
        # N-H03: refuse SL modifications that loosen the stop. Matches
        # trade_manager._modify_sl; defense-in-depth against any caller
        # bypassing that guard.
        if sl is not None and position.sl > 0:
            if is_buy and new_sl < position.sl:
                return None, OrderResult(
                    success=False,
                    error_message=(
                        "BUY stop-loss modification must not increase "
                        "risk (new SL below current SL)."
                    ),
                )
            if (not is_buy) and new_sl > position.sl:
                return None, OrderResult(
                    success=False,
                    error_message=(
                        "SELL stop-loss modification must not increase "
                        "risk (new SL above current SL)."
                    ),
                )

        if is_buy:
            if new_sl > 0:
                if new_sl >= tick.bid:
                    return None, OrderResult(
                        success=False,
                        error_message="BUY stop-loss must be below Bid",
                    )

                if tick.bid - new_sl < max(
                    stops_distance, freeze_distance
                ):
                    return None, OrderResult(
                        success=False,
                        error_message=(
                            "BUY stop-loss is inside broker "
                            "stop/freeze distance"
                        ),
                    )

            if new_tp > 0:
                if new_tp <= tick.bid:
                    return None, OrderResult(
                        success=False,
                        error_message="BUY take-profit must be above Bid",
                    )

                if new_tp - tick.bid < stops_distance:
                    return None, OrderResult(
                        success=False,
                        error_message=(
                            "BUY take-profit is inside broker "
                            "stop distance"
                        ),
                    )

        else:
            if new_sl > 0:
                if new_sl <= tick.ask:
                    return None, OrderResult(
                        success=False,
                        error_message="SELL stop-loss must be above Ask",
                    )

                if new_sl - tick.ask < max(
                    stops_distance, freeze_distance
                ):
                    return None, OrderResult(
                        success=False,
                        error_message=(
                            "SELL stop-loss is inside broker "
                            "stop/freeze distance"
                        ),
                    )

            if new_tp > 0:
                if new_tp >= tick.ask:
                    return None, OrderResult(
                        success=False,
                        error_message=(
                            "SELL take-profit must be below Ask"
                        ),
                    )

                if tick.ask - new_tp < stops_distance:
                    return None, OrderResult(
                        success=False,
                        error_message=(
                            "SELL take-profit is inside broker "
                            "stop distance"
                        ),
                    )

        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": int(ticket),
            "symbol": position.symbol,
            "magic": self.trading_config.magic_number,
            "sl": new_sl,
            "tp": new_tp,
        }

        return request, None

    def close_position(
        self,
        ticket: int,
        volume: Optional[float] = None,
    ) -> OrderResult:
        """Close all or part of a bot-owned position."""

        position, error = self._validate_owned_position(ticket)

        if error:
            return OrderResult(success=False, error_message=error)

        info = self._get_raw_symbol_info(position.symbol)

        if info is None:
            return OrderResult(
                success=False,
                error_message=(
                    "Could not retrieve broker volume specifications"
                ),
            )

        current_volume = Decimal(str(position.volume))

        if volume is None:
            close_volume = current_volume
        else:
            normalized = self._normalize_volume(volume, position.symbol)

            if normalized is None:
                return OrderResult(
                    success=False,
                    error_message=(
                        "Requested close volume violates broker "
                        "volume limits"
                    ),
                )

            close_volume = Decimal(str(normalized))

        if close_volume <= 0 or close_volume > current_volume:
            return OrderResult(
                success=False,
                error_message=(
                    "Close volume exceeds current position volume"
                ),
            )

        remaining = current_volume - close_volume
        minimum = Decimal(str(info.volume_min))

        if remaining > 0 and remaining < minimum:
            return OrderResult(
                success=False,
                error_message=(
                    "Partial close would leave less than broker minimum "
                    "volume. Close the full position or choose a smaller "
                    "close volume."
                ),
            )

        if remaining > 0 and floor_volume(remaining, minimum, info.volume_max, info.volume_step) != remaining:
            return OrderResult(False, error_message="Remaining position volume would violate broker volume step")

        close_type = (
            mt5.ORDER_TYPE_SELL
            if position.type == mt5.POSITION_TYPE_BUY
            else mt5.ORDER_TYPE_BUY
        )

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": int(ticket),
            "symbol": position.symbol,
            "volume": float(close_volume),
            "type": close_type,
            "magic": self.trading_config.magic_number,
            "comment": "SMC_BOT_CLOSE",
        }

        return self._dispatch_request(request)

    def delete_order(self, ticket: int) -> OrderResult:
        """Route cancellations through the same ownership check as raw requests."""
        return self._dispatch_request({
            "action": mt5.TRADE_ACTION_REMOVE, "order": ticket, "symbol": self._symbol_name,
        })

    def _owned_cancel_request(self, ticket):
        """Build a cancellation from freshly verified broker state."""

        try:
            orders = mt5.orders_get(ticket=int(ticket))
        except Exception as exc:
            logger.exception("Order query raised: %s", exc)
            return OrderResult(
                success=False,
                error_message=f"Order query failed: {exc}",
            )

        if orders is None:
            return OrderResult(
                success=False,
                error_message=(
                    f"Order query failed: {mt5.last_error()}"
                ),
            )

        if len(orders) == 0:
            return OrderResult(
                success=False,
                error_message="Pending order not found",
            )

        order = orders[0]

        if order.magic != self.trading_config.magic_number:
            return OrderResult(
                success=False,
                error_message="Pending order does not belong to this bot",
            )

        if not self._symbol_name or int(order.ticket) != int(ticket) or order.symbol != self._symbol_name:
            return OrderResult(
                success=False,
                error_message=(
                    "Pending order symbol does not match configured symbol"
                ),
            )

        request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(ticket),
            "symbol": order.symbol,
            "magic": self.trading_config.magic_number,
            "comment": "SMC_BOT_CANCEL",
        }

        return request

    # ---------------------------------------------------------
    # Connection health and shutdown
    # ---------------------------------------------------------

    def is_connected(self) -> bool:
        """FIX #3: verify terminal, account, AND account identity.

        If the terminal account switches mid-session, this returns False
        so the main loop pauses and the health check triggers a reconnect
        with the configured credentials.
        """

        if not self._initialized:
            return False

        terminal = mt5.terminal_info()
        account = mt5.account_info()

        if terminal is None or account is None:
            return False

        if int(account.login) != int(self.mt5_config.login):
            logger.error(
                "Connected account differs from configured login",
            )
            return False

        if str(account.server) != str(self.mt5_config.server):
            logger.error(
                "Connected server %r != configured server %r",
                account.server,
                self.mt5_config.server,
            )
            return False

        return True

    def reconnect(self) -> bool:
        if config.trading.mode == "LIVE":
            # Do not restore a previous operator grant across a terminal outage.
            live_session.revoke()
            self.shutdown()
            self._last_error = "LIVE connection lost; reconcile and authorize a new session"
            return False
        logger.warning("Attempting MT5 reconnection...")

        self.shutdown()

        for attempt in range(max(0, min(5, self.mt5_config.retry_attempts))):
            self._reconnect_attempts = attempt + 1

            logger.info(
                "Reconnection attempt %s/%s",
                attempt + 1,
                self.mt5_config.retry_attempts,
            )

            time.sleep(min(30, max(1, self.mt5_config.retry_delay) * 2**attempt))

            if self.initialize():
                logger.info("MT5 reconnection successful")
                return True

        logger.error("All MT5 reconnection attempts failed")
        return False

    def shutdown(self):
        if self._initialized:
            try:
                mt5.shutdown()
            except Exception:
                logger.exception("MT5 shutdown raised.")
                raise

        self._initialized = False
        self._account_info = None
        self._last_good_quote = None
        self._last_received_tick = self._last_processed_tick = None
        self._symbol_info = None
        self._symbol_name = None
        self.state = ConnectionState.DISCONNECTED

        logger.info("MT5 connection closed")

    def get_last_error(self) -> Optional[str]:
        return self._last_error


# Global MT5 connector instance
mt5_connector = MT5Connector()