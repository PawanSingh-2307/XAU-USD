<!-- coderabbit-ai-generated:v1 -->

# XAU/USD engineering and acceptance

## Source and deployment boundary

This release builds on candidate `596d9ff517cf1198f122c3561602bf564737f434`, whose parent is the supplied Git baseline `bf45aed4b529df844b568b2326df7a346295234e`. There was no independently supplied Claude export to authenticate against that baseline. Old backups and runtime artifacts in the Git history are not deployable source. Start from the release directory with its own virtual environment. Keep private settings, SQLite and backups on operator-controlled storage.

## Lifecycle and authoritative records

| Stage | Owner and evidence | Failure behavior |
|---|---|---|
| Startup | `run_all` owns the agent and Uvicorn. `TradingAgent` takes the instance lock, validates mode/limits and binds the local journal to mode, configured login, server, symbol and magic. The connector must separately verify the actual terminal. | A different identity, startup failure or unresolved broker state cannot authorize new exposure. |
| Market analysis | The market data engine resynchronizes OHLC from terminal rates. Structure, liquidity, FVG and order-block analyzers read completed bars. H4 is primary bias, H1 confirms structural strategies; M15 and M5 carry setup and entry evidence. | Missing or invalid rates, unconfirmed rollover and stale quotes block entries. A fixed UTC rollover must be checked against the broker, including DST changes. |
| Plan / wait | Each enabled strategy emits price, direction, stop, target, expiry and structured evidence. A database index protects against duplicate setup identity. | Expired/invalid geometry or evidence is rejected. Identical levels and evidence may conservatively suppress a new opportunity. |
| Reconfirmation / risk | Refresh analyzers, check the originating zones/structure, executable side and gate. Claim WAITING → SUBMITTING and persist the reconfirmation. Automated and manual entries share the downstream executor. | Failed evidence invalidates the plan. A consumed plan without a surviving linked request requires human review; it is not automatically rearmed. |
| Submission | Candidate risk, daily/pending capacity and position slots use an SQLite write transaction. Request data and unique broker comment identify the intent. After quote/protection checks, terminal preflight, token and single-use SQLite claim, recheck account and send. | Uncertain response or failed journal write blocks retries. A preflight is not a fill guarantee. The terminal and SQLite do not participate in a common transaction. |
| Position management | Track original stop/risk, broker volume, partial-exit intents, break-even and trailing state. Protection changes require ownership; a stop cannot be removed or loosened. | Ambiguous partials keep exposure reserved. Netting cannot prove isolated position ownership: block entries and position changes; cancel only specifically verified, owned pending orders. |
| Reconciliation / closure | Link request → broker order → entry deals → durable position identifier → exit deals. Check volumes and terminal remainder history; persist a closed ledger only on balanced evidence. | A missing order, a comment by itself, or a lone exit is insufficient. Undated, ambiguous, retained-history-limited and legacy records can require manual reconciliation. No automatic kill-switch reset. |
| Shutdown / outcome review | Mark shutdown, stop market feed, cancel per policy, query owned pending orders and journal, record final refreshed snapshot, disconnect, stop notifications, release lock last. Closed trades feed daily limits and performance reports. | Failed cancellation/history, unresolved requests under cancel policy or snapshot/disconnect errors make shutdown fail. Open positions are not automatically flattened. |

## Six strategies and their confirmation evidence

| Strategy | Reconfirmation |
|---|---|
| Liquidity sweep + FVG | Directional M15 sweep level remains present; the original directional M5 FVG still covers entry. |
| Liquidity sweep + CHoCH | The original M15 sweep level and directional M15 CHoCH. |
| BOS + order block | H1 structural break in the plan direction and corresponding M15 block. |
| CHoCH + order block | Directional M15 CHoCH and corresponding M5 block. |
| Displacement + FVG | Recent directional M5 displacement measured against ATR and the original directional M5 gap. |
| Liquidity sweep + OB + FVG | Original sweep, M15 OB **and** M5 FVG; both zones must still cover entry. |

BUY sweeps sell-side liquidity; SELL sweeps buy-side liquidity. See `config/settings.yaml` for the exact existing alignment matrix, distances and thresholds. The direction of a structural event is not a unique event identifier. One complete synthetic displacement/FVG replay exercises a real plan, gate, sizing, broker boundary, management initialization and closure; it is not replay evidence for every strategy or native broker behavior.

## Risk settings

Review both `trading` and `risk` in YAML and explicit `RISK_PERCENT` and `MIN_RISK_REWARD` in the private environment. Keep the configured per-mode caps, aggregate limit, daily loss/trade limits, peak drawdown protection, spread/slippage, position/pending limits and stop-distance rules. The stricter controls still apply. Include manual/other-EA broker exposure in the account totals. The supported operational model is a dedicated account with one agent; other terminals are outside the SQLite lock. Delayed fills and gaps may exceed planned monetary risk. Do not increase a limit to make acceptance pass. Dashboard edits record operator intent; they do not silently change active YAML.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:81a57478f069639f3c9c316b5d54425aee2d2e549421b91d622601f780fff550 -->

