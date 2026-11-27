"""Private no-terminal process for an imported-file replay."""
import json
import os
import sys
from pathlib import Path


def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    # Even an invalid deployment overriding BACKTEST must never load the native SDK.
    sys.modules["MetaTrader5"] = None
    from src.config_loader import config
    from src.backtesting.history import read_bars
    from tools.history_replay import evaluate
    if config.trading.mode != "BACKTEST":
        raise RuntimeError("Replay requires BACKTEST mode")
    csv, tmp=map(Path,sys.argv[1:])
    def progress(**data):
        file=tmp/"next.json"
        file.write_text(json.dumps(data))
        os.replace(file,tmp/"progress.json")
    try:
        cfg=json.loads((tmp/"profile.json").read_text(encoding="utf8"))
        data=read_bars(csv,**cfg["dataset"])
        evaluate(data,cfg,tmp/"report",progress)
    except Exception as exc:
        # No raw exception text: parsers may include portions of private input.
        progress(error=f"{type(exc).__name__}: check dataset columns, dates, warmup, costs and reviewed contract.")
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
