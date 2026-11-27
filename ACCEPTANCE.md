<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:f13c96734e7c9f37d8733c1a8f487099ba57322ed3d81d946a07b794973a31b3 -->

# Historical replay and supervised-session candidate

The sections headed **Previous release evidence** below describe commit a8500ce only. The current release adds historical file and tick replay, rolling forward and holdout windows, a separate supervised LIVE route, explicit DEMO opt-in, twelve synthetic strategy-side lifecycle scenarios, exact contract selection, ticket-scoped hedge tests and partial-close volume confirmation. Use the accompanying release test report for the final extracted-tree count and SHA-256. The original six-strategy scenarios are deliberate deterministic engineering fixtures, not historical validation. The public-source data fetch was rate-limited and no attributable XM history was supplied. Read-only Windows, native XM DEMO fills and LIVE eligibility remain blocked. Native order_check is never an execution.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:e7fda0350f58024977c365235c62083077ad4f987ccf19db8ef2a7e67c500376 -->

## Current release evidence

On Ubuntu 26.04.1 x64 and CPython 3.11.9, the extracted candidate passed **778 tests in 39.51 seconds** with `python tools/offline_tests.py -q --tb=short`. The test runner used a temporary SQLite journal and inert SDK; no broker terminal was contacted. Compared with a8500ce, all 52 prior test paths and all 1,172 original Python assertion statements remain. Older fixtures now explicitly configure an authorized fake DEMO account when testing a downstream guard.

All six BUY/SELL production-path scenarios reached a persisted plan, executed and partially closed, reloaded SQLite, blocked duplicate partial exits and reconciled the final TP or SL to the ledger. Their four price streams are designed synthetic inputs. Separately, 9,360 flat synthetic M5 bars (SHA-256 7cc42732f11b64addbce043952346cdb564e3b71eeb1309d5e9352eaac9d7285) produced **zero trades** across all 35 chronological strategy/portfolio windows. The two complete report directories were byte-identical. Neither experiment validates profitability, market regimes or XM execution quality.

| Acceptance gate | Status | Evidence or prerequisite |
|---|---|---|
| A: Offline engineering | PASS | 778 offline tests, isolated hedge and fault scenarios, two reproducible runs, frontend build, dependency audits. No claim about untested native behavior. |
| B: Historical strategy validation | BLOCKED | No attributable real market export and reviewed broker assumptions. |
| C: Windows host | BLOCKED | Requires the target Windows host and read-only native terminal probe. |
| D: MT5 DEMO | BLOCKED | Read-only Windows acceptance and separately authorized supervised DEMO account required. |
| E: LIVE engineering completeness | NOT TESTED | Opening, prevention of duplicate sends, expiring authority, separate journal, owned hedge management, partial fill/cancel and delayed history tested with inert adapter. Complete supervised launcher-to-shutdown lifecycle with concurrent position changes across processes not demonstrated. |
| F: LIVE operational eligibility | BLOCKED | Independent review, native acceptance and explicit future operator authorization outstanding. |

See HISTORICAL.md for assumptions and outputs, OPERATIONS.md for Windows commands, and SUPERVISED-LIVE.md for authority and revocation semantics. Earlier evidence follows for provenance.

## Previous release evidence: a8500ce

<!-- /coderabbit-ai-generated:v1 -->


<!-- /coderabbit-ai-generated:v1 -->

**Disposition: suitable for offline evaluation and supervised Windows host checks. Neither unattended DEMO nor LIVE is approved.** 728 offline tests passed on the extracted runtime. This was Ubuntu 26.04.1 x64, CPython 3.11.9, SQLite, Node 24, synthetic broker records and an inert MT5 import adapter confined to temporary test copies. The native SDK never sent an order. No broker account or Telegram credentials were used.

## Inputs and scope

The configured Git baseline was `bf45aed4b529df844b568b2326df7a346295234e`; the previous candidate `596d9ff517cf1198f122c3561602bf564737f434` was its direct child. Work stayed on the assigned separate candidate branch. The previous archive and original Git history remain intact. This release includes the trading source, dashboard source/build, tests, deployment template, portable offline test harness, Windows dependency lock, backup/migration tools, and runbooks. Historical databases, credentials, logs, lock files, node_modules, source maps and obsolete backup copies are not deployable artifacts and are excluded. No historical price dataset was supplied.

## Implementation and test evidence

