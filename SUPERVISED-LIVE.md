<!-- coderabbit-ai-generated:v1 -->

# Supervised execution and operator authority

**This release has no operational approval for LIVE. Do not run a real-money acceptance trade.** Use the fake SDK suite for all LIVE engineering checks. The supervised route calls the same native connector as DEMO; the mode, account, magic number, journal and authorization differ. BACKTEST is offline. The normal launchers cannot grant LIVE authority. DEMO starts with broker mutations disabled unless the operator explicitly selects DEMO_TRADING_ENABLED=true. No mode falls back to another.

## Future independent approval process

Before any future activation, the operator needs verified Windows, native DEMO and broker histories, independent risk review, a dedicated local service identity, protected files, trusted binaries and a separately supervised account. On the Windows host, restrict the project, approval file, logs and %ProgramData%\XauUsdAgent\live to approved principals. Check the actual directory name against config.live_state_directory. One state directory and process lock are shared across release folders. Do not point another machine or terminal at the same account. Its pre-existing journal is authoritative. Backup, verify and restore with the agent stopped; do not adopt a DEMO database for LIVE or replace an established account with an empty database. First-use LIVE journal binding asserts the persistent kill switch. Clearing it is a separate authorized operator action, never an effect of startup or issuance of a console grant.

An independently reviewed deployment would need explicit LIVE settings: TRADING_MODE, LIVE_MT5_LOGIN/PASSWORD/SERVER/PATH, LIVE_ALLOWED_ACCOUNT, separate positive live.magic_number in settings.yaml, LIVE_TRADING_ENABLED, explicit safety.demo_only policy, LIVE_TRADING_CONFIRMATION and an independently supplied LIVE_REVIEW_SHA256. Do not copy any identity from an example. The expected phrase and full checks are in src/config_loader.py and src/live_session.py. Missing fields, absent confirmation or reusing the DEMO magic deny activation.

The external UTF-8 JSON review document binds login, server, currency, symbol, magic, settings_sha256, release_sha256, minimum_free_bytes, a timezone-aware expires_at (at most 24 hours), acceptance attestation and contract object (digits, point, trade_tick_size, trade_contract_size, volume_min, volume_max, volume_step, trade_exemode, filling_mode). Compute review hashes with release_digest() and settings_digest(config) from src.live_session in the reviewed installation. Compare the file digest through a separate trusted channel. Hash matching does not authenticate a reviewer who also controls the host/environment. No signing service, remote tamper-proof journal or external approval verification is implied.

The future supervised entry point is python -m tools.supervised_session PATH_TO_APPROVED_REVIEW_JSON from a local interactive console. It displays a fresh random challenge, logs approval, acquires the process lock, binds the verified account, and runs reconciliation. A process exit, PID change, expiry or revocation invalidates the grant; restart requires a new interactive confirmation. A changed contract, margin mode, account/currency, server, permissions, unhealthy storage, unresolved intent or kill switch blocks new entries. A dashboard bearer credential cannot mint a LIVE grant.

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:3586909e8cb962cd561d22722b0f2abeaaffb667602be853e7813cc35fba281c -->

Keep MT5 visible and supervised while exposure exists. Activating the kill switch blocks new entries while allowing owned protective actions with valid identity and session. Expiry or revocation denies entries. Only the same already-bound process retains its approved identity for verified owned cancellation, closure, partial closure, or a tighter stop with unchanged TP. Restart or a disconnected terminal requires direct operator supervision. Do not assume a pending reduction was accepted. Revocation cannot recall an in-flight accepted request, and a hung native call can delay revocation. A success retcode is not proof of the final position. Reconcile each request, broker order, deals, position identifier/ticket, remaining volume and stop before retry or restart.

<!-- /coderabbit-ai-generated:v1 -->
