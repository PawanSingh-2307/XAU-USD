"""Single-worker replay supervisor. Only operator-installed dataset/profile pairs are accepted."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from src.dashboard_auth import require_auth

PROJECT = Path(__file__).resolve().parents[2]
HISTORY = PROJECT / "data/historical"
router = APIRouter(prefix="/api/history", dependencies=[Depends(require_auth)])
_lock = threading.RLock()
_active = None
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_KEYS = ("start", "validation_start", "split", "end", "initial_balance", "risk_percent",
         "min_risk_reward", "spread_pips", "slippage_pips", "commission_per_lot",
         "cost_stress_multiplier", "execution_delay_seconds")


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    dataset: str = Field(pattern="^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    strategies: list[str] | None = Field(default=None,min_length=1,max_length=6)
    start: str | None = Field(default=None,max_length=40)
    validation_start: str | None = Field(default=None,max_length=40)
    split: str | None = Field(default=None,max_length=40)
    end: str | None = Field(default=None,max_length=40)
    initial_balance: float | None = Field(default=None,gt=0)
    risk_percent: float | None = Field(default=None,gt=0,le=100)
    min_risk_reward: float | None = Field(default=None,gt=0)
    spread_pips: float | None = Field(default=None,ge=0)
    slippage_pips: float | None = Field(default=None,ge=0)
    commission_per_lot: float | None = Field(default=None,ge=0)
    cost_stress_multiplier: float | None = Field(default=None,gt=1)
    execution_delay_seconds: float | None = Field(default=None,ge=0)
    risk_sensitivity: bool = False
    max_positions: int | None = Field(default=None,ge=1)


def profile(key):
    root = HISTORY / "datasets"
    if not _ID.fullmatch(key) or root.is_symlink():
        raise ValueError("Unknown dataset")
    meta, csv = root / (key+".json"), root / (key+".csv")
    if any(p.is_symlink() or not p.is_file() for p in (meta,csv)) or meta.stat().st_size > 65536:
        raise ValueError("Dataset requires a local CSV and reviewed JSON profile")
    settings = json.loads(meta.read_text(encoding="utf8"))
    if not isinstance(settings,dict) or not isinstance(settings.get("dataset"),dict):
        raise ValueError("Invalid dataset profile")
    allowed = set(_KEYS) | {"dataset","symbol_spec","swap_enabled","swap_weekday_weights","price_basis",
                            "account_currency","linear_margin","sessions","train_days","fold_days","strategies","risk_sensitivity","max_positions"}
    spec_keys = {"name","point","digits","tick_size","tick_value","contract_size","volume_min","volume_max",
                 "volume_step","stops_level","freeze_level","margin_per_lot","swap_long","swap_short"}
    if set(settings)-allowed or set(settings["dataset"])-{"symbol","frame","broker","zone","as_of","synthetic"} or set(settings["symbol_spec"])-spec_keys:
        raise ValueError("Unrecognized dataset settings")
    return csv, settings


@router.get("/datasets")
def datasets():
    rows = []
    for p in sorted((HISTORY / "datasets").glob("*.json")):
        try:
            _, cfg = profile(p.stem)
            rows.append(dict(id=p.stem, symbol=cfg["dataset"]["symbol"], frame=cfg["dataset"]["frame"],
                             synthetic=cfg["dataset"]["synthetic"], defaults={k:cfg[k] for k in _KEYS}, max_positions=cfg.get("max_positions"), risk_sensitivity=cfg.get("risk_sensitivity",False)))
        except (OSError,KeyError,TypeError,ValueError):
            continue
    return {"datasets":rows}


def snapshot():
    global _active
    if _active is None:
        return {"state":"idle"}
    job = _active
    if "process" in job:
        code = job["process"].poll()
        tmp = Path(job["scratch"].name)
        try:
            progress = json.loads((tmp/"progress.json").read_text())
            job["progress"] = progress
        except (OSError, ValueError):
            pass
        if code is not None:
            try:
                if code == 0 and not job["cancelled"]:
                    dest = HISTORY/"reports"/job["id"]
                    dest.parent.mkdir(exist_ok=True,parents=True)
                    (tmp/"report").rename(dest)
                    job["state"] = "completed"
                else:
                    job["state"] = "cancelled" if job["cancelled"] else "failed"
                    job["reason"] = job["progress"].get("error","Replay worker did not complete")
            except OSError:
                job.update(state="failed",reason="Could not publish replay report")
            finally:
                job.pop("process")
                job.pop("scratch").cleanup()
    return {k:v for k,v in job.items() if k in ("state","id","dataset","progress","reason")}


@router.get("/job")
def status():
    with _lock:
        return snapshot()


@router.post("/job",status_code=202)
def start(request: ReplayRequest):
    global _active
    from src.smc_strategy import StrategyType
    from datetime import datetime
    with _lock:
        if snapshot()["state"] in ("running","cancelling"):
            raise HTTPException(409,"A replay is already active")
        try:
            csv, cfg = profile(request.dataset)
            cfg.update(request.model_dump(exclude={"dataset"},exclude_none=True))
            dates = [datetime.fromisoformat(cfg[k]) for k in _KEYS[:4]]
            if any(t.utcoffset() is None for t in dates) or not all(a<b for a,b in zip(dates,dates[1:])):
                raise ValueError
            selection = cfg.get("strategies",[s.value for s in StrategyType])
            if len(selection)!=len(set(selection)) or set(selection)-{s.value for s in StrategyType}:
                raise ValueError
        except (OSError,KeyError,TypeError,ValueError):
            raise HTTPException(422,"Require a reviewed dataset, valid strategies and four ordered timezone-aware dates")
        scratch_root=HISTORY/"jobs"
        scratch_root.mkdir(parents=True,exist_ok=True)
        scratch=tempfile.TemporaryDirectory(dir=scratch_root)
        tmp=Path(scratch.name)
        try:
            (tmp/"profile.json").write_text(json.dumps(cfg),encoding="utf8")
            env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","PATH","TEMP","TMP","LANG","WINDIR","LD_LIBRARY_PATH"}}
            env.update(TRADING_MODE="BACKTEST",LIVE_TRADING_ENABLED="false",DEMO_TRADING_ENABLED="false",
                       PYTHON_DOTENV_DISABLED="1",RISK_PERCENT=str(cfg["risk_percent"]),MIN_RISK_REWARD=str(cfg["min_risk_reward"]))
            child=subprocess.Popen([sys.executable,"-I",str(PROJECT/"tools/replay_worker.py"),str(csv),str(tmp)],
                                   cwd=tmp,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except Exception:
            scratch.cleanup()
            raise
        _active=dict(id=uuid4().hex,dataset=request.dataset,state="running",cancelled=False,
                     process=child,scratch=scratch,progress={})
        threading.Thread(target=_finish,args=(child,),daemon=True).start()
        return snapshot()


def _finish(child):
    child.wait()
    with _lock:
        if _active and _active.get("process") is child:
            snapshot()


@router.delete("/job/{job_id}")
def cancel(job_id:str):
    with _lock:
        current=snapshot()
        if current.get("id")!=job_id or current["state"]!="running":
            raise HTTPException(409,"Job is no longer running")
        _active["cancelled"]=True
        _active["state"]="cancelling"
        _active["process"].terminate()
        return snapshot()


def shutdown_worker():
    with _lock:
        if _active and "process" in _active:
            _active["cancelled"]=True
            _active["process"].kill()
            _active["process"].wait()
            snapshot()