| Area | Defect or gap addressed | Evidence and limits |
|---|---|---|
| Execution intent / recovery | A lost reply or failed SQL response write could leave ambiguous status; heuristic or position-only matches could misidentify fills. | `tests/test_execution_lifecycle.py`: real executor, SQLite file, connector and fake SDK; acceptance then None, timeout retcode, transport exception, SQLite trigger abort. Reopen, block duplicate, ignore wrong tag, accept delayed matching evidence, and release only on terminal evidence. No resubmission from missing history. |
| Reservations and limits | Daily or pending capacity could be overbooked; a kill switch could change between gate and claim; an orphan scan could release a still-unresolved reservation. | Concurrent entry attempts at the final daily, pending and position slot; transactional orphan recovery including unresolved closure; last-moment kill activation. Full monetary exposure race also covered at SQLite admission level. The database cannot serialize broker activity from unrelated clients. |
| Independent connector boundary | Native wheel lacked two referenced symbol-filling constants; terminal preflight and independent monetary loss verification were absent. Netting mixes ownership. | Terminal-supported filling bitmask, native `order_check`, `order_calc_profit` compared with persisted risk, and final identity check. Simulated account switches, netting refusal, overbudget/nonfinite loss, raw protection and claim replay tests. Native Windows wheel inspected statically; not executed. |
| Standby/kill stop | Unreadable or malformed reconciliation markers could look clear. | Marker errors and failed writes fail closed; restart a disk-backed ledger with active stop and verify opening denied and owned DEMO cancellation still reaches fake SDK. Entry gates remain separate from risk reduction. |
| Partial fills, closures, recovery | A partial exit or lone exit deal could be mistaken for full closure; identifiers can differ across order/position APIs. | Partial pending fill → remainder cancelled → delayed deal history → restart: check live volume, SL, position identifier and release; partial market acknowledgement retains uncertainty; volume-balanced closed ledger uses weighted prices. Unsupported close/reversal history stays unresolved. |
| Pending cancellation and shutdown | Acknowledgement or an empty pending query could look like successful cleanup. | Order and deal history, journal state, snapshot refresh, disconnect and lock handling; actual Linux signal subprocesses. Windows Ctrl+Break path is provided but was not executed. |
| Journal, plans and migration | Unlabelled or mismatched journals could be reused; migrations could mark ambiguous requests superseded, or continue with duplicate closed trades. A crash during plan submission could rearm it. | Identity-bound DEMO journal, additive schema, uniqueness, atomic plan claim, persisted reconfirmation and plan→signal→request link. Verified copy migration and backups, including non-destructive refusal and stop preservation. |
| SMC and market data | Sampled ticks could invent bar extremes; reconfirmation could reuse stale or contrary evidence, including opposite sweep side. Some timeframe parameters did not control underlying checks. | Confirm completed candles from broker rates; invalidate failed rollovers; real strategy reconfirmation on BUY/SELL with one condition removed at a time. Plan role settings persisted; changed roles invalidate old evidence. Default strategy thresholds preserved. |
| End to end | Prior suite mostly tested subsystems separately. | One deterministic displacement/FVG series runs through real analyzers, SQLite plan, real validator/sizing, executor, fake SDK, protective state and the reconstructed closed ledger; re-analysis does not duplicate the plan. This uses synthetic session/news/freshness conditions. Other strategies have component/reconfirmation coverage rather than equivalent broker lifecycle replays. |
| Backtesting and reporting | Daily equity and realized reports disagreed at broker rollover; flat trades distorted streaks; a losing trade could be reported as largest win. | Broker-day calculation persisted with new reports, including month boundary tests. Old reports lacking a rollover retain the historical UTC reporting convention. OHLC-based fills, charges and conservative stop ordering are approximations; no evidence of profitability. |
| Operator controls / audit | Cached account figures could appear current; no dedicated request/reservation view; browser token prompt disrupted initial navigation; broker mutation evidence was incomplete. | Authenticated journal endpoint tests include an absent token, persisted order, active reservation, no raw payload. UI marks unverified accounts and LIVE unavailable. Local append/flush intent and response share a correlation ID; response audit failure stays uncertain. Structured logs escape content and redact configured credentials. Delivery failures increment notification drop counter. |
| Installation | Missing direct HTTP test/runtime dependency; no cross-resolved Windows install or verified migration command. | Direct HTTPX pin; hash-locked Windows x64 resolution; database backup and migration CLI, source preserved. Windows installation and native behavior remain untested. |

## Validation commands and outcomes

All pytest commands below run as `/tmp/xenv/bin/python tools/offline_tests.py -q --tb=short` followed by the stated selectors, from the candidate root unless a release path is given. The runner creates an isolated copy and injects synthetic configuration. Counts on successive revisions overlap; do not add them.

