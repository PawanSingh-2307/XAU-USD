<!-- coderabbit-ai-generated:v1 -->

# Complete application: XAUUSD Production Candidate

## A. Actual source changes

The archive root contains run_all.py, src/smc_strategy.py, src/mt5_connector.py, src/backtesting/, dashboard/backend/, dashboard/frontend/src/, dashboard/frontend/dist/, config/, tests/ and tools/. The recoverable starting source was XAUUSD-Supervised-Platform.zip, SHA-256 0092288f9fbb8d200ef8bd66ad4d7479819eb888384c35b0d2c5ef2fe9e130a2. All 158 manifest entries matched the workspace checkout. Both earlier ZIPs, the original repository and private state remain untouched. The named Windows D: directory was not mounted or modified. The separate staging utility checks source identity locally.

| File | Change |
|---|---|
| src/telegram_polling.py (new) | An OS-backed SQLite writer lease per token shared across local releases and trading modes. Different tokens do not block each other. Process death releases ownership without deleting lock files. |
| src/telegram_bot.py | Idempotent polling lifecycle, observed successful heartbeat, bounded retries and backoff, cleanup, conflict handling and last successful UTC response. |
| dashboard/backend/main.py and dashboard/frontend/src/pages/Dashboard.jsx | Authenticated status and live monitoring display the observed command polling state and last successful UTC response separately from MT5 or entry permission. |
| tests/test_telegram_polling.py (new) | Process-level exclusion/crash recovery, duplicate start, 409 conflict, missing or stale response, bounded retries and startup cleanup. |
| tools/start_demo.ps1 (new) | Windows launch helper for an explicitly enabled DEMO profile. Does not enable trading. LIVE retains its separate console launcher and authorization checks. |
| dashboard/frontend/dist/, RELEASE-MANIFEST.json and RELEASE-NOTES.md | New frontend production build, hashes and this report. Replaced old hashed JS asset; no source or tests removed. |

## B. Implemented functionality

Six SMC strategies feed expiring plans, reconfirmation, sizing, reservations, single-use authorization, audited execution and recovery. Position management includes partial closes, break-even and trailing. DEMO and LIVE share the engine with distinct account identity and policy. REAL identity alone cannot authorize LIVE. See STRATEGIES.md, ACCOUNT-PROFILES.md and SUPERVISED-LIVE.md.

Raw quote seconds/milliseconds, bid/ask, age and contract are checked separately. Future ticks fail; historical candles do not prove a healthy quote. Completed candles synchronize by timeframe. UTC risk day and financing rollover are separate. The actual Windows quote incident requires fresh native evidence; no guessed timezone or relaxed freshness is supplied.

Imported-file backtesting uses shared strategy logic, execution costs, walk-forward and holdout windows, sequence analysis, recorded decisions and ledger. The authenticated backtesting workspace supports creation, cancellation, progress, charts, filters, comparisons and stored PDF/CSV/JSON exports. Live dashboard panels reflect broker and application state, pending positions/orders, quote and gate reasons, risk, journal and emergency controls. See PLATFORM-GUIDE.md and HISTORICAL.md. Synthetic scenarios test mechanics, not broker performance.

Telegram displays healthy polling only after a successful getUpdates response, including an empty response. Starting, retrying, unresponsive, duplicate_local_owner, telegram_conflict, access_refused, poll_failed, stopped and disabled are not healthy. Local duplicates never start a second client. A remote 409 stops polling, logs a conflict-specific alert and does not restart automatically. Check for another host or a webhook; stop the conflicting consumer, then restart the intended process. Do not delete a lock to force takeover. Local releases must share the same canonical state directory; cross-host detection relies on Telegram's own response. Command polling and outbound notifications are separate capabilities.

## C. Verification

Actual release source root, Linux x64, CPython 3.11.9 and Node 24.21.0. All trading tests used an inert SDK.

| Check | Result |
|---|---|
| python tools/offline_tests.py -q tests/test_telegram_polling.py --tb=short | Initial 3 passed/1 failed (0.66s, exit 1): test used a method object instead of calling is_running(). Corrected the invocation. Rerun 4 passed (0.51s); final expanded run 6 passed (0.53s), exit 0. |
| python tools/offline_tests.py -q --tb=short | First 896 passed (54.33s). Final **898 passed, 0 failed, 0 skipped**, no pytest warnings, 53.56s, exit 0. Includes execution/reconciliation, six BUY/SELL strategy paths, risk, timestamps, replay, API and recovery. |
| npm ci --no-audit --no-fund; npm run build (dashboard/frontend) | Both exit 0. Vite built production assets in 5.49s. Nonfatal large chunk and mixed import warnings, plus a transitive deprecation at installation. |
| Shared Chromium via coderabbit-agent-browser | Authenticated API returned Telegram disabled, healthy=false and no heartbeat. UI showed that state; actual stored synthetic study, all 11 chart series, side filter, trade detail and comparison rendered. No separate frontend unit-test script configured. |
| python -m compileall -q src dashboard/backend tools tests run_all.py; AST parse all 116 Python files; uvx --from ruff==0.12.12 ruff check --select E9,F63,F7,F82 src tools run_all.py dashboard/backend; uv pip check --python /tmp/xenv/bin/python | All passed, 45 installed Linux packages compatible. |
| DatabaseManager.create_tables() twice and tools.database_backup.verify() against a disposable SQLite fixture | Schema version 1, integrity and foreign-key checks passed. No actual account DB migrated. |
| python -m tools.mt5_readonly --symbol GOLD --max-age 60 | Platform guard refused (exit 2) before SDK import: native Windows x64 CPython 3.11.9 required. This is **not** a native pass. |

## D. Release

Compare the external SHA-256 checksum before extraction. From the extracted root run python tools/verify_release.py. See PLATFORM-GUIDE.md for Windows deployment, backup and restore; OPERATIONS.md for controlled DEMO; FINAL-ACCEPTANCE.md for native checks. No secrets or private state are supplied.

## E. Remaining blockers

The actual Windows source identity, Windows installation and NTFS locking, both native MT5 read-only attachments, actual quote-clock provenance and real Telegram delivery are not verified on this revision. No actual orders, grants or external notifications were made. Keep LIVE disabled and do not submit DEMO trades without separate authorization. This is an engineering release for operator acceptance, not commercial or LIVE approval.

From the fresh extraction, with the already logged-in dedicated hedging DEMO account and Algo Trading OFF:

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\tools\windows_acceptance.ps1" -ReadOnly -Symbol GOLD -MaxQuoteAge 60
~~~

If blocked, retain the safe error and raw/normalized quote fields. Do not share .env, passwords or account numbers.
