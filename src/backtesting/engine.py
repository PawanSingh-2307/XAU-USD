
"""Genuine backtesting engine for SMC strategies using real MT5 data.

M-04 execution-cost model (see `assumptions_applied` at runtime):
- Spread: config.backtesting.spread_pips, converted to price via
  broker pip_size, applied as half-spread on each side of every fill.
- Slippage: config.backtesting.slippage_pips, applied adversely on
  entry and on stop-loss exits. Take-profit exits are assumed to be
  limit fills with no slippage.
- Tick economics: broker tick_size / tick_value from MT5 symbol info.
  P&L = price_delta * (tick_value / tick_size) * volume.
- Volume: risk-based, rounded DOWN to broker volume_step. Below
  volume_min -> trade skipped (fail-closed). Above volume_max ->
  capped at volume_max.
- Commission: config.backtesting.commission_per_lot, per side if
  commission_per_side, else once at close.
- Swap: applied at close only, as configured swap_long/short *
  volume * integer_days_held (usd_per_lot_per_day model).

Candle prices are treated as MID prices (bid = mid - half_spread,
ask = mid + half_spread). This matches the pre-existing convention.

N-H04 isolation:
- Every backtest owns its own data provider and analyzer instances.
- ContextVars route market-data and analyzer access to that run.
- The shared live market_data singleton is never monkeypatched.
- Strategy analysis runs once per backtest iteration.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field
from enum import Enum

import pandas as pd
import numpy as np

from src.config_loader import config
from src.database_manager import (
    db_manager,
    BacktestConfig,
    BacktestReport,
    BacktestTrade,
)
from src.backtesting.plans import ReplayPlans
from src.smc_context import historical_symbol
from src.mt5_connector import mt5_connector, MT5Connector
from src.market_data import (
    Candle,
    set_backtest_data_provider,
    reset_backtest_data_provider,
)
from src.smc_context import (
    set_smc_analyzer_context,
    reset_smc_analyzer_context,
)
from src.smc_strategy import (
    SMCEngine,
    SignalDirection,
    TradeSignal,
)
from src.backtesting.metrics import _calculate_sharpe, _calculate_sortino
from src.logger import get_logger

logger = get_logger(__name__)


class BacktestStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class BacktestPosition:
    ticket: int
    direction: str
    entry_price: float
    sl: float
    tp: float
    volume: float
    entry_time: datetime
    entry_index: int
    strategy: str
    risk_percent: float
    realized_r: float = 0.0
    closed: bool = False
    close_price: float = 0.0
    close_time: datetime = None
    close_reason: str = ""
    gross_profit: float = 0.0
    net_profit: float = 0.0
    spread_cost: float = 0.0
    commissions: float = 0.0
    financing: float = 0.0
    slippage_cost: float = 0.0
    entry_spread_pips: float = 0.0
    legs: list = field(default_factory=list)
    taken_levels: set = field(default_factory=set)

    def __post_init__(self):
        self.initial_sl = self.sl
        self.initial_volume = self.volume


@dataclass
class BacktestState:
    current_index: int
    current_time: datetime
    equity: float
    balance: float
    open_positions: List[BacktestPosition]
    closed_trades: List[BacktestTrade]
    daily_pl: float
    max_equity: float
    max_drawdown: float
    max_drawdown_pct: float
    daily_equity: dict = field(default_factory=dict)


class BacktestDataProvider:
    """N-H04: isolated data provider for a single backtest run.

    Implements the data-read interface that market_data consumers
    actually call. Never touches the live singleton's cache. Reads
    only from a per-run candles dictionary, sliced to the simulated
    clock.
    """

    def __init__(
        self,
        candles_by_tf: Dict[str, pd.DataFrame],
    ) -> None:
        self._candles = candles_by_tf
        self._current_time: Optional[datetime] = None

    def set_current_time(self, t: Optional[datetime]) -> None:
        self._current_time = t

    def _slice(self, timeframe: str) -> Optional[pd.DataFrame]:
        df = self._candles.get(timeframe)

        if df is None:
            return None

        if self._current_time is not None:
            return df.loc[:self._current_time]

        return df

    @staticmethod
    def _to_candle(row: pd.Series) -> Candle:
        return Candle(
            timestamp=row.name,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("tick_volume", 0.0)),
        )

    def get_candles(self, timeframe: str, count: int = 100):
        sliced = self._slice(timeframe)

        if sliced is None or sliced.empty or count <= 0:
            return []

        sliced = sliced.tail(count)
        from src.backtesting.history import MINUTES
        if self._current_time is not None and sliced.index[-1] + pd.Timedelta(minutes=MINUTES[timeframe]) > self._current_time:
            # M5 and resampled higher-timeframe rows contain their future
            # close/extrema. At decision time only their open is certain.
            sliced = sliced.copy()
            sliced.loc[sliced.index[-1], ["high", "low", "close"]] = sliced.iloc[-1]["open"]
            sliced.loc[sliced.index[-1], "tick_volume"] = 0

        return [
            self._to_candle(row)
            for _, row in sliced.iterrows()
        ]

    def is_current(self, timeframe, time, max_age):
        from src.backtesting.history import MINUTES
        df = self._candles.get(timeframe)
        if df is None: return False
        width = pd.Timedelta(minutes=MINUTES[timeframe])
        i = df.index.searchsorted(time-width,side="right")-1
        return i>=0 and time-(df.index[i]+width) < max_age*width

    def _closed(self, timeframe):
        from src.backtesting.history import MINUTES
        df = self._slice(timeframe)
        if df is None or df.empty:
            return df
        if self._current_time is None:
            return df.iloc[:-1]
        cutoff = self._current_time - pd.Timedelta(minutes=MINUTES[timeframe])
        return df.loc[:cutoff]

    def get_closed_candles(
        self,
        timeframe: str,
        count: int = 100,
    ):
        if count <= 0:
            return []

        sliced = self._closed(timeframe)

        if sliced is None or sliced.empty:
            return []

        sliced = sliced.tail(count)

        return [
            self._to_candle(row)
            for _, row in sliced.iterrows()
        ]

    def get_latest_closed_candle(self, timeframe: str):
        candles = self.get_closed_candles(timeframe, count=1)
        return candles[0] if candles else None

    def calculate_atr(
        self,
        timeframe: str,
        period: int = 14,
    ):
        sliced = self._closed(timeframe)

        if sliced is None or sliced.empty or period <= 0:
            return None

        # Exclude the forming candle to match the live closed-candle
        # convention used for ATR-derived stop sizing.

        if len(sliced) < period + 1:
            return None

        high = sliced["high"].values
        low = sliced["low"].values
        close = sliced["close"].values

        tr1 = high[1:] - low[1:]
        tr2 = np.abs(high[1:] - close[:-1])
        tr3 = np.abs(low[1:] - close[:-1])

        true_range = np.maximum(
            np.maximum(tr1, tr2),
            tr3,
        )

        return float(np.mean(true_range[-period:]))


class BacktestEngine:
    """Main backtesting engine."""

    def __init__(self, config_id: Optional[int] = None):
        self.config_id = config_id
        self.backtest_config = config.backtesting
        self.trading_config = config.trading
        self.risk_config = config.risk
        self.management = config.trade_management

        self.candles: Dict[str, pd.DataFrame] = {}
        self.current_state: Optional[BacktestState] = None
        self.status = BacktestStatus.PENDING
        self.progress = 0.0
        self.report: Optional[BacktestReport] = None
        self.ticks = None
        self.persist_report = True
        self.trades: List[BacktestTrade] = []
        self._ticket_counter = 1000000

        # M-04: broker-aware economics; populated at run_backtest start.
        self._broker_spec: Optional[Dict[str, Any]] = None
        self._cost_config: Optional[Dict[str, Any]] = None

        # N-H04: state owned exclusively by this backtest run.
        self._backtest_provider: Optional[BacktestDataProvider] = None
        self._backtest_analyzers: Dict[str, Any] = {}

        self.assumptions_applied: Dict[str, Any] = {}

        # Legacy fields retained for compatibility.
        self.point_value = 0.01
        self.pip_value = 0.1

    # ------------------------------------------------------------------
    # M-04: broker spec and cost configuration
    # ------------------------------------------------------------------

    def _load_broker_spec(self) -> Optional[Dict[str, Any]]:
        """Load and validate broker symbol spec. None = fail closed."""
        try:
            info = historical_symbol.get() or mt5_connector.get_symbol_info()
        except Exception:
            logger.exception(
                "Broker spec lookup raised; backtest cannot proceed."
            )
            return None

        if info is None:
            logger.error(
                "Broker symbol spec unavailable; refusing to run "
                "backtest with hardcoded fallback economics."
            )
            return None

        try:
            tick_size = float(info.tick_size)
            tick_value = float(info.tick_value)
            contract_size = float(info.contract_size)
            volume_min = float(info.volume_min)
            volume_max = float(info.volume_max)
            volume_step = float(info.volume_step)
            point = float(info.point)
            swap_long = float(info.swap_long)
            swap_short = float(info.swap_short)
            pip_size = float(MT5Connector.pip_size_for(info))
        except (TypeError, ValueError, AttributeError) as exc:
            logger.error(
                "Broker spec has non-numeric fields: %s",
                exc,
            )
            return None

        if (
            not all(np.isfinite(x) for x in (tick_size, tick_value, contract_size, volume_min, volume_max, volume_step, point, swap_long, swap_short, pip_size))
            or tick_size <= 0
            or tick_value <= 0
            or contract_size <= 0
        ):
            logger.error(
                "Broker spec invalid: tick_size=%s tick_value=%s "
                "contract_size=%s",
                tick_size,
                tick_value,
                contract_size,
            )
            return None

        if (
            volume_min <= 0
            or volume_step <= 0
            or volume_max < volume_min
        ):
            logger.error(
                "Broker spec invalid: volume_min=%s volume_step=%s "
                "volume_max=%s",
                volume_min,
                volume_step,
                volume_max,
            )
            return None

        if pip_size <= 0 or point <= 0:
            logger.error(
                "Broker spec invalid: pip_size=%s point=%s",
                pip_size,
                point,
            )
            return None

        return {
            "tick_size": tick_size,
            "tick_value": tick_value,
            "contract_size": contract_size,
            "volume_min": volume_min,
            "volume_max": volume_max,
            "volume_step": volume_step,
            "point": point,
            "pip_size": pip_size,
            "swap_long": swap_long,
            "swap_short": swap_short,
        }

    def _load_cost_config(
        self,
        bt_config: BacktestConfig,
    ) -> Dict[str, Any]:
        """Read cost params from the per-backtest DB row, falling back
        to config.backtesting defaults from yaml."""

        def _pick(
            name: str,
            default: Any,
            numeric: bool = True,
        ) -> Any:
            value = getattr(bt_config, name, None)

            if value is None:
                value = getattr(
                    self.backtest_config,
                    name,
                    default,
                )

            if numeric:
                return self._coerce_non_negative(value, default)

            return value if value is not None else default

        commission_per_side_raw = getattr(
            bt_config,
            "commission_per_side",
            None,
        )

        if commission_per_side_raw is None:
            commission_per_side_raw = getattr(
                self.backtest_config,
                "commission_per_side",
                True,
            )

        swap_enabled_raw = getattr(
            bt_config,
            "swap_enabled",
            None,
        )

        if swap_enabled_raw is None:
            swap_enabled_raw = getattr(
                self.backtest_config,
                "swap_enabled",
                True,
            )

        swap_unit_raw = getattr(
            bt_config,
            "swap_unit",
            None,
        )

        if swap_unit_raw is None:
            swap_unit_raw = getattr(
                self.backtest_config,
                "swap_unit",
                "usd_per_lot_per_day",
            )

        swap_unit = str(swap_unit_raw).strip().lower()

        if swap_unit not in (
            "none",
            "usd_per_lot_per_day",
        ):
            logger.warning(
                "Unknown swap_unit=%r; falling back to "
                "'usd_per_lot_per_day'.",
                swap_unit_raw,
            )
            swap_unit = "usd_per_lot_per_day"

        return {
            "spread_pips": _pick("spread_pips", 2.0),
            "slippage_pips": _pick("slippage_pips", 1.0),
            "commission_per_lot": _pick(
                "commission_per_lot",
                7.0,
            ),
            "commission_per_side": bool(
                commission_per_side_raw
            ),
            "swap_enabled": bool(swap_enabled_raw),
            "swap_unit": swap_unit,
        }

    @staticmethod
    def _coerce_non_negative(
        value: Any,
        default: float,
    ) -> float:
        """Return finite non-negative float, else default."""
        try:
            result = float(value)
        except (TypeError, ValueError):
            return float(default)

        if not np.isfinite(result) or result < 0:
            return float(default)

        return result

    def _build_backtest_analyzers(self) -> Dict[str, Any]:
        """N-H04: create fresh analyzer instances for this backtest.

        Each analyzer owns its own cache. These instances are exposed
        to the strategy engine through the analyzer ContextVar.
        """

        from src.market_structure import MarketStructureAnalyzer
        from src.liquidity import LiquidityAnalyzer
        from src.order_blocks import OrderBlockAnalyzer
        from src.fair_value_gaps import FVGAnalyzer
        from src.premium_discount import PremiumDiscountAnalyzer

        return {
            "market_structure": MarketStructureAnalyzer(),
            "liquidity": LiquidityAnalyzer(),
            "order_blocks": OrderBlockAnalyzer(),
            "fair_value_gaps": FVGAnalyzer(),
            "premium_discount": PremiumDiscountAnalyzer(),
        }

    # ------------------------------------------------------------------
    # M-04: P&L, volume, entry/exit costs, swap
    # ------------------------------------------------------------------

    def _pl_per_lot_per_price(self) -> float:
        """USD P&L per 1.0 lot per 1.0 price unit, from broker spec."""
        spec = self._broker_spec
        return spec["tick_value"] / spec["tick_size"]

    def _calculate_gross_pl(
        self,
        direction: str,
        entry_price: float,
        exit_price: float,
        volume: float,
    ) -> float:
        """Gross P&L using broker tick economics."""
        delta = (
            exit_price - entry_price
            if direction == "BUY"
            else entry_price - exit_price
        )

        return (
            delta
            * self._pl_per_lot_per_price()
            * volume
        )

    def _calculate_volume(
        self,
        risk_amount: float,
        sl_distance: float,
    ) -> Optional[float]:
        """Risk-based volume, floor-rounded to broker volume_step.

        Returns None when the risk budget cannot afford volume_min.
        Caps at volume_max when raw_volume would exceed the limit.
        """
        spec = self._broker_spec

        if spec is None:
            return None

        if sl_distance <= 0 or risk_amount <= 0:
            return None

        pl_per_lot_at_sl = (
            sl_distance * self._pl_per_lot_per_price()
        )

        if pl_per_lot_at_sl <= 0:
            return None

        raw_volume = risk_amount / pl_per_lot_at_sl

        from src.broker_grid import floor_volume
        volume = floor_volume(raw_volume, spec["volume_min"], spec["volume_max"], spec["volume_step"])
        return None if volume is None else float(volume)

    def _apply_entry_costs(
        self,
        side: str,
        signal_price: float,
    ) -> float:
        """Adverse entry fill: half-spread + slippage."""
        spec = self._broker_spec
        cost = self._cost_config
        pip_size = spec["pip_size"]

        half_spread = (
            cost["spread_pips"] * pip_size / 2.0
        )
        slippage = cost["slippage_pips"] * pip_size

        if side == "BUY":
            return signal_price + half_spread + slippage

        return signal_price - half_spread - slippage

    def _apply_exit_costs(
        self,
        side: str,
        exit_price: float,
        is_limit: bool,
    ) -> float:
        """Adverse exit fill. Limit exits (TP) get no slippage."""
        spec = self._broker_spec
        cost = self._cost_config
        pip_size = spec["pip_size"]

        slippage = (
            0.0
            if is_limit
            else cost["slippage_pips"] * pip_size
        )

        if side == "BUY":
            return exit_price - slippage

        return exit_price + slippage

    def _apply_swap(
        self,
        direction: str,
        volume: float,
        entry_time: datetime,
        close_time: datetime,
    ) -> float:
        """Swap P&L (USD). Zero when disabled or model unsupported."""
        cost = self._cost_config
        spec = self._broker_spec

        if (
            not cost["swap_enabled"]
            or cost["swap_unit"] == "none"
        ):
            return 0.0

        if entry_time is None or close_time is None:
            return 0.0

        days_held = max(
            0,
            (close_time - entry_time).days,
        )

        weights = getattr(self, "swap_weights", None)
        if weights is not None:
            shift = timedelta(hours=self.risk_config.broker_day_rollover_hour_utc)
            first = (entry_time-shift).date()
            last = (close_time-shift).date()
            days_held = sum(weights[(first+timedelta(days=i)).weekday()]
                            for i in range(1,(last-first).days+1))
        if days_held <= 0:
            return 0.0

        rate = (
            spec["swap_long"]
            if direction == "BUY"
            else spec["swap_short"]
        )

        return float(rate) * volume * days_held

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def load_data(
        self,
        symbol: str,
        timeframes: List[str],
        start_date: datetime,
        end_date: datetime,
    ) -> bool:
        """Load genuine historical data from MT5 and resample."""
        logger.info(
            "Loading historical data for %s from %s to %s",
            symbol,
            start_date,
            end_date,
        )

        if symbol != self.trading_config.symbol:
            raise ValueError("Backtest symbol must match the exact configured contract")
        if not mt5_connector.is_connected():
            if not mt5_connector.initialize():
                logger.error(
                    "Cannot load backtest data: MT5 not connected."
                )
                return False

        tf_minutes = 5

        rates = mt5_connector.get_rates_range(
            tf_minutes,
            start_date,
            end_date,
        )

        if rates is None or len(rates) < 100:
            logger.error(
                "Insufficient historical data returned from MT5."
            )
            return False

        df = pd.DataFrame(rates)
        df.set_index("time", inplace=True)

        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")

        logger.info(
            "Loaded %d base M5 candles.",
            len(df),
        )

        from src.backtesting.history import aggregate, validate
        cutoff = pd.Timestamp(end_date)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        df = df[df.index + pd.Timedelta(minutes=5) <= min(pd.Timestamp.now(tz="UTC"), cutoff)]
        validate(df, "m5")
        self.candles = {tf: aggregate(df, "m5", tf) for tf in timeframes}

        return True

    # ------------------------------------------------------------------
    # Backtest loop
    # ------------------------------------------------------------------

    def run_backtest(
        self,
        config: BacktestConfig,
    ) -> BacktestReport:
        self.status = BacktestStatus.RUNNING
        self.progress = 0.0

        # M-04: load broker spec before anything else.
        # Fail closed if unavailable.
        self._broker_spec = self._load_broker_spec()

        if self._broker_spec is None:
            logger.error(
                "Backtest aborted: broker symbol spec unavailable. "
                "M-04 refuses to model costs with hardcoded fallbacks."
            )
            self.status = BacktestStatus.FAILED
            return self._create_failed_report(config)

        self.pip_value = self._broker_spec["pip_size"]
        self.point_value = self._broker_spec["point"]

        self._cost_config = self._load_cost_config(config)

        self.assumptions_applied = {
            "entry_trigger": "observed bid/ask" if self.ticks is not None else "sampled bar open bid/ask; intrabar touches skipped",
            "limitations": "No broker queue, partial-fill liquidity, network outages or unsampled intrabar path. Margin and financing depend on supplied historical terms.",
            "management": "partial exits, break-even and trailing sampled at close; next-bar stops",
            "ambiguous_exit": "stop first",
            "spread_model": "half_per_side",
            "spread_pips": self._cost_config["spread_pips"],
            "slippage_model": "entry_and_sl_exit",
            "slippage_pips": self._cost_config["slippage_pips"],
            "commission_per_lot": (
                self._cost_config["commission_per_lot"]
            ),
            "commission_per_side": (
                self._cost_config["commission_per_side"]
            ),
            "volume_rounding": "floor_to_step",
            "volume_below_min": "skip_trade",
            "volume_above_max": "cap_at_max",
            "swap_model": (
                self._cost_config["swap_unit"]
                if self._cost_config["swap_enabled"]
                else "none"
            ),
            "candle_basis": "mid",
            "pip_size": self.pip_value,
            "point": self.point_value,
            "tick_size": self._broker_spec["tick_size"],
            "tick_value": self._broker_spec["tick_value"],
            "contract_size": self._broker_spec["contract_size"],
        }

        self.assumptions_applied["minimum_signal_delay_seconds"] = getattr(self,"delay_seconds",0)
        if self.ticks is not None:
            self.assumptions_applied.update(entry_trigger="ordered bid/ask ticks",spread_model="observed tick spread",
                    management="re-evaluate at each observed quote",ambiguous_exit="observed quote order")
        self.assumptions_applied["financing"] = ("declared cash rates at broker-day boundaries" if getattr(self,"swap_weights",None) else "fixed rates per completed 24h holding period")
        logger.info(
            "Backtest assumptions: %s",
            self.assumptions_applied,
        )
        logger.info(
            "Starting backtest: %s",
            config.name,
        )

        try:
            self.current_state = BacktestState(
                current_index=0,
                current_time=config.start_date,
                equity=config.initial_balance,
                balance=config.initial_balance,
                open_positions=[],
                closed_trades=[],
                daily_pl=0.0,
                max_equity=config.initial_balance,
                max_drawdown=0.0,
                max_drawdown_pct=0.0,
            )

            # Reset per-run collections in case this engine instance
            # is reused.
            self.trades = []
            self._day, self._day_fills, self._halted = None, 0, False
            self.plans = ReplayPlans(self.trading_config.pending_expiry_hours, getattr(self,"delay_seconds",0))
            self._ticket_counter = 1000000

            primary_tf = "m5"
            df = self.candles.get(primary_tf)

            if df is None or df.empty:
                logger.error("No candle data for backtest.")
                self.status = BacktestStatus.FAILED
                raise ValueError("Missing or insufficient historical candle data.")

            end = pd.Timestamp(config.end_date)
            if df.index.tz is not None and end.tzinfo is None:
                end = end.tz_localize("UTC")
            df = df[df.index + pd.Timedelta(minutes=5) <= end]
            total_candles = len(df)
            lookback = 100

            if total_candles <= lookback:
                logger.error(
                    "Insufficient M5 candles: %d available, "
                    "%d required for lookback.",
                    total_candles,
                    lookback,
                )
                self.status = BacktestStatus.FAILED
                raise ValueError("Missing or insufficient historical candle data.")

            smc_engine = SMCEngine()
            smc_engine.strategies = [s for s in smc_engine.strategies if s in config.strategies]
            from src.session_filter import SessionFilter
            schedule = SessionFilter()
            from src.config_loader import config as application
            self.max_age_bars = application.data.max_candle_age_bars
            self.required_frames = tuple(set(smc_engine.frames.values()))

            # N-H04: construct a private data provider and fresh
            # analyzer bundle for this backtest.
            self._backtest_provider = BacktestDataProvider(
                self.candles
            )
            self._backtest_analyzers = (
                self._build_backtest_analyzers()
            )

            # Install the backtest data context first, then analyzer
            # context. Always reset in reverse order, including when
            # the loop raises an exception.
            token_data = set_backtest_data_provider(
                self._backtest_provider
            )

            try:
                token_ctx = set_smc_analyzer_context(
                    self._backtest_analyzers
                )

                try:
                    left = pd.Timestamp(config.start_date)
                    if df.index.tz is not None and left.tzinfo is None:
                        left = left.tz_localize("UTC")
                    start = max(lookback, df.index.searchsorted(left))
                    if start >= total_candles:
                        raise ValueError("No evaluable completed bars in requested range")
                    for i in range(start, total_candles):
                        self.current_state.current_index = i
                        self.progress = 100 * (i-start) / max(1,total_candles-start)
                        for first, current_time, current_candle, spread in self._events(df,i):
                            self._cost_config["spread_pips"] = spread
                            self.current_state.current_time = current_time
                            self._backtest_provider.set_current_time(current_time)
                            opening = float(current_candle["open"])
                            half = spread * self.pip_value / 2
                            self._update_equity({"close": opening})
                            self._update_drawdown()
                            day = current_time.astimezone(timezone.utc).date()
                            if day != self._day:
                                self._day, self._day_fills = day, 0
                                self._day_equity = self.current_state.balance
                                self.current_state.daily_pl = 0.0
                            eligible = any(schedule.is_active_at(name,current_time) for name in config.sessions)
                            fresh = all(self._backtest_provider.is_current(tf, current_time, self.max_age_bars)
                                        for tf in self.required_frames)
                            eligible = eligible and fresh
                            if first and eligible:
                                self._check_signals(df,i,smc_engine,config,book=self.plans,decision_time=current_time)
                            for key, signal in self.plans.triggers(current_time,opening-half,opening+half,
                                                                  smc_engine,eligible):
                                reason = self._admission(config, signal)
                                before = len(self.current_state.open_positions)
                                if not reason:
                                    reason = self._execute_signal(signal,current_candle,current_time,config)
                                filled = len(self.current_state.open_positions) > before
                                self._day_fills += int(filled)
                                self.plans.record(key,current_time,"FILLED" if filled else "REJECTED",
                                                  "executable quote" if filled else reason or "size or fill geometry")
                            # OHLC extremes are observed during the interval, close-based
                            # management only at its end. Ticks use their original time.
                            last_time = current_time if self.ticks is not None else current_time+pd.Timedelta(minutes=5,microseconds=-1)
                            self._check_exits(current_candle,last_time,config)
                            self._update_equity(current_candle)
                            self._update_drawdown()
                            last_candle = current_candle

                finally:
                    reset_smc_analyzer_context(token_ctx)

            finally:
                reset_backtest_data_provider(token_data)

            # Contexts are no longer active after this point.
            self._close_all_positions(
                last_candle,
                last_time,
                config,
            )

            self._update_equity(last_candle)
            self._update_drawdown()
            self.report = self._generate_report(config)
            self.status = BacktestStatus.COMPLETED
            self.progress = 100.0

            logger.info(
                "Backtest completed: %.2f profit, %d trades",
                self.report.net_profit,
                self.report.total_trades,
            )

            return self.report

        except Exception as exc:
            logger.exception(
                "Backtest failed: %s",
                exc,
            )
            self.status = BacktestStatus.FAILED
            raise

        finally:
            # Release references to run-specific context objects.
            # The ContextVar tokens have already been reset above.
            self._backtest_provider = None
            self._backtest_analyzers = {}

    # ------------------------------------------------------------------
    # Equity, exits, entries
    # ------------------------------------------------------------------

    def _events(self, df, index):
        when = df.index[index]
        if self.ticks is None:
            yield True, when, df.iloc[index], self._cost_config["spread_pips"]
            return
        left, right = self.ticks.index.searchsorted([when, when+pd.Timedelta(minutes=5)])
        if left == right:
            raise ValueError("No observed quotes in execution bar")
        for n,row in enumerate(self.ticks.iloc[left:right].itertuples()):
            mid = (row.bid+row.ask)/2
            yield n==0,row.Index,dict.fromkeys(("open","high","low","close"),mid),(row.ask-row.bid)/self.pip_value

    def _admission(self, cfg, signal=None):
        state, caps = self.current_state, self.risk_config
        if self._halted or state.max_drawdown_pct >= min(caps.max_account_drawdown_percent,self.trading_config.max_drawdown_percent):
            self._halted = True
            return "simulation drawdown stop latched"
        equity = state.equity
        if not 0 < equity < np.inf or not 0 < cfg.risk_percent <= caps.max_risk_percent:
            return "invalid equity or per-trade risk"
        if self._cost_config["spread_pips"] > self.management.max_spread_pips:
            return "spread exceeds entry limit"
        if len(state.open_positions) >= min(caps.max_open_positions,self.trading_config.max_positions):
            return "position limit"
        if self._day_fills >= self.trading_config.max_daily_trades:
            return "daily trade limit"
        if max(-state.daily_pl,self._day_equity-equity) >= self._day_equity * min(
                caps.daily_loss_limit_percent,self.trading_config.max_daily_loss_percent)/100:
            return "daily loss limit"
        held = sum(max(0,(p.entry_price-p.sl)*(1 if p.direction=="BUY" else -1))*p.volume
                   for p in state.open_positions)*self._pl_per_lot_per_price()
        if held+equity*cfg.risk_percent/100 > equity*caps.max_total_open_risk_percent/100:
            return "aggregate risk limit"
        from src.config_loader import config as settings
        policy = settings.portfolio_policy
        if policy.get("daily_profit_percent") and equity-self._day_equity >= self._day_equity*policy["daily_profit_percent"]/100:
            return "daily profit limit"
        if policy.get("symbol_risk_percent") and held+equity*cfg.risk_percent/100 > equity*policy["symbol_risk_percent"]/100:
            return "symbol risk limit"
        if signal is not None:
            direction_cap = policy.get("direction_risk_percent")
            if direction_cap is not None:
                same = sum(max(0,(p.entry_price-p.sl)*(1 if p.direction=="BUY" else -1))*p.volume
                           for p in state.open_positions if p.direction==signal.direction.value)*self._pl_per_lot_per_price()
                if same+equity*cfg.risk_percent/100 > equity*direction_cap/100:
                    return "direction risk limit"
            cap = policy.get("strategy_per_trade_percent", {}).get(signal.strategy.value)
            if cap is not None and cfg.risk_percent > cap:
                return "strategy risk limit"
        losses = min(caps.max_consecutive_losses,self.trading_config.max_consecutive_losses)
        if len(self.trades)>=losses and all(t.net_profit<0 for t in self.trades[-losses:]):
            return "consecutive loss limit"
        return None

    def _update_equity(
        self,
        current_candle: pd.Series,
    ):
        spec = self._broker_spec
        cost = self._cost_config

        if spec is None or cost is None:
            return

        pip_size = spec["pip_size"]
        half_spread = (
            cost["spread_pips"] * pip_size / 2.0
        )
        pl_per_lot = self._pl_per_lot_per_price()

        mid = float(current_candle["close"])
        bid = mid - half_spread
        ask = mid + half_spread

        floating_pl = 0.0

        for pos in self.current_state.open_positions:
            if pos.direction == "BUY":
                delta = bid - pos.entry_price
            else:
                delta = pos.entry_price - ask

            floating_pl += (
                delta * pl_per_lot * pos.volume
            )

        self.current_state.equity = (
            self.current_state.balance + floating_pl
        )

    def _check_exits(
        self,
        current_candle: pd.Series,
        current_time: datetime,
        config: BacktestConfig,
    ):
        spec = self._broker_spec
        cost = self._cost_config

        if spec is None or cost is None:
            return

        pip_size = spec["pip_size"]
        half_spread = (
            cost["spread_pips"] * pip_size / 2.0
        )
        high = float(current_candle["high"])
        low = float(current_candle["low"])

        # Candle treated as mid; derive bid/ask quotes from mid.
        bid_high = high - half_spread
        bid_low = low - half_spread
        ask_high = high + half_spread
        ask_low = low + half_spread

        remaining = []

        for pos in self.current_state.open_positions:
            exit_fill: Optional[float] = None
            exit_reason = ""

            if pos.direction == "BUY":
                if bid_low <= pos.sl:
                    exit_fill = self._apply_exit_costs(
                        "BUY",
                        min(pos.sl, float(current_candle["open"]) - half_spread),
                        is_limit=False,
                    )
                    exit_reason = "SL"

                elif bid_high >= pos.tp:
                    exit_fill = self._apply_exit_costs(
                        "BUY",
                        pos.tp,
                        is_limit=True,
                    )
                    exit_reason = "TP"

            else:
                if ask_high >= pos.sl:
                    exit_fill = self._apply_exit_costs(
                        "SELL",
                        max(pos.sl, float(current_candle["open"]) + half_spread),
                        is_limit=False,
                    )
                    exit_reason = "SL"

                elif ask_low <= pos.tp:
                    exit_fill = self._apply_exit_costs(
                        "SELL",
                        pos.tp,
                        is_limit=True,
                    )
                    exit_reason = "TP"

            if exit_fill is None:
                quote = float(current_candle["close"]) + (-half_spread if pos.direction == "BUY" else half_spread)
                self._manage_at_close(pos, quote, current_time)
                remaining.append(pos)
                continue

            pos.close_price = exit_fill
            pos.close_time = current_time
            pos.close_reason = exit_reason

            self._realize_leg(pos, exit_fill, pos.volume, current_time)
            trade = self._position_to_trade(pos)

            self.current_state.closed_trades.append(trade)
            self.trades.append(trade)

        self.current_state.open_positions = remaining

    def _realize_leg(self, pos, price, volume, when):
        cost = self._cost_config
        gross = self._calculate_gross_pl(pos.direction, pos.entry_price, price, volume)
        commission = volume * cost["commission_per_lot"] * (2 if cost["commission_per_side"] else 1)
        swap = self._apply_swap(pos.direction, volume, pos.entry_time, when)
        net = gross - commission + swap
        pos.commissions += commission
        pos.financing += swap
        pos.slippage_cost += (1 if pos.close_reason=="TP" else 2)*cost["slippage_pips"]*self._broker_spec["pip_size"]*volume*self._pl_per_lot_per_price()
        pos.legs.append(dict(time=when,price=price,volume=volume,net=net,reason=pos.close_reason or "PARTIAL_TP"))
        pos.spread_cost += (cost["spread_pips"]+pos.entry_spread_pips)/2 * self._broker_spec["pip_size"] * self._pl_per_lot_per_price() * volume
        pos.gross_profit += gross
        pos.net_profit += net
        initial_risk = abs(pos.entry_price - pos.initial_sl) * self._pl_per_lot_per_price() * pos.initial_volume
        pos.realized_r = pos.gross_profit / initial_risk if initial_risk else 0.0
        self.current_state.balance += net
        self.current_state.daily_pl += net
        pos.volume = round(pos.volume - volume, 10)

    def _manage_at_close(self, pos, quote, when):
        # All intrabar exits have been evaluated. A stop tightened here
        # is first eligible on the following bar.
        cfg = self.management
        side = 1 if pos.direction == "BUY" else -1
        risk = abs(pos.entry_price - pos.initial_sl)
        if risk <= 0:
            return
        r = side * (quote - pos.entry_price) / risk
        pip = self._broker_spec["pip_size"]
        candidates = []
        if cfg.break_even_enabled and r >= cfg.break_even_trigger_r:
            candidates.append(pos.entry_price + side * cfg.break_even_buffer_pips * pip)
        if cfg.trailing_stop_enabled and r >= cfg.trailing_stop_start_r:
            candidates.append(quote - side * cfg.trailing_stop_step_pips * pip)
        for stop in candidates:
            history = historical_symbol.get()
            minimum = max(history.stops_level,history.freeze_level)*history.point if history else 0
            if side * (stop - pos.sl) > 0 and side * (quote - stop) > minimum:
                pos.sl = stop
        if cfg.partial_tp_enabled:
            step = Decimal(str(self._broker_spec["volume_step"]))
            minimum = self._broker_spec["volume_min"]
            for level in cfg.partial_tp_levels:
                target, fraction = float(level["r"]), float(level["percent"])
                if fraction > 1:
                    fraction /= 100
                if target in pos.taken_levels or target > r or not 0 < fraction < 1:
                    continue
                units = Decimal(str(pos.initial_volume)) * Decimal(str(fraction)) / step
                volume = float(units.to_integral_value(rounding=ROUND_DOWN) * step)
                if volume < minimum or round(pos.volume - volume, 10) < minimum:
                    continue
                price = self._apply_exit_costs(pos.direction, quote, is_limit=False)
                self._realize_leg(pos, price, volume, when)
                pos.taken_levels.add(target)

    def _check_signals(
        self,
        df_m5: pd.DataFrame,
        current_index: int,
        smc_engine: SMCEngine,
        config: BacktestConfig,
        *, book=None, decision_time=None,
    ):
        """Run SMC analysis once using this backtest's isolated context.

        N-H04: run_backtest installs the data-provider and analyzer
        ContextVars before this method is called. The strategy engine
        resolves analyzer proxies through that context.

        This method must never monkeypatch methods on the shared
        market_data singleton or execute strategy analysis twice.
        """
        current_time = df_m5.index[current_index] if decision_time is None else decision_time

        if self._backtest_provider is None:
            logger.error(
                "N-H04: _check_signals called without an isolated "
                "data provider; refusing to analyze."
            )
            return

        # Advance only this backtest's simulated data clock.
        self._backtest_provider.set_current_time(current_time)

        try:
            # Exactly one strategy analysis for this candle.
            signals = smc_engine.analyze_all_strategies()

        except Exception:
            if historical_symbol.get() is not None:
                raise
            logger.exception(
                "N-H04: backtest strategy analysis failed; "
                "iteration skipped."
            )
            return

        if not signals:
            return

        if book is not None:
            for sig in signals:
                book.offer(sig,current_time)
            return

        current_candle = df_m5.iloc[current_index]

        opening = float(current_candle["open"])
        for sig in signals:
            try:
                half_spread = self._cost_config["spread_pips"] * self._broker_spec["pip_size"] / 2
                buy = sig.direction == SignalDirection.BUY
                reached = (opening + half_spread <= sig.entry_price if buy
                           else opening - half_spread >= sig.entry_price)
                if reached:
                    self._execute_signal(
                        sig,
                        current_candle,
                        current_time,
                        config,
                    )

            except (TypeError, ValueError, AttributeError):
                logger.exception(
                    "N-H04: invalid strategy signal; "
                    "skipping this signal."
                )

    def _execute_signal(
        self,
        sig: TradeSignal,
        current_candle: pd.Series,
        current_time: datetime,
        config: BacktestConfig,
    ):
        spec = self._broker_spec
        cost = self._cost_config

        if spec is None or cost is None:
            logger.error(
                "Cannot execute signal: broker spec/cost config "
                "not loaded. Signal %s %s dropped.",
                sig.direction.value,
                sig.strategy.value,
            )
            return

        max_pos = int(self.trading_config.max_positions)

        if len(self.current_state.open_positions) >= max_pos:
            logger.debug(
                "Backtest: skipping signal %s %s; max_positions=%d "
                "already reached.",
                sig.direction.value,
                sig.strategy.value,
                max_pos,
            )
            return

        equity = self.current_state.equity
        risk_amount = equity * (
            config.risk_percent / 100
        )

        # M-04: fill price includes spread half + slippage.
        fill_price = self._apply_entry_costs(
            sig.direction.value,
            float(current_candle["open"]),
        )

        # Actual risk distance from fill to signal SL.
        if sig.direction == SignalDirection.BUY:
            sl_distance = fill_price - sig.sl_price
        else:
            sl_distance = sig.sl_price - fill_price

        reward = (sig.tp_price - fill_price) * (1 if sig.direction == SignalDirection.BUY else -1)
        if sl_distance <= 0 or reward <= 0 or reward < sl_distance * config.min_risk_reward:
            logger.debug(
                "Backtest: signal %s %s rejected; fill vs SL "
                "geometry invalid (fill=%.5f sl=%.5f).",
                sig.direction.value,
                sig.strategy.value,
                fill_price,
                sig.sl_price,
            )
            return

        volume = self._calculate_volume(
            risk_amount,
            sl_distance,
        )

        if volume is None:
            logger.debug(
                "Backtest: signal %s %s skipped; risk budget %.2f "
                "cannot afford broker volume_min=%.4f at "
                "sl_distance=%.5f.",
                sig.direction.value,
                sig.strategy.value,
                risk_amount,
                spec["volume_min"],
                sl_distance,
            )
            return

        spec_info = historical_symbol.get()
        if spec_info is not None:
            distance = max(spec_info.stops_level, spec_info.freeze_level) * spec_info.point
            side = 1 if sig.direction == SignalDirection.BUY else -1
            quote = float(current_candle["open"])-side*cost["spread_pips"]*self.pip_value/2
            if min((quote-sig.sl_price)*side,(sig.tp_price-quote)*side) < distance:
                return "broker distance limit"
            per_lot = spec_info.margin_per_lot
            linear = getattr(spec_info, "linear_margin", None)
            if linear:
                # Single-symbol simulation. Value existing and new lots at the same
                # current mark; retain the reviewed broker minimum under all scenarios.
                per_lot = max(per_lot, fill_price * spec_info.contract_size
                              * linear["quote_to_account"] / linear["leverage"])
            used = sum(p.volume for p in self.current_state.open_positions)*per_lot
            from src.config_loader import config as settings
            free_floor = equity * (settings.portfolio_policy.get("min_free_margin_percent") or 0)/100
            if used + volume*per_lot > equity-free_floor:
                return "insufficient modeled margin"

        pos = BacktestPosition(
            ticket=self._ticket_counter,
            entry_spread_pips=cost["spread_pips"],
            direction=sig.direction.value,
            entry_price=fill_price,
            sl=sig.sl_price,
            tp=sig.tp_price,
            volume=volume,
            entry_time=current_time,
            entry_index=self.current_state.current_index,
            strategy=sig.strategy.value,
            risk_percent=config.risk_percent,
        )

        self._ticket_counter += 1
        self.current_state.open_positions.append(pos)

    def _close_all_positions(
        self,
        last_candle: pd.Series,
        last_time: datetime,
        config: BacktestConfig,
    ):
        spec = self._broker_spec
        cost = self._cost_config

        if spec is None or cost is None:
            return

        pip_size = spec["pip_size"]
        half_spread = (
            cost["spread_pips"] * pip_size / 2.0
        )
        mid = float(last_candle["close"])
        bid = mid - half_spread
        ask = mid + half_spread

        for pos in self.current_state.open_positions:
            if pos.direction == "BUY":
                exit_fill = self._apply_exit_costs(
                    "BUY",
                    bid,
                    is_limit=False,
                )
            else:
                exit_fill = self._apply_exit_costs(
                    "SELL",
                    ask,
                    is_limit=False,
                )

            pos.close_price = exit_fill
            pos.close_time = last_time
            pos.close_reason = "END_OF_BACKTEST"

            self._realize_leg(pos, exit_fill, pos.volume, last_time)
            trade = self._position_to_trade(pos)

            self.current_state.closed_trades.append(trade)
            self.trades.append(trade)

        self.current_state.open_positions = []

    def _position_to_trade(
        self,
        pos: BacktestPosition,
    ) -> BacktestTrade:
        trade = BacktestTrade(
            report_id=0,
            ticket=pos.ticket,
            direction=pos.direction,
            entry_time=pos.entry_time,
            exit_time=pos.close_time or pos.entry_time,
            entry_price=pos.entry_price,
            exit_price=pos.close_price or pos.entry_price,
            sl=pos.initial_sl,
            tp=pos.tp,
            volume=pos.initial_volume,
            risk_percent=pos.risk_percent,
            realized_r=pos.realized_r,
            gross_profit=pos.gross_profit,
            net_profit=pos.net_profit,
            strategy=pos.strategy,
            exit_reason=pos.close_reason,
        )

        trade.costs = dict(commission=pos.commissions,swap=pos.financing,spread=pos.spread_cost,slippage=pos.slippage_cost)
        trade.legs = pos.legs
        return trade

    def _update_drawdown(self):
        state = self.current_state
        state.daily_equity[state.current_time.astimezone(timezone.utc).date()] = state.equity
        if (
            self.current_state.equity
            > self.current_state.max_equity
        ):
            self.current_state.max_equity = (
                self.current_state.equity
            )

        drawdown = (
            self.current_state.max_equity
            - self.current_state.equity
        )

        if drawdown > self.current_state.max_drawdown:
            self.current_state.max_drawdown = drawdown

        if self.current_state.max_equity > 0:
            drawdown_pct = (
                drawdown
                / self.current_state.max_equity
                * 100
            )

            if (
                drawdown_pct
                > self.current_state.max_drawdown_pct
            ):
                self.current_state.max_drawdown_pct = drawdown_pct

    def _generate_report(
        self,
        config: BacktestConfig,
    ) -> BacktestReport:
        trades = self.current_state.closed_trades

        if not trades:
            report = self._create_failed_report(config)
            if getattr(self, "persist_report", True):
                db_manager.add(report)
            return report

        winners = [
            trade for trade in trades
            if trade.net_profit > 0
        ]
        losers = [
            trade for trade in trades
            if trade.net_profit < 0
        ]

        gross_profit = sum(
            max(0, trade.gross_profit) for trade in trades
        )
        gross_loss = abs(
            sum(min(0, trade.gross_profit) for trade in trades)
        )
        net_profit = sum(
            trade.net_profit for trade in trades
        )

        net_return = (
            (
                self.current_state.equity
                - config.initial_balance
            )
            / config.initial_balance
            * 100
        )

        win_rate = len(winners) / len(trades) * 100

        profit_factor = (
            gross_profit / gross_loss
            if gross_loss > 0
            else float("inf")
        )

        expectancy = net_profit / len(trades)

        avg_r = np.mean([
            trade.realized_r for trade in trades
        ])

        avg_rr = (
            np.mean([
                abs(trade.realized_r)
                for trade in trades
                if trade.realized_r != 0
            ])
            if any(
                trade.realized_r != 0
                for trade in trades
            )
            else 0
        )

        returns = []
        previous = config.initial_balance
        for equity in self.current_state.daily_equity.values():
            if previous <= 0:
                break
            returns.append(equity / previous - 1)
            previous = equity
        sharpe = _calculate_sharpe(returns)
        sortino = _calculate_sortino(returns)

        recovery = (
            net_profit / self.current_state.max_drawdown
            if self.current_state.max_drawdown > 0
            else 0
        )

        max_consec_wins = 0
        max_consec_losses = 0
        current_streak = 0

        for trade in trades:
            if trade.net_profit > 0:
                if current_streak >= 0:
                    current_streak += 1
                else:
                    current_streak = 1

                max_consec_wins = max(
                    max_consec_wins,
                    current_streak,
                )

            elif trade.net_profit == 0:
                current_streak = 0
            else:
                if current_streak <= 0:
                    current_streak -= 1
                else:
                    current_streak = -1

                max_consec_losses = max(
                    max_consec_losses,
                    abs(current_streak),
                )

        long_trades = [
            trade for trade in trades
            if trade.direction == "BUY"
        ]
        short_trades = [
            trade for trade in trades
            if trade.direction == "SELL"
        ]

        long_wins = [
            trade for trade in long_trades
            if trade.net_profit > 0
        ]
        short_wins = [
            trade for trade in short_trades
            if trade.net_profit > 0
        ]

        report = BacktestReport(
            broker_day_rollover_hour_utc=0,  # Report period, not financing boundary.
            config_id=config.id,
            start_date=config.start_date,
            end_date=config.end_date,
            initial_capital=config.initial_balance,
            final_capital=self.current_state.equity,
            gross_profit=gross_profit,
            gross_loss=gross_loss,
            net_profit=net_profit,
            net_return_pct=net_return,
            total_trades=len(trades),
            winning_trades=len(winners),
            losing_trades=len(losers),
            win_rate=win_rate,
            profit_factor=profit_factor,
            max_drawdown=self.current_state.max_drawdown,
            max_drawdown_pct=(
                self.current_state.max_drawdown_pct
            ),
            avg_risk_reward=avg_rr,
            avg_realized_r=avg_r,
            expectancy=expectancy,
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            recovery_factor=recovery,
            largest_win=max((trade.net_profit for trade in winners), default=0),
            largest_loss=min((trade.net_profit for trade in losers), default=0),
            avg_holding_hours=np.mean([
                (
                    trade.exit_time - trade.entry_time
                ).total_seconds() / 3600
                for trade in trades
            ]),
            max_consecutive_wins=max_consec_wins,
            max_consecutive_losses=max_consec_losses,
            long_trades=len(long_trades),
            long_win_rate=(
                len(long_wins) / len(long_trades) * 100
                if long_trades
                else 0
            ),
            long_profit=sum(
                trade.net_profit for trade in long_trades
            ),
            short_trades=len(short_trades),
            short_win_rate=(
                len(short_wins) / len(short_trades) * 100
                if short_trades
                else 0
            ),
            short_profit=sum(
                trade.net_profit for trade in short_trades
            ),
            environment="backtest",
        )

        if not getattr(self, "persist_report", True):
            return report

        with db_manager.get_session() as session:
            session.add(report)
            session.flush()
            for trade in self.trades:
                trade.report_id = report.id
                session.add(trade)

        return report

    def _create_failed_report(
        self,
        config: BacktestConfig,
    ) -> BacktestReport:
        return BacktestReport(
            broker_day_rollover_hour_utc=0,  # Report period, not financing boundary.
            config_id=config.id,
            start_date=config.start_date,
            end_date=config.end_date,
            initial_capital=config.initial_balance,
            final_capital=config.initial_balance,
            net_profit=0.0,
            total_trades=0,
            max_drawdown=0.0,
            environment="backtest",
        )

    def get_progress(self) -> float:
        return self.progress

    def get_status(self) -> BacktestStatus:
        return self.status

    def get_assumptions_applied(self) -> Dict[str, Any]:
        """M-04: return a copy of the execution assumptions modelled."""
        return dict(self.assumptions_applied)


async def run_backtest_async(
    config_id: int,
) -> BacktestReport:
    """Run a backtest in a worker thread without blocking the event loop."""
    import asyncio
    import threading

    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    def _worker() -> None:
        try:
            bt_config = db_manager.get(
                BacktestConfig,
                int(config_id),
            )

            if bt_config is None:
                raise ValueError(
                    f"BacktestConfig id {config_id} not found."
                )

            engine = BacktestEngine(
                config_id=int(config_id)
            )

            ok = engine.load_data(
                config.trading.symbol,
                bt_config.timeframes,
                bt_config.start_date,
                bt_config.end_date,
            )

            if not ok:
                raise RuntimeError(
                    "Backtest data load failed (MT5 unavailable or "
                    "insufficient history for the requested range)."
                )

            report = engine.run_backtest(bt_config)

            loop.call_soon_threadsafe(
                _set_future_result,
                future,
                report,
            )

        except Exception as exc:
            logger.exception(
                "Backtest worker thread failed."
            )

            try:
                loop.call_soon_threadsafe(
                    _set_future_exception,
                    future,
                    exc,
                )
            except RuntimeError:
                logger.warning(
                    "Backtest event loop closed before worker "
                    "could report its exception."
                )

    def _set_future_result(
        target: asyncio.Future,
        result: BacktestReport,
    ) -> None:
        if not target.done():
            target.set_result(result)

    def _set_future_exception(
        target: asyncio.Future,
        exc: Exception,
    ) -> None:
        if not target.done():
            target.set_exception(exc)

    threading.Thread(
        target=_worker,
        daemon=True,
        name=f"backtest-{config_id}",
    ).start()

    return await future
