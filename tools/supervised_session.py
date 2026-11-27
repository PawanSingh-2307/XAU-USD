"""Supervised LIVE launcher; regular entry points cannot arm it."""

import argparse
import asyncio
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approval", type=Path)
    path = parser.parse_args().approval
    from run_all import (
        supervise,
        DashboardServer,
        TradingAgent,
        app,
        config,
        setup_logging,
        uvicorn,
    )
    from src import live_session

    setup_logging()
    live_session.arm(config, path)
    try:
        asyncio.run(
            supervise(
                TradingAgent(),
                DashboardServer(
                    uvicorn.Config(
                        app,
                        host="127.0.0.1",
                        port=config.dashboard.port,
                        proxy_headers=False,
                    )
                ),
            )
        )
    finally:
        live_session.revoke()


if __name__ == "__main__":
    main()
