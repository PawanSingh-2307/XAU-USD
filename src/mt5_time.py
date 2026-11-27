"""Decode raw MT5 fields exactly once; existing database dates never enter here."""
from datetime import datetime, timezone
from numbers import Real
from zoneinfo import ZoneInfo
import math

SOURCES = {"tick", "history_tick", "rate", "position", "order", "deal"}


def decode(raw, source, zones=None, *, milliseconds=False):
    if source not in SOURCES or isinstance(raw, bool) or not isinstance(raw, Real):
        raise ValueError("Expected a raw numeric MT5 time and known source")
    if not math.isfinite(raw) or raw <= 0:
        raise ValueError("Invalid MT5 time")
    value = datetime.fromtimestamp(float(raw) / (1000 if milliseconds else 1), timezone.utc)
    zone = (zones or {}).get(source, "UTC")
    if zone == "UTC":
        return value
    wall = value.replace(tzinfo=None)
    tz = ZoneInfo(zone)
    candidates = {instant for fold in (0, 1)
                  if (instant := wall.replace(tzinfo=tz, fold=fold).astimezone(timezone.utc))
                  .astimezone(tz).replace(tzinfo=None) == wall}
    if len(candidates) != 1:
        raise ValueError("Ambiguous or nonexistent broker wall time")
    return candidates.pop()


def query_time(instant, source, zones):
    """Encode an aware UTC request boundary under an explicitly validated profile."""
    if instant.utcoffset() is None:
        raise ValueError("Naive history request boundary")
    wall = instant.astimezone(ZoneInfo(zones.get(source, "UTC"))).replace(tzinfo=timezone.utc)
    if decode(wall.timestamp(), source, zones) != instant.astimezone(timezone.utc):
        raise ValueError("Unrepresentable history request boundary")
    return wall


def decode_pair(seconds, milliseconds, source, zones=None):
    """Milliseconds refine one seconds field. Never reconcile conflicting broker clocks."""
    base = decode(seconds, source, zones)
    if milliseconds is None:
        return base
    precise = decode(milliseconds, source, zones, milliseconds=True)
    if int(milliseconds / 1000) != int(seconds):
        raise ValueError("Inconsistent MT5 seconds and milliseconds")
    return precise


def record_time(record, field, source, zones=None):
    """Only for SDK rows; never apply a broker profile to persisted UTC dates."""
    return decode_pair(getattr(record, field), getattr(record, field + "_msc", None), source, zones)
