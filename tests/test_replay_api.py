"""The historical export surface only serves published artefacts to a local operator."""

import asyncio

import httpx


def test_report_authorization_and_exports(monkeypatch, tmp_path):
    from dashboard.backend import main

    root = tmp_path / "published"
    report = root / "study"
    report.mkdir(parents=True)
    for file in ("report.json", "summary.csv", "ledger.csv"):
        (report / file).write_text("verified-fixture")
    (report / "private.txt").write_text("private")
    monkeypatch.setattr(main, "REPLAYS", root)

    async def verify():
        transport = httpx.ASGITransport(app=main.app, client=("127.0.0.1", 12345))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            for url in (
                "/api/replays",
                "/api/operator-config",
                "/api/replays/study/ledger.csv",
            ):
                assert (await client.get(url)).status_code in (401, 403)
            assert (await client.post("/api/control/revoke_live")).status_code in (
                401,
                403,
            )
            client.headers["Authorization"] = (
                "Bearer " + main.config.dashboard.secret_key
            )
            assert (await client.get("/api/replays")).json() == {"reports": ["study"]}
            assert (
                await client.get("/api/replays/study/ledger.csv")
            ).text == "verified-fixture"
            assert (
                await client.get("/api/replays/study/private.txt")
            ).status_code == 404
            cfg = (await client.get("/api/operator-config")).json()
            assert set(cfg) == {
                "trading",
                "risk",
                "sessions",
                "strategy",
                "management",
                "frames",
            }

    asyncio.run(verify())


def test_manual_trade_attribution_is_not_a_generated_sweep(monkeypatch):
    from dashboard.backend import main
    from types import SimpleNamespace
    import pytest
    from fastapi import HTTPException

    origins = []
    def capture(signal, **kwargs):
        origins.append(signal.strategy.value)
        return SimpleNamespace(success=False, error="test stops at attribution boundary")
    monkeypatch.setattr(main.trading_controller, "submit_manual_trade", capture)
    request = main.TradeRequest(direction="buy", entry_price=100, sl_price=95, tp_price=110)
    asyncio.run(main.execute_trade(request))
    with pytest.raises(HTTPException) as refused:
        asyncio.run(main.execute_trade(request.model_copy(update={"strategy": "mistyped"})))
    assert refused.value.status_code == 400
    assert origins == ["manual"]