| Selector(s) / stage | Observed result |
|---|---|
| `tests/test_execution_lifecycle.py` (early suites) | 8 passed, then 14 passed after expansion. |
| Early combined safety checks | 128 passed, 1 failed; cancellation history lookup used a missing timedelta import. Repaired. |
| `tests/test_market_data_freshness.py tests/test_phase2c_plan_reconfirmation.py tests/test_n_h01_risk_reservation.py tests/test_execution_lifecycle.py tests/test_phase3b_fill_then_close.py tests/test_hardening.py` | 123 passed. |
| `tests/test_execution_lifecycle.py tests/test_order_executor_bookkeeping.py tests/test_position_recovery.py tests/test_closed_trade_accounting.py` | 30 passed. |
| `tests/test_execution_lifecycle.py -k candle_series` (also diagnosed with `-q --tb=no --log-cli-level=DEBUG`) | Initially failed because synthetic setup geometry did not qualify. Exact-price fixture repaired; 1 passed, 14 deselected. Production RR constraint unchanged. |
| `tests/test_execution_lifecycle.py tests/test_remediation.py tests/test_phase3d_pending_cancel_failures.py tests/test_position_recovery.py tests/test_backtesting_costs.py` | 108 passed, 2 failed. Corrected ORM primary-key assumption on legacy journal inspection and filled in the market-test symbol specification. |
| `tests/test_execution_lifecycle.py tests/test_phase1_c03_live_boundary_full.py tests/test_mt5_connector.py` | 96 passed. |
| `tests/test_n_h01_risk_reservation.py tests/test_phase3c_partial_and_uniqueness.py tests/test_order_executor_bookkeeping.py tests/test_execution_lifecycle.py` | 52 passed, 2 failed: fake SDK lacked the real partial retcode. Fixed fixture. |
| `tests/test_phase2c_plan_reconfirmation.py tests/test_order_executor_bookkeeping.py tests/test_execution_lifecycle.py tests/test_remediation.py tests/test_mt5_connector.py` | 183 passed, 2 failed: test helper copied MagicMocks instead of numeric MT5 constants and misreported margin mode. Changed helper to import the independent SDK/adapter. |
| `tests/test_mt5_connector.py tests/test_phase1_c03_live_boundary_full.py tests/test_order_executor_bookkeeping.py` | 81 passed. |
| Full suite (first extracted build): `cd /tmp/xau-master-release/xauusd && /tmp/xenv/bin/python tools/offline_tests.py -q --tb=short` | 717 passed, 4 failed: old private sweep-helper signature and three transport fixtures omitted the success retcode. All four repaired; no safety assertions removed to get green. |
| `tests/test_hardening.py tests/test_phase1_executor_token_passthrough.py tests/test_phase1_gate_recheck.py tests/test_execution_lifecycle.py tests/test_mt5_connector.py tests/test_remediation.py` | 145 passed. |
| `tests/test_execution_lifecycle.py tests/test_hardening.py tests/test_mt5_connector.py` | 107 passed including terminal risk estimate refusals. |
| `tests/test_htf_alignment.py tests/test_phase2c_plan_reconfirmation.py tests/test_execution_lifecycle.py tests/test_n_h04_backtest_isolation.py` | 124 passed including configurable frame roles. |
| Final full suite: `cd /tmp/xau-master-final/xauusd && /tmp/xenv/bin/python tools/offline_tests.py -q --tb=short` | **728 passed in 16.18 s**, exit 0. No failures or skips reported. The final documentation/report additions do not change the tested executable, test or configuration payload. |

Build and audit checks:

- `uv pip compile requirements.txt --python-version 3.11.9 --python-platform x86_64-pc-windows-msvc --only-binary :all: --generate-hashes --no-emit-index-url -o requirements-windows.lock`: resolved 47 packages. The pinned MT5 5.0.6180 CPython 3.11 Windows x64 wheel inspected had SHA-256 `af901f0ca6cc487874af482b53f297f21f07887fe0b81017025ae7355d6df90b`.
- `uv pip check -p /tmp/xenv/bin/python`: 45 installed Linux packages compatible. `uv pip freeze -p /tmp/xenv/bin/python` followed by `uvx --python /tmp/xenv/bin/python pip-audit -r /tmp/xau-freeze --no-deps --disable-pip` and the same audit with `-r requirements-windows.lock`: no known advisories returned. This checks published advisories, not native integration or system security.
- From `dashboard/frontend`: `npm ci --ignore-scripts`, `npm run build`, `npm audit --json`: build passed, audit reported zero advisories. Vite warned about bundle size and an ineffective dynamic import. Cloud preview served the built HTML; `coderabbit-agent-browser open http://127.0.0.1:4173/journal` and new-tab recovery could not complete after an old modal blocked the shared tab. The final UI has **not** passed a visual or authenticated browser acceptance test. The JSON API was tested with ASGI; a static preview does not operate a broker.
- `git diff --check`, ZIP CRC check, byte comparison to release input files and SHA-256 generation are packaging checks. The ZIP excludes operator state. Verify the separately supplied checksum in PowerShell with `Get-FileHash -Algorithm SHA256 .\xauusd-engineering-candidate.zip`.

## Contract changes and residual risk

