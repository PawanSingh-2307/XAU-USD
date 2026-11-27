"""Process-local supervised LIVE approval. Environment values alone never arm a process."""

from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import secrets
from threading import RLock

import sys

mutation_lock = RLock()

from src import mutation_audit

_FIELDS = (
    "digits",
    "point",
    "trade_tick_size",
    "trade_contract_size",
    "volume_min",
    "volume_max",
    "volume_step",
    "trade_exemode",
    "filling_mode",
)
_grant = None
_bound = False
_recovered = False


def release_digest():
    root = Path(__file__).resolve().parents[1]
    files = sorted(
        p
        for folder in ("src", "dashboard/backend", "tools")
        for p in (root / folder).rglob("*.py")
        if ".before_" not in p.name
    )
    files += [root / "run_all.py", root / "requirements.txt"]
    digest = hashlib.sha256()
    for p in files:
        digest.update(
            p.relative_to(root).as_posix().encode()
            + b"\0"
            + hashlib.sha256(p.read_bytes()).digest()
        )
    return digest.hexdigest()


def settings_digest(cfg):
    public = [
        asdict(cfg.trading),
        asdict(cfg.risk),
        asdict(cfg.trade_management),
        hashlib.sha256(cfg.config_path.read_bytes()).hexdigest(),
    ]
    return hashlib.sha256(
        json.dumps(public, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def arm(cfg, path):
    global _grant
    if _grant is not None or not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("LIVE authorization requires a fresh local operator console")
    cfg.validate_mode_configuration("LIVE")
    cfg.validate_execution_limits()
    from src.config_loader import LIVE_CONFIRMATION_PHRASE

    if cfg.live_trading_confirmation != LIVE_CONFIRMATION_PHRASE:
        raise RuntimeError("Separate LIVE configuration confirmation is absent")
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if not secrets.compare_digest(digest, os.environ.get("LIVE_REVIEW_SHA256", "")):
        raise RuntimeError("Review digest does not match external approval")
    doc = json.loads(raw)
    until = datetime.fromisoformat(doc["expires_at"])
    remaining = (until - datetime.now(timezone.utc)).total_seconds()
    if not (
        0 < remaining <= 86400
        and cfg.trading.mode == "LIVE"
        and not cfg.safety.demo_only
        and cfg.live_trading_enabled
        and doc["settings_sha256"] == settings_digest(cfg)
        and doc["release_sha256"] == release_digest()
        and type(doc["minimum_free_bytes"]) is int
        and doc["minimum_free_bytes"] > 0
        and doc["login"] == cfg.live_allowed_account == cfg.mt5.login
        and doc["server"] == cfg.mt5.server
        and doc["symbol"] == cfg.trading.symbol
        and 0 < doc["magic"] == cfg.trading.magic_number
        and doc["currency"].strip()
        and doc["acceptance"]
        == "INDEPENDENT WINDOWS DEMO AND LIVE RISK REVIEW APPROVED"
    ):
        raise RuntimeError(
            "LIVE approval is expired, incomplete, or does not match configuration"
        )
    if (
        set(doc["contract"]) != set(_FIELDS)
        or not all(
            type(x) in (float, int) and math.isfinite(x) and x >= 0
            for x in doc["contract"].values()
        )
        or not all(
            doc["contract"][k] > 0
            for k in (
                "point",
                "trade_tick_size",
                "trade_contract_size",
                "volume_min",
                "volume_max",
                "volume_step",
            )
        )
    ):
        raise ValueError("Provide reviewed native contract values")
    challenge = "AUTHORIZE LIVE " + doc["symbol"] + " " + secrets.token_hex(4)
    if (
        input(
            "Real-money process requested; type "
            + challenge
            + " to authorize this session: "
        )
        != challenge
    ):
        raise RuntimeError("LIVE authorization declined")
    mutation_audit.append_event(
        digest,
        "operator_live_approval",
        {"mode": "LIVE", "expires_at": until.isoformat()},
    )
    _grant = (os.getpid(), until, doc, digest)


def armed():
    grant = _grant
    return bool(
        grant and grant[0] == os.getpid() and datetime.now(timezone.utc) < grant[1]
    )


def bound():
    global _bound
    if not armed():
        raise RuntimeError("LIVE authorization unavailable")
    _bound = True


def recovered():
    global _recovered
    if not armed() or not _bound:
        raise RuntimeError("LIVE recovery requires verified journal")
    _recovered = True


def revoke():
    global _grant, _bound, _recovered
    with mutation_lock:
        old = _grant
        _grant, _bound, _recovered = None, False, False
    if old:
        mutation_audit.append_event(old[3], "operator_live_revoked", {"mode": "LIVE"})


def verify(cfg, sdk, account, symbol, *, opening):
    with mutation_lock:
        if not armed() or not _bound or (opening and not _recovered):
            return "LIVE session unavailable, expired or recovery incomplete"
        doc = _grant[2]
    try:
        if (
            opening
            and min(
                shutil.disk_usage(Path.cwd()).free,
                shutil.disk_usage(cfg.live_state_directory).free,
            )
            < doc["minimum_free_bytes"]
        ):
            return "Free space below reviewed LIVE audit floor"
        native, term = sdk.symbol_info(symbol), sdk.terminal_info()
        if not (
            cfg.trading.mode == "LIVE"
            and not cfg.safety.demo_only
            and cfg.live_trading_enabled
            and account.trade_mode == "REAL"
            and not account.is_demo
            and account.margin_mode == "RETAIL_HEDGING"
            and account.login == doc["login"]
            and account.server == doc["server"]
            and account.currency == doc["currency"]
            and symbol == doc["symbol"] == native.name
            and cfg.trading.magic_number == doc["magic"]
            and term.connected
            and term.trade_allowed
            and not term.tradeapi_disabled
            and all(getattr(native, k) == v for k, v in doc["contract"].items())
        ):
            return (
                "LIVE account, permissions or contract no longer match approved profile"
            )
    except (TypeError, AttributeError, ValueError, OSError):
        return "LIVE identity or contract unavailable"
    return None
