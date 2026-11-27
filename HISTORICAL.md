<!-- coderabbit-ai-generated:v1 -->

# Replaying historical gold data

Use a **copy** of an original, attributable export. Keep its source, instrument, feed, licensing, broker chart timezone including DST history, tick size/value, account currency, rollover, financing units and session calendar with the study. An XM account's GOLD contract cannot be inferred from a different feed's XAUUSD label. No broker data is bundled. The example configuration is deliberately synthetic.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:db9953950013d2b689d75da096401a310b63d17e9469cce8862765937aa279a0 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:90615e7747a702eaeaf18edc551a69ad0e43ab2e6d8142f1bd445389be6e6d65 -->

## Dashboard: datasets, evaluations and ledger

To exercise the workspace with a deterministic **synthetic** fill, run `python -m tools.replay_fixture NEW_FOLDER`. Copy the resulting swing-retest.csv and swing-retest.json into data/historical/datasets under their matching names. Select this dataset and the displacement + FVG strategy, leaving the fixture's date and cost settings intact. The inputs contain OHLC prices only. The baseline development run detects the setup, reconfirms it, simulates the BUY, books two partial exits and closes the remainder at window end. No trade record is inserted by the generator. See STRATEGIES.md for the signal definitions.

<!-- /coderabbit-ai-generated:v1 -->

Install reviewed pairs under data/historical/datasets in the extracted installation: for example study01.csv and study01.json. Use the existing config/replay.synthetic.json schema. Use safe filenames (letters, digits, underscore or hyphen). Supply actual source metadata, M1/M5 or tick timeframe, costs and dated contract inputs. The symbol must match the configured instrument. Keep private files out of Git, release ZIPs and public HTTP directories. The application does not download market data for this workflow. No synthetic returns or studies appear unless you supply synthetic inputs.

Open Historical testing in the authenticated dashboard. Choose the dataset (its original symbol and timeframe are fixed), four ordered timezone-aware boundaries, capital, costs, strategies and an optional position cap within the configured limit. Enable the half-risk scenario to compare position sizing using development data only. A single local worker runs with BACKTEST mode, a private temporary directory and native MT5 imports blocked. A second simultaneous launch is refused. Progress counts completed strategy/window evaluations; one long evaluation can leave the counter unchanged. Cancel terminates this worker and removes its staged report. Only completed reports are published under data/historical/reports. Worker status is process-local and uses one dashboard server process; do not deploy multiple dashboard workers. After an unclean stop check for an orphaned replay_worker process before starting another. Orphaned temporary files are not completed reports.

Stored studies offer an interactive chart selector, multi-strategy and direction breakdowns, chronological returns, fee-inclusive P&L, a paginated UTC trade ledger and individual tickets with their recorded exit legs. Pin up to four evaluations for comparison. Chart drawdown is computed from realized equity; marked drawdown in the overview includes sampled floating exposure. A bar-level price path is unknown between samples. Regime labels use the twelve preceding contiguous M5 bars only: a close-to-open move greater than half the observed range is directional; otherwise range. Missing contiguous history is identified separately. The regime and half-risk statistics are descriptive, not parameter-selection rules.

CSV/JSON buttons download persisted artifacts. Print / save PDF uses your browser's print dialog on the current view. For all rows and costs use the complete CSV ledger, independent of display filters. Equity and costs are expressed in the account-currency units of the supplied contract; no historical FX conversion is performed. Margin uses the reviewed fixed margin per lot, not a separate dynamic leverage simulation. No native execution or profitability acceptance is implied.

## Import and run on Windows

<!-- /coderabbit-ai-generated:v1 -->

From the project root, use the environment installed by tools/windows_acceptance.ps1. Copy config/replay.synthetic.json to a private study JSON. Supply actual dataset metadata and reviewed contract/cost settings, including the exact symbol in the isolated project's config/settings.yaml. Choose ordered, timezone-aware start, validation_start, split and end boundaries and a fixed train_days / fold_days. Include enough leading history for H4 analysis. Set dataset.synthetic accurately and dataset.as_of to a fixed, aware cutoff. Establish approved RISK_PERCENT and MIN_RISK_REWARD in the local environment. The CLI forces BACKTEST before loading the application; it requires no MT5 terminal or broker credentials.

~~~powershell
$Python = '.\.venv\Scripts\python.exe'
$Data = Read-Host 'Path to original CSV or MT5 tab export'
$Study = Read-Host 'Path to reviewed study JSON'
& $Python -m tools.history_replay $Data $Study
if ($LASTEXITCODE -ne 0) { throw 'Invalid history' }
& $Python -m tools.history_replay $Data $Study --output data/historical/reports/study01
if ($LASTEXITCODE -ne 0) { throw 'Replay failed' }
Start-Process data/historical/reports/study01/summary.html
~~~