## Broker risk estimate and mutation audit

The connector requests a terminal `order_calc_profit` estimate in account currency for the normalized lot size, SL and worst permitted sizing price, then compares that loss with the active SQLite reservation in its single-use claim. Missing, nonnegative or nonfinite loss estimates are refused. Broker slippage, gaps and fees can still exceed planned loss.

Before native mutations the connector appends intent to `logs/broker-mutations.jsonl`, followed by the broker retcode, order, deal and volume (or no-response marker), using the same correlation ID. Preserve this file with the journal and restrict Windows ACLs on the directory. Monitor available disk space and archive the append-only file during scheduled shutdown. Missing cost, lost response or failure to persist an opening intent does not authorize retry. A protective operation whose intent cannot be logged still attempts risk reduction after its safety checks, logs a critical error and cannot promise an intact forensic trail. A response journaling failure reports uncertainty. Files on a local operator-owned disk are not tamper-proof.

## Backup, migration and restore (PowerShell)

<!-- /coderabbit-ai-generated:v1 -->

Stop the existing agent gracefully, verify it exited and keep the original application and DB intact. In the same PowerShell session as the installation guide:

```powershell
$Source = (Resolve-Path .\database\trading.db).Path
$Backup = Join-Path (Split-Path $Source) ("before-upgrade-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".db")
& $Python -m tools.database_backup backup $Source $Backup
if ($LASTEXITCODE) { throw "Backup failed" }
& $Python -m tools.database_backup verify $Backup
if ($LASTEXITCODE) { throw "Backup verification failed" }
```

If your old journal has no account identity, first reconcile the *entire* historical ledger, kill state, peak, partial intents, reservations, open positions and pending orders against the correct DEMO terminal and statements. If identity or history is uncertain, stop. On a **copy**, with the verified account and magic from the original installation:

```powershell
$LoginId = Read-Host "Verified DEMO login"
$Server = Read-Host "Exact verified server"
$Symbol = Read-Host "Exact configured symbol"
$Magic = Read-Host "Existing agent magic"
$Prepared = Join-Path (Split-Path $Source) "reviewed-copy.db"
& $Python -m tools.prepare_journal $Backup $Prepared --login $LoginId --server $Server --symbol $Symbol --magic $Magic
if ($LASTEXITCODE) { throw "Migration refused: preserve evidence" }
& $Python -m tools.database_backup verify $Prepared
```

The preparation command applies migrations only to a new copy and requires typed attestation; it cannot change an existing binding. SQLite integrity checks do not verify the truth of broker history. On a separate deployment, **before first start**, restore using `& $Python -m tools.database_backup backup $Prepared .\database\trading.db` into a pre-created local `database` directory with **no existing journal**. Never replace a more recent trading ledger with an older backup and resume automatically. Reconcile the missing interval independently. Prior strategy settings and environment belong to the account; restore them separately. A fresh first-time install initializes its empty DB at normal agent startup. Do not use a fresh DB to work around migration refusal.

## Acceptance states and LIVE activation

1. **Offline verification:** run the full suite using the packaged source, dependency audits, and deterministic simulations. The release report separates passed scenarios from missing coverage. No historical out-of-sample or walk-forward evidence was supplied.
2. **Windows host verification:** use the installed 64-bit 3.11.9 Python, lockfile and actual terminal build. Test simultaneous launch, stale locks, Ctrl+C, Ctrl+Break, console close, VS Code stop, abrupt termination, SQLite restart and exit status in isolated runs. Capture before/after PID, child processes, port, journal, logs and snapshot. A console close/forced kill may not allow cleanup: prove safe recovery on next start.
3. **MT5 DEMO verification:** complete the supervised drills in OPERATIONS with a dedicated hedging DEMO account. Verify broker tick-value units, volume grid, stop/freeze distances, order filling mode, margin, UTC day, quotes, actual deal linkage and account identity after reconnect. Record broker-side behavior; mark any partial fill that cannot be induced safely as unverified.
<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:f30a511b98a14dd7a8cb52e3fbda2a44c1a9104292a8d233f0bdfa99397628d3 -->

4. **LIVE eligibility remains blocked.** The new [supervised execution route](SUPERVISED-LIVE.md) has a process-local, expiring authorization, separate account journal, reviewed contract and final connector checks. A running DEMO agent cannot promote itself. Engineering tests use inert SDK events. Windows, XM and independent operator approvals remain separate gates. See [historical methodology](HISTORICAL.md) for chronological validation and simulator limits.


<!-- /coderabbit-ai-generated:v1 -->

Remain present during all approved DEMO tests. An MT5 native call that blocks indefinitely cannot be interrupted safely by an asyncio timeout; a supervised recovery procedure is required. Tick-level order sequencing, broker comment rewriting, execution policy, seasonal rollover and external account changes are not guaranteed by simulation. Local logs and datasets are not a tamper-proof audit trail. Authentication is for loopback operator access; do not expose the dashboard through a public proxy. Trading after any known mismatch is outside acceptance.
