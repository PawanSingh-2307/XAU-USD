"""Validated bar-open history. No trading SDK, network or database dependency."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import numpy as np
import pandas as pd

MINUTES = {"m1": 1, "m5": 5, "m15": 15, "m30": 30, "h1": 60, "h4": 240}


@dataclass
class History:
    bars: pd.DataFrame
    metadata: dict
    ticks: pd.DataFrame | None = None


def validate(bars, frame, zone="UTC"):
    index = bars.index
    width = pd.Timedelta(minutes=MINUTES[frame])
    if (
        bars.empty
        or index.hasnans
        or not index.is_unique
        or not index.is_monotonic_increasing
    ):
        raise ValueError("Empty, duplicated, missing or unordered timestamps")
    wall = index.tz_convert(zone).tz_localize(None)
    if not (wall.floor(width) == wall).all():
        raise ValueError("Off-grid bar opens")
    prices = bars[["open", "high", "low", "close"]]
    if not np.isfinite(prices).all().all() or not (prices > 0).all().all():
        raise ValueError("Invalid prices")
    if (
        (prices.high < prices[["open", "close", "low"]].max(axis=1))
        | (prices.low > prices[["open", "close"]].min(axis=1))
    ).any():
        raise ValueError("Impossible OHLC")
    if not np.isfinite(bars.tick_volume).all() or (bars.tick_volume < 0).any():
        raise ValueError("Invalid volume")


def read_bars(path, frame, zone, as_of, broker, symbol, synthetic=False):
    """Read MT5 tab-separated export or comma-separated naive bar-open times."""
    raw = Path(path).read_bytes()
    if not raw.strip() or frame not in (*MINUTES, "tick") or not zone:
        raise ValueError(
            "Require nonempty bar export, supported timeframe and explicit timezone"
        )
    df = pd.read_csv(BytesIO(raw), sep="\t" if b"\t" in raw.splitlines()[0] else ",")
    df.columns = [x.strip().strip("<>").lower() for x in df.columns]
    ts = df.date.astype(str) + " " + df.time.astype(str) if "date" in df else df.time
    local = pd.DatetimeIndex(pd.to_datetime(ts, errors="raise"))
    utc = local.tz_localize(zone, ambiguous="raise", nonexistent="raise").tz_convert(
        "UTC"
    )
    cutoff = pd.Timestamp(as_of)
    if (
        cutoff.tzinfo is None
        or not broker.strip()
        or not symbol.strip()
        or type(synthetic) is not bool
    ):
        raise ValueError(
            "Specify a timezone-aware cutoff, broker, provenance and exact symbol"
        )
    ticks = None
    if frame == "tick":
        ticks = df[["bid", "ask"]].astype(float).set_axis(utc)
        if (
            utc.hasnans
            or not utc.is_monotonic_increasing
            or not np.isfinite(ticks).all().all()
            or (ticks.bid <= 0).any()
            or (ticks.ask < ticks.bid).any()
        ):
            raise ValueError(
                "Tick replay requires ordered, complete, finite bid/ask quote pairs"
            )
        # Keep file order for quotes sharing a millisecond. A quote exactly at
        # cutoff belongs to the next window. Do not forward-fill missing quotes.
        ticks = ticks[ticks.index < cutoff]
        mid = (ticks.bid + ticks.ask) / 2
        groups = mid.resample("5min")
        bars = groups.ohlc().assign(tick_volume=groups.size()).dropna()
        base = "m5"
    else:
        base = frame
        bars = df[["open", "high", "low", "close"]].astype(float).copy()
        bars["tick_volume"] = df.get("tickvol", df.get("tick_volume", 0))
        bars.index = utc
    validate(bars, base, zone)
    delta = pd.Timedelta(minutes=MINUTES[base])
    closed = bars[bars.index + delta <= cutoff]
    if closed.empty:
        raise ValueError("No completed bars")
    missing = (closed.index[-1] - closed.index[0]) // delta + 1 - len(closed)
    return History(
        closed,
        dict(
            sha256=sha256(raw).hexdigest(),
            broker=broker,
            symbol=symbol,
            timeframe=base,
            source_frame=frame,
            timezone=zone,
            as_of=cutoff.isoformat(),
            synthetic=synthetic,
            first_open=closed.index[0].isoformat(),
            last_open=closed.index[-1].isoformat(),
            closed=len(closed),
            excluded_at_cutoff=len(bars) - len(closed),
            missing_grid_slots=int(missing),
        ),
        ticks,
    )


def aggregate(bars, base, target, zone="UTC"):
    """Only full buckets; broker-local midnight anchors H4. Drop clock-change buckets."""
    if MINUTES[target] % MINUTES[base]:
        raise ValueError("Cannot recover finer bars from coarser history")
    local = bars.tz_convert(zone)
    naive = local.index.tz_localize(None)
    freq = f"{MINUTES[target]}min"
    bucket = naive.floor(freq)
    grouped = local.groupby(bucket)
    result = grouped.agg(
        {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "tick_volume": "sum",
        }
    )
    result = result[grouped.size() == MINUTES[target] // MINUTES[base]]
    idx = result.index.tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
    end = (result.index + pd.Timedelta(freq)).tz_localize(
        zone, ambiguous="NaT", nonexistent="NaT"
    )
    result.index = idx.tz_convert("UTC")
    return result[(end - idx) == pd.Timedelta(freq)]