A bar record uses naive **bar-open** time (one time field containing date and time or separate MT5 DATE and TIME), positive open/high/low/close, optional tickvol/tick_volume. The importer accepts comma or tab separators, strips MT5 angle brackets, and converts the declared IANA zone to UTC. UTC feeds should use UTC and naive UTC fields. Reject ambiguous/nonexistent wall times; obtain an unambiguous export rather than guessing an offset. Supported quality checks: M1/M5/M15/M30/H1/H4. Strategy replay needs M1/M5 or tick history. Set dataset.frame to lower case. Tick format needs time and **both** bid and ask per event; update-only feeds need independently documented preprocessing. No made-up ticks, missing OHLC bars or synthetic order flow are inserted. Same-timestamp quotes retain file order. Spans without quotes cannot distinguish a closed market from missing observations. The import report counts missing grid slots including scheduled market closures. Review them before interpreting a run.

## Clock, fills and risk

Aggregates require complete constituent bars; broker wall-midnight anchors the H4 grid. Discard discontinuous DST buckets. Only closed candles feed the production SMC analyzers. Prior history may warm indicators but cannot create trades before the evaluation window. Plans retain evidence; execution waits for a subsequent eligible quote, entry proximity, expiry and reconfirmation. Excessive spread, wrong geometry, margin or risk limits can reject a setup. The six strategies and the combined portfolio are run separately; do not sum the isolated balances to infer portfolio performance.

For bid OHLC declare price_basis=bid and supply the spread assumption. For mid OHLC or quoted ticks declare mid. OHLC uses a modeled spread, not a historical spread series. Quote replay uses observed bid/ask plus configured execution assumptions. BUY enters at ask and SELL at bid. OHLC cannot order extremes: the adverse stop is selected on an ambiguous stop/target bar; new management stops apply prospectively. Stops may gap beyond their level. Partial profit-taking is strategy management, not a liquidity model for partial broker fills. Commission units are account currency per lot, with commission_per_side from settings; verify the account convention. Financing needs signed account-currency amounts per lot per rollover and explicit Monday–Sunday weights if enabled. Never enter native swap points as currency without conversion. Slippage, commission, spread and swap are separately attributed; do not subtract spread and slippage a second time from net P/L.

The account simulator uses reviewed tick-size/value, grid, fixed margin per lot, stops, drawdown, aggregate exposure and admission limits. It does not call a broker or duplicate its dynamic margin/valuation engine. No queue, depth, exact latency, stochastic partial fills, holiday calendar or guarantee of tradable historical quotes. Pending broker evidence and disconnections are exercised by fault-injection tests. Replay is memory-resident; establish capacity on the intended dataset before multi-year tick runs.

## Evaluation and outputs

The development window precedes rolling train/forward windows, followed by a final holdout. Each period starts with fresh simulated capital and positions. Rolling training windows may overlap; forwards and final holdout do not. Parameters are fixed; no fitting uses forward or holdout results. A separate adverse execution-cost scenario measures sensitivity. Preserve a previously unseen future period if reviewing the holdout changes the model. Segment independently documented market regimes in separate study files; no automatic regime classifier or parameter optimizer is provided.

The output folder must be new. report.json records raw file SHA-256, cutoff, timezone, contract assumptions, resolved configuration, release source hashes, runtime versions, run ID, decisions and ledgers. ledger.csv, summary.csv and summary.html are companion exports. The loopback authenticated dashboard lists completed reports under data/historical/reports. Never publish sensitive exports to a shared server.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:17f3dd127b2b7f3a52f26a94e604d97fd9aca524a8bac97c7f0024f61e6fc19f -->

Return = net closed P/L ÷ initial balance. Win rate = net-positive trades ÷ all closed trades. Expectancy = net P/L ÷ count. Gross profit and loss group pre-explicit-fee outcomes; profit_factor_after_costs groups net outcomes and is undefined without losses. A flat result terminates streaks without counting as a win or loss. Largest win/loss uses an actual closed trade. Planned reward/risk and net realized R use initial stop distance. Realized drawdown uses peak equity less subsequent closed equity; marked drawdown also samples open exposure. Neither gives unsampled intrabar equity. New monthly/yearly returns use period-start balance and UTC calendar dates. Existing report rows retain their recorded period basis. Broker rollover is separate and affects financing. For at least 30 trades, seeded permutations estimate drawdown conditional on those same outcomes; they do not forecast returns or model market regime persistence. Risk-adjusted measures on small samples have little evidential value. Zero trades is a valid result.

<!-- /coderabbit-ai-generated:v1 -->
