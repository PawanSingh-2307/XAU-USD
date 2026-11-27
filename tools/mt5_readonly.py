"""Read-only verification of an already logged-in DEMO terminal. No order mutation API."""

import argparse
import json
import math
import os
import struct
import sys
import time


def probe(sdk, expected_login, server, symbol, max_age, now=time.time):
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
            raise RuntimeError(
                "Require matching connected hedging DEMO terminal with AutoTrading OFF"
            )
        return a

    from datetime import datetime, timedelta, timezone

    account = identity()
    names = sdk.symbols_get()
    if names is None or sum(s.name == symbol for s in names) != 1:
        raise RuntimeError("Exact symbol missing or ambiguous")
    end = datetime.fromtimestamp(now(), tz=timezone.utc)
    history = sdk.copy_ticks_range(
        symbol, end - timedelta(minutes=5), end, sdk.COPY_TICKS_INFO
    )
    if history is None or len(history) == 0:
        raise RuntimeError("No recent historical bid/ask ticks")
    info, tick = sdk.symbol_info(symbol), sdk.symbol_info_tick(symbol)
    if not info or info.name != symbol or not info.visible or not tick:
        raise RuntimeError(
            "Show the exact approved symbol in Market Watch before running"
        )
    values = [
        info.point,
        info.trade_tick_size,
        info.trade_tick_value,
        info.trade_contract_size,
        info.volume_min,
        info.volume_step,
        info.volume_max,
        tick.ask,
        tick.bid,
    ]
    age = now() - tick.time_msc / 1000
    if (
        not all(math.isfinite(x) and x > 0 for x in values)
        or tick.ask < tick.bid
        or not 0 <= age <= max_age
        or info.volume_min > info.volume_max
    ):
        raise RuntimeError(
            "Invalid contract or stale quote; repeat during an open session"
        )
    rates = sdk.copy_rates_from_pos(symbol, sdk.TIMEFRAME_M5, 1, 2)
    if rates is None or len(rates) != 2 or rates[0]["time"] >= rates[1]["time"]:
        raise RuntimeError("Closed M5 candles unavailable or unordered")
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
        raise RuntimeError("Terminal pricing calculations unavailable")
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
        raise RuntimeError("No supported market filling policy")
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
    if checked is None:
        raise RuntimeError("Native order_check returned no evidence")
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
    if not math.isfinite(args.max_age) or args.max_age <= 0:
        ap.error("Set the approved maximum quote age in seconds")
    import MetaTrader5 as sdk
    from dotenv import load_dotenv

    load_dotenv(".env", override=False)
    login, server, path = (
        os.environ["DEMO_MT5_" + k] for k in ("LOGIN", "SERVER", "PATH")
    )
    # Two independent attachments prove the read-only reconnect path.
    results = []
    for _ in range(2):
        try:
            if not sdk.initialize(path=path, timeout=15000):
                raise RuntimeError("Cannot attach to the selected DEMO terminal")
            results.append(probe(sdk, int(login), server, args.symbol, args.max_age))
        finally:
            sdk.shutdown()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
