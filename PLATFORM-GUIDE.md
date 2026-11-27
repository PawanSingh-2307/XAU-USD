<!-- coderabbit-ai-generated:v1 -->

# Operator guide: installed platform

Start with a clean extraction on the dedicated Windows host. No LIVE authorization file is supplied. Do not mix historical data, journals or environment files from other accounts. This release does not establish that the Windows quote incident has cleared.

## Component and dependency map

| Boundary | Inputs → work → durable result |
|---|---|
| Host lifecycle | Interactive Windows session, logged-in terminal → run_all.py → controller, supervised worker and loopback dashboard. A second owner must not take over the first process's lock. |
| Account and clocks | Separate DEMO/LIVE profile, native terminal identity → mt5_connector, mt5_time and quote_health → UTC samples with raw evidence and precise refusal reasons. AUTO discovery never changes the connected account. |
| Signals | Completed candles → market_data, market_structure, liquidity, order_blocks, fair_value_gaps, indicators and smc_strategy → expiring trade plans; see STRATEGIES.md. |
| Entry | Reconfirmed plan or explicitly attributed manual request → signal_validator, entry_gate, risk_manager → single-use token and durable risk reservation; order_executor and connector repeat checks before mutation. |
| Broker state | Order intent → mutation journal → broker response and subsequent reconciliation → order, position, deal and reservation updates; trade_manager handles the owned position. Unknown outcomes stay unresolved. |
| Supervision | SQLite state, persistent kill switch, release-bound console authorization → trading_controller → restricted dashboard and Telegram controls. Status observations do not issue execution tokens. |
| Historical testing | Imported CSV + reviewed JSON → isolated replay_worker → same strategy functions, simulated account and execution → immutable run files, chart series and export ledger. No native SDK in this worker. |

## Windows operation, upgrades and restore

1. Compare the ZIP SHA-256 with the separately supplied value: `Get-FileHash -Algorithm SHA256 .\XAUUSD-Supervised-Platform.zip`. Extract into a new directory. From the root run `python .\tools\verify_release.py` before installing, editing configuration or rebuilding assets. This checks the shipped files; an independently trusted outer checksum is still necessary.
2. Follow FINAL-ACCEPTANCE.md and OPERATIONS.md for the locked x64 environment and two read-only attachments. Keep the terminal under the dedicated interactive Windows user. Closing the Windows session or stopping the console may change terminal availability. Do not install an unattended service on the basis of these tests.
3. Configure a private environment from .env.example; keep the dashboard on loopback and set its secret. Use ACCOUNT-PROFILES.md for the verified account and its limits. Private files, DBs, logs, dataset profiles and journal backups require restrictive NTFS ACLs. The provided configurations do not approve DEMO or LIVE mutations.
4. Preserve the old release and state. Before an upgrade, stop new entries, reconcile exposure and reservations, verify the kill switch, stop the application and ensure the account is supervised. Run the backup, verification and restore commands below on private local NTFS. Include the canonical mutation journal and configuration in a separate private backup while stopped. Test restores into a new directory; never restore over an active or uncertain ledger.
5. Start the replacement only after the restored copy and original terminal state agree. A newer SQLite schema blocks older software. Rollback means restoring the matching application and **reconciled** state; never roll back to a snapshot from before a real broker mutation. Never copy a LIVE grant between processes. Follow SUPERVISED-LIVE.md for the independent decision. A zero-row local query cannot prove a flat brokerage account.

~~~powershell
$Python = '.\.venv\Scripts\python.exe'
& $Python -m tools.database_backup backup $SourceLedger $NewBackup
& $Python -m tools.database_backup verify $NewBackup
& $Python -m tools.database_backup restore $NewBackup $NewRestorePath
& $Python -m tools.database_backup verify $NewRestorePath
~~~

Supply operator-selected paths on the local disk. Destinations must not exist. Retain source journals, including any legacy records with unknown timestamp provenance. Do not reinterpret them to make a risk day balance.

## Monitoring and incident diagnosis

Sign in with the local dashboard bearer. The live page separates terminal connectivity, native permissions, quote health, application supervision, paused state, and the last gate observation. A historical successful observation is not permission for the next entry. Inspect the quote fields and failed checks together. Review account-wide exposure versus owned positions, pending orders, and the execution journal before considering emergency flattening complete. In the private Telegram chat use /status, /positions, /balance, /risk, /history or /performance. /kill requests a durable entry stop; it does not close a position.

A quote two hours in the future with a healthy candle cache still blocks entry. Compare both native tick fields, the normalized UTC timestamp, age, symbol visibility, terminal connection and permissions in the read-only probe. An absent quote is not proof of market closure. Do not guess a timezone or extend the freshness cap. See FINAL-ACCEPTANCE.md for source-specific clocks. If a timezone is not independently established for the server and dates in question, leave trading blocked.

## Backtesting workspace

Install a reviewed CSV and matching JSON under data/historical/datasets (matching basename; no links). The selected pair defines symbol, source resolution, cutoff, price basis, contract and currency assumptions. Never put credentials there. Select Backtesting, dataset, evaluation dates, enabled strategies, capital, risk and execution assumptions. The server validates the request, permits one file replay at a time, exposes progress, and publishes a completed report atomically. Cancelled studies do not appear as completed. Original data and the profile remain available.

Select a stored study and evaluation. Chart series, ledger, entry/exit costs, individual execution legs, comparison pins, JSON and CSV exports use those stored observations. Print/save PDF uses the browser's print dialog. Zero trades means no trade statistics to estimate. Previous database reports are separate from reproducible file studies. To generate an explicitly synthetic input pair, run `python -m tools.replay_fixture <new-directory>`; see HISTORICAL.md for CLI operation and the limitations of ticks and OHLC.

The profile may declare `account_currency` (three uppercase letters). All supplied currency amounts and tick valuation must already be in that currency. For a **linear** contract only, optional `linear_margin: {"leverage":100,"quote_to_account":1}` models per-lot collateral as the greater of the reviewed fixed amount and price × contract size × quote-to-account FX ÷ leverage. The example means 100:1 and par FX; neither is a broker default. Existing exposure is valued at the same current mark. Do not use this static conversion for a different period or nonlinear contract without independent justification.

## Before distribution

Complete native host acceptance, controlled and extended DEMO observation, restore and restart drills under the actual interactive user, reviewed historical tick-data studies including both DST boundaries, and Telegram delivery/access tests. Verify third-party redistribution terms, exact broker/execution contracts, dependency advisories, signing and a trusted external checksum channel. A checksum distributed next to a modified archive without a trusted channel cannot authenticate its publisher.