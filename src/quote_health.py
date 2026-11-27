"""One sampled MT5 quote, no account identifiers and no trading side effects."""
from datetime import datetime, timezone
import math
from numbers import Real

from src.mt5_time import decode_pair


def number(value):
    if not isinstance(value, Real) or isinstance(value, bool) or not math.isfinite(value):
        return None
    return int(value) if isinstance(value, int) else float(value)


def tick_stamp(tick, zones):
    if tick.time_msc is None:
        raise ValueError("Missing live quote milliseconds")
    return decode_pair(tick.time, tick.time_msc, "tick", zones)


def raw_fields(tick):
    return {key: number(getattr(tick, key, None)) for key in
           ("time", "time_msc", "bid", "ask", "last", "volume", "volume_real", "flags")}


def snapshot(symbol, tick, info, terminal, account, now, zones, limit, previous=None):
    """Quote health only. Account and terminal trading permissions are separate facts."""
    reasons = []
    raw = raw_fields(tick)
    bid, ask = raw["bid"], raw["ask"]
    spread = ask - bid if bid is not None and ask is not None else None
    connected = getattr(terminal, "connected", None)
    visible = getattr(info, "visible", None)
    if not connected:
        reasons.append("TERMINAL_DISCONNECTED")
    if not symbol or info is None or getattr(info, "select", True) is False:
        reasons.append("SYMBOL_NOT_SELECTED")
    if info is not None and visible is not True:
        reasons.append("SYMBOL_NOT_VISIBLE")
    contract = {k: number(getattr(info, k, None)) for k in (
        "point", "trade_tick_size", "trade_tick_value", "trade_contract_size",
        "volume_min", "volume_max", "volume_step")}
    if any(v is None or v <= 0 for v in contract.values()) or contract["volume_min"] > contract["volume_max"]:
        reasons.append("INVALID_CONTRACT")
    seconds, millis = raw["time"], raw["time_msc"]
    # Raw agreement is independent of the wall-time profile or sample age.
    consistent = (seconds > 0 and millis > 0 and int(millis) // 1000 == int(seconds)
                  if seconds is not None and millis is not None else None)
    stamp = age = None
    if tick is None:
        reasons.append("NO_TICK_AVAILABLE")
    else:
        if bid is None or bid <= 0:
            reasons.append("INVALID_BID")
        if ask is None or ask <= 0:
            reasons.append("INVALID_ASK")
        if spread is not None and (not math.isfinite(spread) or spread < 0):
            reasons.append("INVALID_SPREAD")
        try:
            stamp = tick_stamp(tick, zones)
            age = (now - stamp).total_seconds()
            if age < 0:
                reasons.append("FUTURE_DATED_TICK")
            elif age > min(60, limit):
                reasons.append("STALE_TICK")
        except (TypeError, AttributeError, ValueError, KeyError, OverflowError, OSError):
            reasons.append("TIMESTAMP_INCONSISTENCY")
    return dict(ok=not reasons, state=reasons[0] if reasons else "OK", reasons=reasons,
                checked_at_utc=now.isoformat(), system_epoch=now.timestamp(),
                system_epoch_milliseconds=int(now.timestamp() * 1000), timestamp_fields_consistent=consistent,
                tick_epoch_seconds=stamp.timestamp() if stamp else None,
                tick_epoch_milliseconds=round(stamp.timestamp() * 1000) if stamp else None,
                tick_utc=stamp.isoformat() if stamp else None, age_seconds=age,
                timestamp_zone=zones.get("tick", "UTC"), max_age_seconds=min(60,limit),
                raw_tick=raw if tick is not None else None, bid=bid, ask=ask,
                spread=number(spread), symbol=symbol, symbol_visible=visible,
                symbol_trade_mode=getattr(info, "trade_mode", None), contract=contract,
                terminal_connected=connected, account_trade_allowed=getattr(account,"trade_allowed",None),
                terminal_algo_trading=getattr(terminal,"trade_allowed",None),
                last_successful_quote_utc=previous if reasons else stamp.isoformat())
