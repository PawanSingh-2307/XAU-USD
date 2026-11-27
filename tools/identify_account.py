"""Operator-run AUTO identification only. Prints a mode, never logs in or starts an agent."""
import argparse
from pathlib import Path


def identify(sdk, cfg, path):
    try:
        if not sdk.initialize(path=str(path), timeout=15000):
            raise ValueError("Cannot attach to selected terminal")
        a, terminal = sdk.account_info(), sdk.terminal_info()
        if not a or not terminal or not terminal.connected:
            raise ValueError("Terminal identity unavailable")
        modes = {sdk.ACCOUNT_TRADE_MODE_DEMO: "DEMO", sdk.ACCOUNT_TRADE_MODE_REAL: "LIVE"}
        mode = modes.get(a.trade_mode)
        if mode is None or a.margin_mode != sdk.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING:
            raise ValueError("Unsupported account type")
        profile = cfg.get_account_info_for_mode(mode)
        if not (int(a.login) == profile["login"] > 0 and a.server == profile["server"]
                and Path(profile["path"]).resolve() == path.resolve()):
            raise ValueError("Identity does not match the dedicated account profile")
        if mode == "LIVE" and int(a.login) != cfg.live_allowed_account:
            raise ValueError("REAL identity is not on the LIVE allowlist")
        return mode
    finally:
        sdk.shutdown()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("terminal", type=Path)
    args = ap.parse_args()
    if not args.terminal.is_absolute() or not args.terminal.is_file():
        ap.error("Supply the absolute terminal executable path")
    import MetaTrader5 as sdk
    from src.config_loader import config
    try:
        print("Verified account mode:", identify(sdk, config, args.terminal))
    except ValueError as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
