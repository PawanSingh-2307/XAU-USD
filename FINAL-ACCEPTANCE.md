<!-- coderabbit-ai-generated:v1 -->

# Windows acceptance for this candidate

Do not start the trading agent. Extract into a new private folder. Retain the previous release, ledger, locks and audit history. No database timestamp migration is included. If previously persisted bars or fills may reflect a different clock, stop and reconcile a backup against independent evidence; do not reuse them as proof of fresh market data.

Use x64 CPython 3.11.9 on PATH, Node 24.x, and a dedicated already logged-in DEMO terminal with Algo Trading **OFF**. Keep DEMO mutations and LIVE disabled. Supply the expected DEMO login, server and terminal path privately in the extracted root's .env or the process environment. Never copy them into an archive. Relative paths in the command below assume the extracted project root:

~~~powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\tools\windows_acceptance.ps1" -ReadOnly -Symbol GOLD -MaxQuoteAge 60
~~~

Execution policy here is scoped to the new PowerShell process. The script checks the Windows runtime, installs hash-locked wheels, checks dependencies, runs the isolated offline suite and builds the dashboard before the two read-only attachments. A nonzero check retcode, stale quote, ambiguous clock, failed attachment or missing recent bars fails acceptance. A successful native order_check does not guarantee a fill. Do not enable Algo Trading to force a pass.

## Validate the clocks before choosing a profile

MetaQuotes documents UTC for [historical ticks](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py) and [bar opening times](https://www.mql5.com/en/docs/python_metatrader5/mt5copyratesrange_py). [MqlTick](https://www.mql5.com/en/docs/constants/structures/mqltick) exposes last-update seconds and milliseconds. The [order](https://www.mql5.com/en/docs/constants/tradingconstants/orderproperties) and [deal](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties) properties distinguish placement, completion and execution time. These field definitions do not establish a particular XM server's historical wall-clock rule.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:67e97137e4fb09d8d8d91dee6dc9026666244a9cc35f3b012e3ea2c8dc4369b5 -->

The reported November observations support a +02:00 discrepancy for that tick/bar path only. No specific IANA zone or DST calendar has been established for XMGlobal-MT5 2 here. Request dated confirmation from the broker and compare independent UTC observations on both sides of spring and autumn transitions, including the weeks when US and European DST dates differ. Check historical request boundaries and returned ticks, candles, orders, positions and deals separately against trusted UTC records. Do not infer the offset from the age of the latest quote.

The [MetaQuotes position properties](https://www.mql5.com/en/docs/constants/tradingconstants/positionproperties) distinguish opening time and last-change time, each with a millisecond field. Order setup/completion and deal execution also have millisecond fields; order expiration is a seconds field. The connector preserves milliseconds when present and rejects a paired field from a different second. This check confirms field consistency, not the actual timezone of a particular XM installation. Reconciliation reads UTC at the native boundary; it does not shift database records.

If startup says candles loaded but entries are blocked, inspect the dashboard market-health details or run the read-only acceptance script above. A failed native quote sample reports safe JSON: UTC evaluation time, raw tick fields, normalized tick/age, separate contract and terminal facts, and all detected reason codes. A negative age is a future quote, not a fresh quote. Distinguish a missing quote from an invalid timestamp and from missing historical candles; none proves the market is closed. Preserve both attachment outputs on success and the failure record otherwise. No real account identifier is needed in a diagnostic submission.

<!-- /coderabbit-ai-generated:v1 -->

Default data.timestamp_zones is empty: raw numeric clocks are interpreted as UTC. For a validated exception only, set data.timestamp_profile_server to the exact matching configured broker server and map only the proven source keys (tick, history_tick, rate, position, order, deal) to their validated IANA names. A zone key is an operator assertion, not broker evidence. An unresolvable fold or gap is rejected. If request boundaries and result fields use different conventions for the same source, the wall profile is unsuitable: keep that path blocked. No fixed two-hour override is accepted. Quote age must be nonnegative and at most 60 seconds. Candle age is measured from the end of its own interval. The read-only check needs the latest two contiguous completed M5 bars, so a newly reopened session can require waiting.

## State and supervision

On Windows the mutation journal is %ProgramData%\XauUsdAgent\<mode>\broker-mutations.jsonl. Protect this directory and its guard file with the dedicated service account's Windows ACLs. Preserve old release-relative journals separately. A local JSONL journal is not a signed or tamper-proof ledger. Audit intent failure blocks entry; verified emergency reductions emit a critical application log on audit failure and require operator follow-up. An uncertain response must be reconciled, never blindly retried.

The release digest binds source, built assets, lockfiles, scripts and configuration to the review. Rebuilding the frontend or changing configuration can require a new independent review. The digest does not attest the installed interpreter, wheel contents, active terminal or host. Never generate a real grant as a test. The protected release is read-only during an authorized session.

Structural plans referencing BOS/CHoCH now require the original direction, timeframe, pivot, break level and confirmation time to match. A legacy plan without this evidence remains readable but cannot reconfirm. Do not fabricate identity for a legacy plan. The six strategies and modeled fills have synthetic coverage only. No broker-performance or profitability conclusion follows.
