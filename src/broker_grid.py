"""Decimal lattice arithmetic for broker contract quantities."""
from decimal import Decimal, DecimalException, ROUND_FLOOR, ROUND_CEILING


def floor_volume(raw, minimum, maximum, step):
    """Return the greatest allowed volume <= raw; never promote below minimum."""
    try:
        qty, low, high, stride = map(lambda x: Decimal(str(x)), (raw, minimum, maximum, step))
        if not all(v.is_finite() for v in (qty, low, high, stride)) or not (0 < low <= high and qty >= low and stride > 0):
            return None
        return low + ((min(qty, high) - low) // stride) * stride
    except (ValueError, TypeError, DecimalException):
        return None


def snap_price(price, step, *, up):
    """Snap to tick size (not display precision), preserving the requested direction."""
    p, s = Decimal(str(price)), Decimal(str(step))
    if not (p.is_finite() and s.is_finite() and p >= 0 and s > 0):
        raise ValueError("Invalid broker price or tick size")
    return float((p/s).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*s)
