<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:f2ebd0c17c03d7933908718da1c4b1d9949f0d8fda619e2b0166f12e617b7e71 -->

# XAUUSD supervised operations

## Windows read-only acceptance first

Review and run the following from the extracted root in Windows PowerShell:

~~~powershell
.\tools\windows_acceptance.ps1
if (!(Test-Path .env)) { Copy-Item .env.example .env }
$Python = '.\.venv\Scripts\python.exe'
& $Python -c "import MetaTrader5 as mt5; print(mt5.__version__)"
$Symbol = Read-Host 'Exact approved symbol visible in Market Watch'
$Age = [double](Read-Host 'Reviewed maximum age in seconds')
& $Python -m tools.mt5_readonly --symbol $Symbol --max-age $Age
if ($LASTEXITCODE -ne 0) { throw 'Native verification incomplete; do not continue' }
~~~

Between environment setup and the probe, configure the expected dedicated DEMO login, server and terminal path locally, log into that account in the terminal, show the approved symbol, keep AutoTrading OFF and DEMO_TRADING_ENABLED=false. During open market hours the probe attaches twice, reads native account/terminal/symbol/ticks/closed bars and requests a non-submitting order_check and margin/profit calculations. A nonzero order_check retcode is a diagnostic refusal; no permission or order acceptance is inferred. Preserve redacted results. If and only if separate supervised DEMO authorization is granted later, explicitly set DEMO_TRADING_ENABLED=true and enable the dedicated DEMO terminal for the DEMO drills below. On withdrawal supervise any remaining exposure directly in MT5. See [LIVE restrictions](SUPERVISED-LIVE.md) and [historical studies](HISTORICAL.md).


<!-- /coderabbit-ai-generated:v1 -->

**Release status: offline engineering candidate. Windows terminal acceptance and independent approval are outstanding.** Use one dedicated, segregated DEMO account. Unknown broker state is an incident, not a reason to submit again.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:86f48ea5478ddf9d94956648541e605991e1494fe36fdc23822c09aa33bfa92f -->

## Windows 64-bit setup (PowerShell, from the extracted project directory)

1. Use a dedicated **hedging DEMO** account, the operator's broker terminal and 64-bit CPython **3.11.9**. Use a local NTFS disk with restrictive access. Do not share the SQLite journal over a network drive or use other terminals or manual trades on the account during acceptance.
2. Select the installed Python in VS Code. In PowerShell, from the extracted project root:

   ```powershell
   python -c "import sys,struct; assert sys.version_info[:3] == (3,11,9) and struct.calcsize('P') == 8; print(sys.version)"
   python -m venv .venv
   $Python = ".\.venv\Scripts\python.exe"
   & $Python -m pip install --only-binary=:all: --require-hashes -r requirements-windows.lock
   & $Python -m pip check
   & $Python tools/offline_tests.py -q
   ```

   No Python launcher or PowerShell environment activation is required. Stop on any nonzero exit. The offline runner installs nothing and operates in a temporary project with a test-only SDK. The Windows subprocess case sends Ctrl+Break to a new process group. Physically test Ctrl+C, console close, service stop, exit code and recovery on the actual host; these events are different.


<!-- /coderabbit-ai-generated:v1 -->
3. The ZIP includes the built dashboard. To reproduce it, use Node 24 and npm from the frontend directory:
   ```powershell
   Push-Location dashboard/frontend
   npm ci
   npm run build
   Pop-Location
   ```
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:b42c0e6e47f0d62bb4941625ee0ba2287f094b3b3371ccc7c0ce7d634748cc9e -->

4. Create a private environment file only if absent: `if (!(Test-Path .env)) { Copy-Item .env.example .env }`. Set the dedicated demo login, password, exact server, full terminal path and a new random dashboard secret. Keep Telegram blank for initial acceptance. Keep TRADING_MODE=DEMO, LIVE_TRADING_ENABLED=false and safety.demo_only=true. Verify the broker's **actual symbol**, tick size/value, account currency, volume minimum/step, margin mode, trading hours and UTC rollover against settings.yaml. Keep data.timestamp_zones empty (UTC) unless the exact source and server have an independently validated historical clock rule. See FINAL-ACCEPTANCE.md. Dashboard risk overrides record intent; only corresponding YAML changes and a restart change the active limits. Do not raise caps or clear a stop condition to pass a test.

<!-- /coderabbit-ai-generated:v1 -->
5. Stop any prior agent before upgrading. Preserve its database, configuration, pending reservations and logs. Take a consistent SQLite backup after shutdown and retain it separately. Rehearse the migration on a copy; never replace an established account's journal with an empty release directory and then resume trading.

## Launch and stop

From the project root, with the terminal connected to the intended DEMO account:

- Agent and dashboard sharing one controller: `.\.venv\Scripts\python.exe run_all.py`. Open http://127.0.0.1:8000 (or configured port). This is the normal mode for supervised acceptance.
- Agent only: `.\.venv\Scripts\python.exe -m src.main`.
- Standalone dashboard: `.\.venv\Scripts\python.exe -m uvicorn dashboard.backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers`. It has no in-process agent controller. Use the combined mode for controls and current broker data.
- Stop with Ctrl+C in the owning console, or authenticated dashboard shutdown in combined mode. Wait for exit and check its status with `$LASTEXITCODE`. Do not equate killing a Windows process or closing VS Code with graceful shutdown. The PID file is released last; a persistent .guard file is normal. Do not manually delete a live holder's PID file.