The previous tests expected an unresolved close to release a reservation and duplicate closed trades to be tolerated at startup. Those expectations were changed to protect capital and preserve both duplicate rows for investigation. Sampled intrabar quotes no longer stand in for terminal OHLC extremes. The duplicate-reservation cleanup test now exercises the SQLite update rather than just observing a mocked method call. No original test module was removed. The legacy LIVE-helper tests cover isolated denial logic; their names cannot establish an enabled or validated production LIVE route.

**High:** Native Windows/MT5 broker behavior is unknown. No proven safe cancellation of a hung native call. No independent LIVE sign-off or usable LIVE execution route. Never infer a cancel from an empty order list. A stripped/rewritten tag, an old record without a ticket, delayed or insufficient deal history, partial closure, or an interrupted SUBMITTING plan may require manual resolution. A DB lost entirely cannot prove the historical equity peak; recover the authentic journal, do not bootstrap the same account on a blank one.

**Medium:** Database locks cannot constrain other terminals; all-account monetary exposure may conservatively count a reservation alongside visible pending exposure. Dedicated hedging account required. Per-symbol limits are enforced by the configured single-symbol execution model and aggregate cap; an independently configurable portfolio of per-symbol risk limits is not offered. Timeframe roles use supported M5/M15/H1/H4 bars; simulations still sample M5 as their base clock. A broker statement must verify currency conversion, gap/slippage risk, commissions, history retention and volume linkage. Candle replay is not tick replay; no historical out-of-sample or walk-forward study was run. Formal test coverage of every strategy from raw candles to exit, all management stages in one replay, and actual dashboard controls in a browser remains incomplete.

**Operational:** No signed, tamper-proof external audit store or secure secret vault is provided. Local logs need disk monitoring/archiving. Protective actions prioritize risk reduction if the intent sink fails and cannot promise a complete audit in a storage outage. Fixed UTC rollover requires review at DST changes. Notification delivery is best effort. Review the calendar provider before enabling the news filter. Dashboard is loopback only. No unattended deployment, strategy profitability or LIVE readiness claim.

| Readiness state | This release |
|---|---|
| 1 — OFFLINE VERIFIED | Full offline suite green, both dependency advisories checks clean; **partial evidence, not a production sign-off**. Browser acceptance and historical strategy validation are outstanding. |
| 2 — WINDOWS HOST VERIFIED | Not attained. Execute the host drill from OPERATIONS, including console termination, process groups, lock contention and SQLite restart. |
| 3 — MT5 DEMO VERIFIED | Not attained. No native terminal, XM account, real broker contract data, partial fills or reconciled broker statement here. |
| 4 — LIVE ELIGIBLE | Not attained. No activation command, configuration fallback, automatic promotion or real-money order. |

See ENGINEERING for control/strategy mapping, backup and migration, and OPERATIONS for exact Windows installation, startup, stop and the supervised acceptance sheet.

## Changed files since the previous candidate

- `.env.example`
- `.gitignore`
- `ACCEPTANCE.md`
- `ENGINEERING.md`
- `OPERATIONS.md`
- `README.md`
- `config/logging.yaml`
- `dashboard/backend/main.py`
- `dashboard/frontend/src/App.jsx`
- `dashboard/frontend/src/components/Layout.jsx`
- `dashboard/frontend/src/pages/Dashboard.jsx`
- `dashboard/frontend/src/pages/Journal.jsx`
- `dashboard/frontend/src/services/api.js`
- `requirements-windows.lock`
- `requirements.txt`
- `run_all.py`
- `src/backtesting/engine.py`
- `src/backtesting/metrics.py`
- `src/backtesting/reports.py`
- `src/config_loader.py`
- `src/database_manager.py`
- `src/logger.py`
- `src/main.py`
- `src/market_data.py`
- `src/mt5_connector.py`
- `src/mutation_audit.py`
- `src/order_executor.py`
- `src/risk_manager.py`
- `src/smc_strategy.py`
- `src/trade_manager.py`
- `tests/offline/MetaTrader5.py`
- `tests/test_execution_lifecycle.py`
- `tests/test_hardening.py`
- `tests/test_market_data_freshness.py`
- `tests/test_mt5_connector.py`
- `tests/test_n_h01_risk_reservation.py`
- `tests/test_order_executor_bookkeeping.py`
- `tests/test_phase1_c03_live_boundary_full.py`
- `tests/test_phase1_executor_token_passthrough.py`
- `tests/test_phase1_gate_recheck.py`
- `tests/test_phase2c_plan_reconfirmation.py`
- `tests/test_phase3b_fill_then_close.py`
- `tests/test_phase3c_partial_and_uniqueness.py`
- `tests/test_phase3d_pending_cancel_failures.py`
- `tests/test_remediation.py`
- `tools/database_backup.py`
- `tools/offline_tests.py`
- `tools/prepare_journal.py`
