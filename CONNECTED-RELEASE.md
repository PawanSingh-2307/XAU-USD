<!-- coderabbit-ai-generated:v1 -->

# Connected repository implementation and acceptance

**Offline engineering: PASS. Commercial operation and native broker acceptance: BLOCKED.** Repository: PawanSingh-2307/XAU-USD. Verified default main, starting commit 5216a4617cbf705e9fd3277b2d8782ea1769ff3f, clean checkout, no tags/open PRs/CI at discovery. The assigned implementation branch is coderabbit/xauusd-platform-hardening/e94095f9. The default branch was not changed. The integration reconciles the previously verified application source (ZIP SHA-256 5b9254bce44b68596e18ad95bae2cf69ae63d1d79027f17b90158c88f865c390) into that checkout plus the changes below.

## Findings and evidence

| ID/severity | Component, reproduction and consequence | Correction and evidence |
|---|---|---|
| MKT-01 HIGH | src/mt5_connector.quote_health → market_data.health_report → entry_gate → agent. Replay a future tick alongside current completed candles: the original summary cannot distinguish a clock error from an absent quote. | Raw paired epochs, UTC, bid/ask, sample duration on monotonic clock, consistency result, last receipt and last processed tick, per-check failures. Shared probe. tests/test_quote_diagnostics.py. No guessed offset or raised age cap. Real incident attribution remains BLOCKED. |
| MSG-01 HIGH | Start two pollers with the same token or return a Telegram Conflict after startup. Older state indicated healthy command service post-failure. | Shared token lease across local release directories, bounded retry, explicit 409 stop, heartbeat and dashboard state, private /market and /status. tests/test_telegram_polling.py and test_telegram_market_status.py. Two hosts can still compete until Telegram emits a conflict; remove duplicate and deliberately restart. |
| RISK-01 HIGH | Candidate orders and concurrent reservations near limits; database/clock uncertainty on restart. Wrong admission or reset baseline can increase exposure. | Account-wide exposure, candidate + durable reserves and transaction limits, immutable UTC baseline, strict peak/unknown state; risk_manager and database_manager. tests/test_utc_portfolio.py and test_n_h01_risk_reservation.py. |
| AUTH-01 HIGH | Try an opening after grant expiry or a reducing action after revocation. An undifferentiated mutation guard can block emergency reduction or permit new risk. | Distinct bound reducing and opening profiles, release/config binding, monotonic deadline, single-use token; ownership and protective geometry still required. tests/test_supervised_live.py and test_contract_boundary.py. |
| DATA-01 HIGH | Change built JS/lockfile after review or launch from a second release directory. Incomplete digest or relative log breaks audit continuity. | live_session.release_digest, canonical mutation journal and fail-closed increasing intent; test_release_clock.py/test_supervised_live.py. |
| BT-01 MEDIUM | In replay, a candle touching a zone does not prove a market fill. Repeated runs must not affect live strategy state. | Shared strategy rules, private worker, actual recheck, cost and gap assumptions, provenance, ledger and reproducibility; tests/test_history_replay.py and test_n_h04_backtest_isolation.py. |
| UI-01 LOW | Stored ledger could be filtered but not sorted; provenance wasn't clear in the study view. | Backtesting.jsx: 17 sortable columns, UTC instant ordering, nulls last, declared source/clock/cutoff and simulation basis. Shared Chromium verified the stored synthetic study and sort control. |
| OPS-01 MEDIUM | Git checkout omitted the tested application changes, built assets and a Windows CI acceptance job. | Connected branch includes application, Vite assets, full manifest, Windows offline CI and authenticated local shutdown helper. CI never invokes the broker probe. Windows CI outcome remains NOT TESTED locally. |

No newly confirmed CRITICAL issue is asserted. Repository-wide coverage and functional boundaries are mapped in PLATFORM-GUIDE.md; per-strategy criteria in STRATEGIES.md, account binding in ACCOUNT-PROFILES.md, replay methodology in HISTORICAL.md. RELEASE-NOTES.md describes the preceding component changes and historical tests. These findings and tests are not a guarantee that every defect has been identified.

## Component acceptance

- **PASS (offline)**: DEMO and supervised LIVE use the same controller, risk, execution, management and reconciliation paths. AUTO is read-only discovery followed by deliberate profile selection. No automatic REAL-account activation. Manual and other-EA risk counts do not confer modification rights. Uncertain mutation results block duplicate submissions.
- **PASS (mock BUY and SELL paths)**: liquidity sweep + FVG; liquidity sweep + CHoCH; BOS + order block; CHoCH + order block; displacement + FVG; liquidity sweep + order block + FVG. See tests/test_strategy_paths.py. No profitability conclusion.
- **ACCEPTED WITH DOCUMENTED LIMITATION**: UTC accounting uses half-open midnight days; legacy SQLite timestamps have no retroactive provenance. Calendar and server clock rules need dated independent evidence. Native positions/deals/orders, market quote clocks and both read-only attachments remain **BLOCKED** on this Linux host.
- **ACCEPTED WITH DOCUMENTED LIMITATION**: reproducible tick/bar imports, split/walk-forward runs, cost stress, sequence analysis, shared strategy logic, charts and persisted downloads. M15/H1/H4 data cannot reconstruct required M5 decisions. Tick availability, fills, liquidity, variable collateral and actual financing require reviewed input; the browser fixture is synthetic, not historical XM validation.
- **PASS (offline)**: migrations on disposable databases, restore and recovery fixtures, authenticated loopback controls, WebSocket session boundaries, single-instance guard, durable audit and risk reductions. Shutdown script acknowledges a request; verify actual exit and exposure. Native terminal shutdown and disk/ACL behavior on Windows require host drills.
- **BLOCKED (operations)**: real Telegram delivery/conflict attribution, current broker quote issue, full Windows deployment, controlled and extended DEMO exercise and independent LIVE eligibility. No grant, real broker order, or DEMO order was created here. No production readiness score.

