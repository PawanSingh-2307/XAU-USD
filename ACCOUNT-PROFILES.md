<!-- coderabbit-ai-generated:v1 -->

# Account selection and portfolio limits

Use a dedicated logged-in hedging terminal and exact credentials and server for each selected account. The strategy, connector, risk, execution and recovery modules are shared. The account identity, persistent journal binding, mutation permission, risk limits and startup authorization are separate. Never reuse another account’s journal, active reservations or authorization document. Reconcile all existing exposure and unresolved intents before retiring a deployment; a credential change is not a migration.

**AUTO identification** is a read-only operator step on Windows:

~~~powershell
.\.venv\Scripts\python.exe -m tools.identify_account "C:\Path to MT5\terminal64.exe"
~~~

It attaches to the already logged-in terminal, reads the native account trade mode, verifies exact terminal path, login, server, hedging and the additional LIVE allowlist for a REAL account, prints only the verified mode, and detaches. It does not switch accounts or start an agent. Make a separate explicit start in the identified profile. Ordinary DEMO startup needs DEMO mutation enablement; LIVE always needs the independent, expiring console review procedure. An AUTO observation grants no mutation authority. Do not invoke the real probe as a development test.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:2d03554775d8163860fd22bdbfa97d8daa8b58eb6cb33a94a8573907aec6f957 -->

**Risk day** is midnight UTC inclusive through the next midnight UTC exclusive. The financial baseline uses all broker deals under the validated deal clock (including profit, swap, commission and fee) and persists the opening balance; a missing/unusable deal timestamp, out-of-window result, changed same-day deal clock, corrupt amount or database failure blocks entry. UTC day and period reporting for new records and runs is separate from broker financing. UTC baselines are stored under new immutable per-day keys. Existing broker-day keys are left untouched and are never relabeled as UTC. Old SQLite timestamps are not shifted. Reconcile a backup before reusing history whose clock is uncertain. Existing nonzero-rollover backtest reports retain their original attribution.

<!-- /coderabbit-ai-generated:v1 -->

**Mode-specific extra limits:** `portfolio_limits.DEMO` and `portfolio_limits.LIVE` accept independent optional positive percentages. They add restrictions; all existing mandatory shared and per-mode limits still apply. The shipped nulls and empty maps preserve the previous operator limits. Changing policy/settings changes release identity. Use operator-selected limits after reviewing actual capital, currency, broker specifications and risk tolerance.

| Setting | Decision |
|---|---|
| daily_profit_percent | Block new entries while current equity gain from opening UTC balance is at or above the configured percent. Not a latched stop. |
| symbol_risk_percent | Candidate plus stop risk for all positions and pending orders of this symbol, including foreign/manual exposure. |
| direction_risk_percent | Candidate plus same-direction stop risk across all symbols on the account. |
| strategy_per_trade_percent | Mapping from one of the six strategy names (or manual) to the maximum monetary risk of **one order**, as a percentage of equity. |
| min_free_margin_percent | Required free margin after deducting estimated order margin, as a percent of equity; native broker checks remain mandatory. |

Exposure checks run inside the reservation transaction and include all active reservations conservatively in each candidate's relevant bucket. This may decline otherwise affordable entries while an earlier fill is being reconciled. Closing an owned position is not an opening reservation. The floor on lot volume uses the real runtime step, including when its precision exceeds that of the minimum. Stops, monetary risk calculations and margin estimates cannot guarantee an actual fill or maximum realized loss.
