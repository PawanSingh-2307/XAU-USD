"""Read-only verification of an already logged-in DEMO terminal. No order mutation API."""

import argparse
import json
import math
import os
import struct
import sys
import time


from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from src.quote_health import snapshot
from src.mt5_time import decode_pair, decode, query_time


class ProbeFailure(RuntimeError):
    """Only operator-safe messages may enter the native CLI failure report."""
    def __init__(self, reason, health=None):
        super().__init__(reason)
        self.health = health


def probe(sdk, expected_login, server, symbol, max_age, now=time.time, zones=None):
    zones = zones or {}
    if not 0 < max_age <= 60:
        raise ValueError("Maximum quote age must be within (0, 60]")
    def identity():
        a, t = sdk.account_info(), sdk.terminal_info()
        if not (
            a
            and t
            and t.connected
            and not t.trade_allowed
            and int(a.login) == expected_login
            and a.server == server
            and a.trade_mode == sdk.ACCOUNT_TRADE_MODE_DEMO
            and a.margin_mode == sdk.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING
        ):
            raise ProbeFailure(
                "Require matching connected hedging DEMO terminal with AutoTrading OFF"
            )
        return a

    from datetime import datetime, timedelta, timezone

    account = identity()
    names = sdk.symbols_get()
    if names is None or sum(s.name == symbol for s in names) != 1:
        raise ProbeFailure("Exact symbol missing or ambiguous")
    started = time.monotonic()
    info, tick = sdk.symbol_info(symbol), sdk.symbol_info_tick(symbol)
    report = snapshot(symbol,tick,info,sdk.terminal_info(),account,
                      datetime.fromtimestamp(now(),timezone.utc),zones,max_age)
    report["sample_elapsed_seconds"] = time.monotonic() - started
    if not report["ok"] or info.name != symbol:
        raise ProbeFailure("Read-only quote health failed", report)
    age = report["age_seconds"]
    end = datetime.fromtimestamp(now(), tz=timezone.utc)
    history = sdk.copy_ticks_range(
        symbol, query_time(end - timedelta(minutes=5), "history_tick", zones), query_time(end, "history_tick", zones), sdk.COPY_TICKS_INFO
    )
    if history is None or len(history) == 0:
        raise ProbeFailure("No recent historical bid/ask ticks")
    previous = None
    for row in history:
        # Native COPY_TICKS_INFO records supply both fields.
        stamp = decode_pair(row["time"], row["time_msc"], "history_tick", zones)
        if not end - timedelta(minutes=5) <= stamp <= end or (previous and stamp < previous):
            raise ProbeFailure("Historical tick outside requested interval or unordered")
        previous = stamp
    rates = sdk.copy_rates_from_pos(symbol, sdk.TIMEFRAME_M5, 1, 2)
    if rates is None or len(rates) != 2 or rates[0]["time"] >= rates[1]["time"]:
        raise ProbeFailure("Closed M5 candles unavailable or unordered")
    times = [decode(row["time"], "rate", zones) for row in rates]
    boundary = int(now() // 300) * 300
    if [t.timestamp() for t in times] != [boundary - 600, boundary - 300]:
        raise ProbeFailure("Latest two completed contiguous M5 candles required")
    margin = sdk.order_calc_margin(
        sdk.ORDER_TYPE_BUY, symbol, info.volume_min, tick.ask
    )
    loss = sdk.order_calc_profit(
        sdk.ORDER_TYPE_BUY,
        symbol,
        info.volume_min,
        tick.ask,
        tick.ask - info.trade_tick_size,
    )
    if not (
        margin is not None
        and math.isfinite(margin)
        and margin > 0
        and loss is not None
        and math.isfinite(loss)
        and loss < 0
    ):
        raise ProbeFailure("Terminal pricing calculations unavailable")
    # order_check is the non-submitting native API. A nonzero retcode is evidence
    # of refusal, not evidence that the terminal would accept an order.
    fill = (
        sdk.ORDER_FILLING_FOK
        if info.filling_mode & 1
        else sdk.ORDER_FILLING_IOC
        if info.filling_mode & 2
        else None
    )
    if fill is None:
        raise ProbeFailure("No supported market filling policy")
    identity()
    checked = sdk.order_check(
        dict(
            action=sdk.TRADE_ACTION_DEAL,
            symbol=symbol,
            type=sdk.ORDER_TYPE_BUY,
            volume=info.volume_min,
            price=tick.ask,
            type_filling=fill,
        )
    )
    if checked is None or checked.retcode != 0:
        raise ProbeFailure("Native order_check did not succeed")
    identity()
    return dict(
        readonly_check_retcode=int(checked.retcode),
        ticks_read=len(history),
        mode="DEMO",
        hedging=True,
        account_verified=True,
        currency=account.currency,
        symbol=symbol,
        sdk_version=sdk.__version__,
        terminal_build=sdk.terminal_info().build,
        quote_age_seconds=age,
        quote_health=report,
        minimum_lot_margin=margin,
        one_tick_loss=loss,
        contract={
            k: getattr(info, k)
            for k in (
                "digits",
                "point",
                "volume_min",
                "volume_max",
                "volume_step",
                "trade_contract_size",
                "trade_tick_size",
                "trade_tick_value",
                "trade_stops_level",
                "trade_freeze_level",
                "filling_mode",
                "trade_exemode",
            )
        },
    )


def environment(root):
    from dotenv import load_dotenv
    load_dotenv(root / ".env", override=False)
    settings = {k: os.environ.get("DEMO_MT5_" + k, "").strip() for k in ("LOGIN", "SERVER", "PATH")}
    missing = [k for k, value in settings.items() if not value]
    if missing:
        raise ValueError("Missing DEMO_MT5_ settings: " + ", ".join(missing))
    login, server, path = (settings[k] for k in ("LOGIN", "SERVER", "PATH"))
    if not login.isascii() or not login.isdecimal() or int(login) <= 0:
        raise ValueError("Invalid DEMO_MT5_LOGIN")
    return int(login), server, path


def attachments(sdk, login, server, path, symbol, max_age, zones):
    # Two independent attachments prove the read-only reconnect path.
    results = []
    for _ in range(2):
        try:
            if not sdk.initialize(path=path, timeout=15000):
                raise ProbeFailure("Cannot attach to the selected DEMO terminal")
            results.append(probe(sdk, int(login), server, symbol, max_age, zones=zones))
        finally:
            sdk.shutdown()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--max-age", type=float, required=True)
    args = ap.parse_args()
    if (
        sys.platform != "win32"
        or sys.version_info[:3] != (3, 11, 9)
        or struct.calcsize("P") != 8
    ):
        ap.error("Requires native Windows x64 CPython 3.11.9")
    if not math.isfinite(args.max_age) or not 0 < args.max_age <= 60:
        ap.error("Set the approved maximum quote age in seconds")
    import MetaTrader5 as sdk

    try:
        login, server, path = environment(ROOT)
    except ValueError as exc:
        ap.error(str(exc))
    from src.config_loader import config
    if config.trading.mode != "DEMO":
        ap.error("Read-only acceptance requires DEMO configuration")
    if args.symbol != config.trading.symbol:
        ap.error("Symbol differs from configured approved symbol")
    try:
        results = attachments(sdk, login, server, path, args.symbol, min(args.max_age, config.data.max_tick_age_seconds), config.data.timestamp_zones)
    except Exception as exc:
        # SDK exception strings can contain terminal paths or private account data.
        safe = isinstance(exc, ProbeFailure)
        print(json.dumps(dict(status="BLOCKED", reason=str(exc) if safe else "SDK data unavailable or invalid",
                              error_type=type(exc).__name__, quote_health=exc.health if safe else None),
                         allow_nan=False), file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
