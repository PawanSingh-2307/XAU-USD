"""Run the dashboard and agent under one shutdown supervisor."""
import asyncio
from contextlib import nullcontext
import signal

import uvicorn

from src.config_loader import config
from src.logger import setup_logging
from src.main import TradingAgent
from dashboard.backend.main import app


class DashboardServer(uvicorn.Server):
    def capture_signals(self):
        return nullcontext()


async def supervise(agent, server):
    def stop(*_):
        agent._request_shutdown()
        server.should_exit = True

    async def serve():
        # Uvicorn raises SystemExit on bind/startup failure; don't let
        # a child task tear down asyncio before the agent finishes.
        try:
            await server.serve()
        except SystemExit as exc:
            raise RuntimeError("Dashboard startup failed") from exc

    handlers = {}
    tasks = []
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, *([signal.SIGBREAK] if hasattr(signal, "SIGBREAK") else [])):
            handlers[sig] = signal.signal(sig, stop)
        tasks = [asyncio.create_task(agent.start()), asyncio.create_task(serve())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        try:
            stop()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for sig, previous in handlers.items():
                signal.signal(sig, previous)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    if results[0] is False:
        raise RuntimeError("Trading agent failed")


if __name__ == "__main__":
    setup_logging()
    asyncio.run(supervise(TradingAgent(), DashboardServer(
        uvicorn.Config(app, host="127.0.0.1", port=config.dashboard.port, proxy_headers=False)
    )))