## Current verification

- CPython 3.11.9, isolated inert SDK and disposable SQLite: python tools/offline_tests.py -q --tb=short → **902 passed in 52.05s**, exit 0. No pytest skips or warnings reported. Focused tests: quote diagnostics 15 passed in 2.61s; Telegram market/status 2 passed in 0.67s. Earlier revisions and resolved failures are distinguished in RELEASE-NOTES.md. No failed assertion in the final integrated run.
- Node 24.21.0: npm ci --no-audit --no-fund and npm run build, production build 5.72s, exit 0. Existing Vite large chunk and mixed import warnings remain. Shared Chromium opened the authenticated dashboard, observed disabled Telegram, rendered the stored study chart and exercised a sortable ledger header. Exhaustive interactive testing on Windows: NOT TESTED.
- python -m compileall -q src tools tests dashboard/backend run_all.py and uv pip check: PASS (45 installed Linux packages). GitHub Windows workflow is included, not evidence of an observed passing Windows run.
- Final package generated from Git; each payload entry is SHA-256 inventoried. Outer archive checksum and Git publication status are supplied separately to avoid circular dependencies.

## Next gate

From a fresh verified extraction with the dedicated DEMO terminal logged in and Algo Trading OFF, run the procedure in FINAL-ACCEPTANCE.md. Collect both read-only attachments and, on failure, the raw tick seconds/ms, sample UTC, age, receipt/processing evidence and individual failed checks. Do not infer GMT+2 from a single session, change freshness, or authorize entry to diagnose the feed. A safe separate DEMO drill is in OPERATIONS.md; LIVE needs a separate independent review.

## Source changes relative to main

The following working-index inventory precedes generation of this report and refresh of its manifest. A = added, M = modified.

~~~text
M	.env.example
A	.gitattributes
A	.github/workflows/windows-offline.yml
M	.gitignore
A	ACCOUNT-PROFILES.md
A	FINAL-ACCEPTANCE.md
M	HISTORICAL.md
M	OPERATIONS.md
A	PLATFORM-GUIDE.md
M	README.md
A	RELEASE-MANIFEST.json
A	RELEASE-NOTES.md
A	STRATEGIES.md
M	SUPERVISED-LIVE.md
M	config/logging.yaml
M	config/replay.synthetic.json
M	config/settings.yaml
M	dashboard/backend/main.py
A	dashboard/backend/replay_jobs.py
A	dashboard/frontend/dist/.vite/manifest.json
A	dashboard/frontend/dist/assets/index-B2E1tlc1.js
A	dashboard/frontend/dist/assets/index-K0WklRoK.css
A	dashboard/frontend/dist/index.html
M	dashboard/frontend/package-lock.json
M	dashboard/frontend/package.json
M	dashboard/frontend/src/App.jsx
M	dashboard/frontend/src/components/DashboardComponents.jsx
M	dashboard/frontend/src/components/Layout.jsx
M	dashboard/frontend/src/hooks/useLiveUpdate.js
M	dashboard/frontend/src/pages/Backtesting.jsx
M	dashboard/frontend/src/pages/Dashboard.jsx
M	dashboard/frontend/src/pages/History.jsx
M	dashboard/frontend/src/pages/Positions.jsx
M	dashboard/frontend/src/utils/format.js
M	dashboard/frontend/vite.config.js
M	src/backtesting/engine.py
M	src/backtesting/metrics.py
A	src/backtesting/pdf.py
M	src/backtesting/reports.py
A	src/broker_grid.py
M	src/config_loader.py
M	src/dashboard_auth.py
M	src/database_manager.py
M	src/entry_gate.py
M	src/gate_token.py
M	src/indicators.py
M	src/live_session.py
M	src/logger.py
M	src/main.py
M	src/market_data.py
M	src/market_structure.py
M	src/mt5_connector.py
A	src/mt5_time.py
M	src/mutation_audit.py
M	src/order_executor.py
A	src/quote_health.py
M	src/risk_manager.py
M	src/signal_validator.py
M	src/smc_strategy.py
M	src/telegram_bot.py
A	src/telegram_polling.py
M	src/trading_controller.py
A	tests/test_contract_boundary.py
M	tests/test_execution_lifecycle.py
M	tests/test_hardening.py
M	tests/test_hedge_and_readonly.py
A	tests/test_history_jobs.py
M	tests/test_history_replay.py
M	tests/test_m10_spread_gate.py
M	tests/test_market_data_freshness.py
M	tests/test_mt5_connector.py
M	tests/test_n_h02_drawdown_peak.py
A	tests/test_operator_release.py
M	tests/test_phase2c_plan_reconfirmation.py
A	tests/test_quote_diagnostics.py
A	tests/test_release_clock.py
M	tests/test_remediation.py
M	tests/test_supervised_live.py
A	tests/test_telegram_market_status.py
A	tests/test_telegram_polling.py
M	tests/test_trading_controller.py
A	tests/test_utc_portfolio.py
M	tools/database_backup.py
M	tools/history_replay.py
A	tools/identify_account.py
M	tools/mt5_readonly.py
M	tools/offline_tests.py
A	tools/replay_fixture.py
A	tools/replay_worker.py
A	tools/start_demo.ps1
A	tools/stop_agent.ps1
A	tools/verify_release.py
M	tools/windows_acceptance.ps1
~~~
