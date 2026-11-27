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
import time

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
_deadline = 0.0
_bound = False
_reduction_profile = None
_recovered = False


def release_digest(root=None):
    root = Path(root or Path(__file__).resolve().parents[1])
    patterns = ("src/**/*.py", "dashboard/backend/**/*.py", "dashboard/frontend/src/**/*",
                "dashboard/frontend/dist/**/*", "dashboard/frontend/index.html",
                "dashboard/frontend/vite.config.*", "dashboard/frontend/package*.json",
                "tools/**/*.py", "tools/**/*.ps1", "tools/**/*.sh", "*.py", "*.ps1", "*.sh",
                "requirements*.txt", "requirements*.lock", "config/*.yaml", "config/*.json",
                ".env.example", "data/economic_calendar.json")
    files = sorted({p for pattern in patterns for p in root.glob(pattern)
                    if p.is_file() and not {"__pycache__", ".venv", ".pytest_cache", "node_modules"}.intersection(p.relative_to(root).parts)
                    and (p.name == ".env.example" or not p.name.startswith(".env"))
                    and p.suffix.lower() not in {".log", ".db", ".sqlite", ".sqlite3", ".zip", ".pyc"}}, key=lambda p: p.relative_to(root).as_posix())
    digest = hashlib.sha256()
    for p in files:
        digest.update(
            p.relative_to(root).as_posix().encode()
            + b"\0"
            + hashlib.sha256(p.read_bytes()).digest()
        )
    return digest.hexdigest()


def require_deployment(root):
    dist = root / "dashboard/frontend/dist"
    for name in ("requirements-windows.lock", "requirements.txt", "dashboard/frontend/package-lock.json"):
        if not (root / name).is_file():
            raise ValueError("Reviewed deployment is missing a dependency file")
    manifest = json.loads((dist / ".vite/manifest.json").read_bytes())
    entry = manifest["index.html"]
    assets = [entry["file"], *entry["css"]]
    html = (dist / "index.html").read_text(encoding="utf-8")
    if not entry.get("isEntry") or not entry["css"] or not all(
        (dist / name).resolve().is_relative_to(dist.resolve()) and
        (dist / name).is_file() and name in html for name in assets
    ):
        raise ValueError("Dashboard deployment incomplete")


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
    global _grant, _reduction_profile, _deadline
    if _grant is not None or not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("LIVE authorization requires a fresh local operator console")
    cfg.validate_mode_configuration("LIVE")
    cfg.validate_execution_limits()
    from src.config_loader import LIVE_CONFIRMATION_PHRASE

    if cfg.live_trading_confirmation != LIVE_CONFIRMATION_PHRASE:
        raise RuntimeError("Separate LIVE configuration confirmation is absent")
    require_deployment(Path(__file__).resolve().parents[1])
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if not secrets.compare_digest(digest, os.environ.get("LIVE_REVIEW_SHA256", "")):
        raise RuntimeError("Review digest does not match external approval")
    doc = json.loads(raw)
    until = datetime.fromisoformat(doc["expires_at"])
    started = time.monotonic()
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
    _reduction_profile = None
    _deadline = started + remaining
    _grant = (os.getpid(), until, doc, digest)


def armed():
    grant = _grant
    return bool(
        grant and grant[0] == os.getpid() and time.monotonic() < _deadline and datetime.now(timezone.utc) < grant[1]
    )


def bound():
    global _bound, _reduction_profile
    if not armed():
        raise RuntimeError("LIVE authorization unavailable")
    _bound = True
    _reduction_profile = _grant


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
        profile = _grant if opening else _reduction_profile
        if not profile or profile[0] != os.getpid() or (opening and not (armed() and _bound and _recovered)):
            return "LIVE session unavailable, expired or recovery incomplete"
        doc = profile[2]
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
        if opening and (doc["release_sha256"] != release_digest() or doc["settings_sha256"] != settings_digest(cfg)):
            return "Reviewed release or configuration changed"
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