## Architecture and state changes

The launcher owns signal delivery and supervises Uvicorn and TradingAgent. The agent takes the process lock, verifies environment and terminal identity, initializes storage and reconciles before enabling entries. A standalone API cannot register a controller in another process.

Market data and quote validation feed closed M5/M15/H1/H4 candles to structure, liquidity, displacement, order-block, FVG and premium/discount analyzers. The six strategies use the configured alignment rules. Planned entries persist the identifying levels/zones, direction, risk geometry and expiry in TradePlan. Reconfirmation must still find the original evidence. Manual orders enter through the controller. Automated and manual entries both go through the gate, validator and executor.

Risk sizing uses the expected executable side, stop distance and broker contract. An SQLite writer transaction reserves candidate risk and position capacity alongside account-wide positions and orders. The executor persists the signal and request, rechecks authorization and forwards a single-use token. At the connector, the request must exactly match an active reserved DEMO intent. Its pending → sent claim commits before broker I/O. Failure between claim and response leaves recoverable state. A market submission cannot use an adverse quote beyond the sizing price; actual broker fills cannot be guaranteed by this check.

Definite rejections can release reservations. Unknown responses, missing evidence and incomplete bookkeeping must remain unresolved. Reconciliation uses live positions/orders, order/deal history and persistent request identifiers where available. Partial TP claims persist before broker I/O; unknown partial outcomes require manual comparison to broker evidence. Break-even/trailing and exits on an owned DEMO position use separate protective checks. An active kill switch is persistent. Exiting the process does not automatically flatten an existing position.

Backtests own their candle provider and analyzers, use opening quotes and spread/slippage assumptions, and do not submit orders. Equity and drawdown use simulated marks; report summaries use observed daily ending equity, while trade-ledger detail uses realized equity. These two series can differ. Tests do not establish profitability or reproduce the broker's queue, tick sequence, stop fills or partial fills.

## Supervised DEMO acceptance sheet

Record timestamp, release hash, Windows/Python/MT5 builds, account mode, symbol specs and a masked account identifier. Keep evidence local; never publish credentials or full account exports.

| Stage | Procedure and required evidence |
|---|---|
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2cfb40b13fb5e6c6cd7fd9a0ca16c7b7971b373907db7381b37723c7edb6975a -->

| Identity and read-only startup | Keep algorithmic trading disabled. Use tools.mt5_readonly against the dedicated logged-in DEMO terminal, record the account verification, symbol, both attachments and native check return code. The trading agent refuses startup without DEMO mutation authorization. Test combined-agent health, second-launch refusal and dashboard shutdown in the separately authorized DEMO phase. |

<!-- /coderabbit-ai-generated:v1 -->
| Clean idle shutdown | Test Ctrl+C and dashboard shutdown separately. Verify Uvicorn exits, snapshot is captured when available, terminal disconnects, PID file is released and restart reconciles. Test the actual deployment supervisor stop mechanism; POSIX SIGTERM results do not certify Windows service stop behavior. |
| Quote and entry | Only with separate operator approval for simulated broker orders: permit algorithmic trading on the dedicated DEMO terminal. Use naturally authorized candidates within all limits. Compare side, executable quote, calculated money risk, broker volume grid, SL/TP, request, reservation and broker IDs. If no safe qualifying order is available, mark this step unverified. |
| Ownership and management | Observe an owned BUY and SELL, including tightening and a permitted TP change. Compare actual deal and remaining volume at partial TP, break-even and trailing changes. Confirm unrelated positions/orders remain untouched. Use offline tests for deliberately invalid inputs. |
| Pending transition | Observe pending placement, fill or cancellation and, if available, partial fill. Record order history including executed/remainder volume, linked deals and position identifiers. Reconcile before/after capacity; repeat across restart. A zero pending count alone is insufficient. |
| Disconnect, crash and restart | In an isolated supervised DEMO session, interrupt connectivity and restart under operator control. Check no duplicate submissions, unresolved outcomes block entries, tracked broker volume and stop agree, and kill state survives. Test unavailable/locked/corrupt DB on a disposable offline copy. Never corrupt the active account's journal. |
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:e7b95bb36f1fabbd276ecf5c7d633e2ea1d5879641df9a5b71312ac8388ebe4c -->

| Rollover and statistics | Compare baseline, daily P/L, trades, peak and account-wide exposure to terminal statements across midnight UTC (and independently verify financing at the configured broker rollover), including a restart. Backtest the same data, config and broker specs twice; compare fill ledger, fees, drawdown and per-strategy decisions to a manual candle replay. |

<!-- /coderabbit-ai-generated:v1 -->
| Sign-off | Reconcile request → order → deal(s) → position → close, outstanding reservations and final snapshot. Independently review evidence, including omissions. Unsupported netting/hedging behavior, ambiguous ownership, missing history, or snapshot discrepancies mean **stop**. Leave entries blocked and use the terminal to supervise existing DEMO exposure. |

If an outcome is uncertain, preserve the DB, logs, broker history and UTC timestamps. Do not resend, delete reservations, manufacture a rejection, or reset the kill switch to resume. Historical candidate matches without exact identifiers need human review. A normal exit, passing offline suite or successful dashboard health response is insufficient for unattended approval.
