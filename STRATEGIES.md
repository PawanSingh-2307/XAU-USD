<!-- coderabbit-ai-generated:v1 -->

# Six SMC strategies: operator reference

A signal is a proposal. A waiting plan records its direction, price geometry, strategy and originating evidence. A fresh executable quote, nonexpired plan, successful reconfirmation and the current account/risk/authorization checks are separate requirements. Neither a plotted zone nor a backtest trade is permission to trade.

## Reading the inputs

Default roles: H4 establishes bias, H1 structure, M15 setup, M5 entry. The role map is configurable. In the default profile the two CHoCH strategies and BOS/OB require H1 to agree with H4. Ranging or unavailable H4 bias produces no new strategy signal. Compare the last confirmed swing highs and lows on closed candles to determine the structure direction. A BOS is a recent close crossing the corresponding continuation pivot; CHoCH is a crossing through the counter-direction pivot. The originating confirmation candle, pivot timestamp and price, direction, event kind and timeframe identify a structure event.

Liquidity sweeps require a pierce beyond, and a close reclaiming, the configured level with its buffers; touching the price alone is insufficient. A bullish three-candle fair value gap (FVG) is the interval between the high two bars earlier and the current closed bar's low; the bearish case uses the current high and earlier low. Require the configured minimum gap size. A later complete fill removes the gap from active consideration. An order block (OB) is an opposite-direction candle followed by sufficient directional movement relative to preceding candle bodies; the subsequent confirming closes must already exist at decision time. OB and FVG matching is based on zone geometry with tolerance, not an exchange-provided immutable identifier.

In the table, distance D for a given role means max(1.5 × its ATR(14), 100 symbol points), with the strategy's 150-point fallback when ATR cannot be calculated. Entry risk validation and broker contract checks remain mandatory. “Target H1” means nearest favorable liquidity above BUY entry or below SELL entry on that frame. If none exists, use the stated distance fallback. A nearby target that cannot meet minimum reward/risk rejects the setup.

| Strategy | BUY proposal | SELL proposal | Stop and target |
|---|---|---|---|
| Liquidity sweep + FVG | H4 bullish; M15 sell-side sweep; active bullish M5 FVG. Enter at gap bottom. | H4 bearish; M15 buy-side sweep; active bearish M5 FVG. Enter at gap top. | Stop D(M15) beyond entry; target H1 or 2D. |
| Liquidity sweep + CHoCH | H4/H1 bullish; M15 sell-side sweep and bullish CHoCH. Plan at latest closed M5 close. | H4/H1 bearish; M15 buy-side sweep and bearish CHoCH. Same entry convention. | Stop beyond recent M15 swing low/high by 0.2D if correctly placed; otherwise D(M15) from entry. Target H1 or 2.5D. |
| BOS + order block | H4/H1 bullish, H1 bullish BOS; active bullish M15 OB. Enter at block bottom. | H4/H1 bearish, H1 bearish BOS; active bearish M15 OB. Enter at block top. | Stop D(H1) beyond entry; target H1 or 2.5D. |
| CHoCH + order block | H4/H1 bullish, M15 bullish CHoCH; active bullish M5 OB. Enter at block bottom. | H4/H1 bearish, M15 bearish CHoCH; active bearish M5 OB. Enter at block top. | Stop D(M15) beyond entry; target M15 or 2D. |
| Displacement + FVG | H4 bullish; latest qualifying M5 displacement is bullish and an active bullish M5 gap exists. Enter at gap bottom. | H4 bearish; latest displacement bearish plus active bearish M5 gap. Enter at gap top. | Stop D(M5) beyond entry; target H1 or 2D. Qualifying bodies must clear configured ATR multiple and minimum pip size; inspect the last ten eligible completed bars. |
| Liquidity sweep + OB + FVG | H4 bullish; M15 sell-side sweep and bullish OB; bullish M5 gap with its bottom within 0.5D of OB bottom. Enter at gap bottom. | H4 bearish; M15 buy-side sweep and bearish OB; gap top within 0.5D of OB top. Enter at gap top. | BUY stop below lower bottom by D(M15); SELL above higher top by D. Target H1 or 2.5D. |

## Expiry, invalidation and evidence

Waiting plans expire using the configured pending-expiry interval. At execution the original role map and bias must remain valid, the stop must be on the protective side and the strategy-specific evidence must still be available. Sweep strategies recheck the original liquidity level. OB/FVG strategies must match the recorded zone and cover the proposed entry; the combined strategy requires both zones. BOS/CHoCH strategies compare the exact original structure event. Displacement checks the recent qualifying direction and matching FVG, not an immutable identity for every impulse. An expired, mitigated, mismatched, legacy-unverifiable or otherwise invalid plan cannot authorize entry. Favorable price movement between the plan and the executable quote can change the fill; costs change realized outcomes.

Tests in tests/test_strategy_paths.py exercise BUY and SELL for each of the six strategies against designed multi-frame inputs and inert broker execution. tests/test_history_replay.py also generates one contiguous raw M5 series, imports it and produces a real simulated displacement/FVG fill with two partial exits through the shared strategy and replay engine. These are engineered test scenarios, not performance evidence.
