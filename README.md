# Claude-XAU-USD

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:60d5a562b361e87963ee5ab57694b00415f4493a7c9d111bcefb02cbc6007a30 -->

A project for [Claude-XAU-USD](https://github.com/Pawan-Builds/Claude-XAU-USD)

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:30b0ed7a3b22a7f8a68b4b4c7618c7a42b1215d752b89fe9d307ca88aa45b2fd -->

Start with the [platform, dashboard and deployment guide](PLATFORM-GUIDE.md), [account profiles](ACCOUNT-PROFILES.md), [strategy reference](STRATEGIES.md), and [Windows read-only acceptance](FINAL-ACCEPTANCE.md). Historical pass counts describe earlier revisions.

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->

## Description

XAU/USD SMC (Smart Money Concepts) algorithmic trading platform for
MetaTrader 5. Multi-component architecture:

- `src/main.py` - async trading agent (analysis -> plan -> gate -> submit -> manage)
- `src/` - strategy, risk, execution, connector, persistence modules
- `dashboard/backend/main.py` - FastAPI dashboard backend
- `dashboard/frontend/` - React dashboard UI
- `config/settings.yaml` - strategy / risk / session configuration
- `.env` - credentials and runtime environment

Safety model: every new entry must pass the central fail-closed
`EntryGate`; every opening submission must also carry a single-use
gate token verified at the MT5 connector boundary. DEMO mode is the
default; LIVE entries are disabled.

## Prerequisites

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:4dbc6167e5f69b6f87da77d1170eff4c71d891b8b4a1e4e19a14194a2f960b19 -->

- Target: Windows x64, Python 3.11.9, a dedicated MT5 hedging DEMO account.
- Follow [Operations](OPERATIONS.md) for the hash-locked Windows installation and standalone/combined commands.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:fd34abe54d80576a4ba416ff640e9a4249c451b5baa8a23e3ad007a4ffe5ba2f -->

- See [engineering and acceptance gates](ENGINEERING.md) for the journal upgrade procedure, execution lifecycle, six strategies and outstanding native acceptance.


<!-- /coderabbit-ai-generated:v1 -->


<!-- /coderabbit-ai-generated:v1 -->

## Configuration

1. **`config/settings.yaml`** - committed, non-secret: timeframes, SMC
   parameters, risk limits, session windows, trade management, dashboard
   host/port, safety flags (`safety.demo_only`).
2. **`.env`** - local, secret: credentials and environment.

Required `.env` keys for **DEMO**:
TRADING_MODE=DEMO
DEMO_MT5_LOGIN=<numeric>
DEMO_MT5_PASSWORD=<password>
DEMO_MT5_SERVER=<broker server>
DEMO_MT5_PATH=<full path to terminal64.exe>
DASHBOARD_SECRET_KEY=<long random string>


<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:bdca6531e83735e2e3a2a2faf27285de8c0d2643a74811ff3a26ad31683b581b -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:8f1b6bbaac227d18570417d96761b6ebb2b205d7166045692198ccee21a1c70e -->

Both broker modes default to mutation denial. Keep the distributed DEMO safety settings. See [historical import and walk-forward testing](HISTORICAL.md), [supervised authorization](SUPERVISED-LIVE.md), and [Windows acceptance](OPERATIONS.md). On a dedicated DEMO account, mutations require a separate explicit DEMO_TRADING_ENABLED opt-in. No real-money trading has been validated or authorized. The LIVE configuration checks include LIVE_TRADING_ENABLED, LIVE_ALLOWED_ACCOUNT and LIVE_TRADING_CONFIRMATION (I_ACCEPT_LIVE_TRADING_RISK); even together they cannot grant a process permission to trade.

<!-- /coderabbit-ai-generated:v1 -->


<!-- /coderabbit-ai-generated:v1 -->

## Startup

1. Activate the virtual environment.
2. Start the trading agent:
`python -m src.main`
A single-instance lock at `bot.lock` prevents concurrent agents.
3. For dashboard controls that share the running agent, launch both together from the repository root with `python run_all.py`. To serve the dashboard alone:
uvicorn dashboard.backend.main:app --host 127.0.0.1 --port 8000
Endpoints are localhost-only and require a Bearer token equal to
`DASHBOARD_SECRET_KEY`. The only unauthenticated endpoint is
`/api/health`.

## Shutdown

Send `SIGINT` or `SIGTERM`. Graceful shutdown stops new entries,
cancels bot-owned pending orders when
`trading.pending_orders_on_shutdown: "cancel"`, verifies via fresh
broker query that none remain, and releases the instance lock if this
process still owns it.

The Kill switch state and unresolved-reconciliation markers persist
in the `AppSettings` table across restarts. Reset the Kill switch via
dashboard `POST /api/control/kill_switch` with
`{"active": false, "confirm": "I_UNDERSTAND"}`.

## Recovery

On every startup, before enabling entries:

- Syncs live MT5 positions with `ExecutedOrder` / `OpenPosition` rows.
- Reconstructs missing `ClosedTrade` rows from MT5 deal history.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:e6450bd62e86da4e1b6721b3f85ea93825a76e130a19e698825b174a23b21794 -->

- Rechecks uncertain order requests against broker evidence. It does not automatically resubmit them.

<!-- /coderabbit-ai-generated:v1 -->
- Blocks all new entries until reconciliation succeeds.

If broker state cannot be verified, entries stay paused. The agent
will not resume until `EntryGate.probe()` and
`TradeManager.reconcile_with_broker()` both succeed.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:52b61fee2a3e99ad5aa35516dfb791277f871462b69e6f3c57735d30b25a72bf -->

## Risk configuration

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:8411be88e2a89a3b90b9075c135e3fdcaf3d82073f7b11f72cf1a49d95469544 -->

The application risk day starts at 00:00 UTC. The integer `risk.broker_day_rollover_hour_utc` (0–23) represents the reviewed financing boundary only. A seasonal broker rollover change does not change the application risk day. See [risk and account profiles](ACCOUNT-PROFILES.md).

<!-- /coderabbit-ai-generated:v1 -->

<!-- /coderabbit-ai-generated:v1 -->
`POST /api/risk/config` persists risk overrides (risk %, max positions,
daily loss, max drawdown, compounding) in `AppSettings`:

- Tightening is accepted directly.
- Weakening requires `"confirm": "I_UNDERSTAND"`.
- Values above the YAML cap are always rejected; raise the cap in
`config/settings.yaml` instead.
- The running agent does not hot-reload overrides; edit YAML and
restart.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:24aebb0da23e2ea0b86701a2995b48337292b61e1c39832145392158e5f3a953 -->

See [Windows setup, lifecycle and DEMO acceptance](OPERATIONS.md) before running the agent.

## Contributing

<!-- /coderabbit-ai-generated:v1 -->

Internal project - see repository owner.

## License

See repository owner.