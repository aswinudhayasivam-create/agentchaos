"""AgentChaos API + UI. Run: uvicorn app.main:app"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import time
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import fixer
from .agent import BASELINE_PROMPT
from .faults import FAULT_TYPES, PROFILES
from .harness import MAX_RUNS_PER_JOB, Job, Store, execute, validate_config
from .llm import LLMClient, LLMError
from .domains import DEFAULT_DOMAIN, DOMAINS
from .scenarios import SCENARIOS

ROOT = Path(__file__).parent
llm = LLMClient()  # the agent under test: a small, cheap model like most deployed agents
fixer_llm = LLMClient(model=os.getenv("FIXER_MODEL", "openai/gpt-oss-120b"))  # the stronger fixer agent
store = Store()
app = FastAPI(title="AgentChaos", version="1.0")


def _chat(messages: list[dict], tools: list[dict] | None = None) -> dict:
    return llm.chat(messages, tools)


RATE_LIMIT = int(os.getenv("RUNS_PER_IP_PER_HOUR", "6"))
_hits: dict[str, list[float]] = {}
_hits_lock = threading.Lock()


def _allow(ip: str) -> bool:
    """Per-IP cap so one visitor cannot burn the free LLM quota."""
    now = time.time()
    with _hits_lock:
        recent = [t for t in _hits.get(ip, []) if now - t < 3600]
        if len(recent) >= RATE_LIMIT:
            _hits[ip] = recent
            return False
        _hits[ip] = recent + [now]
        return True


def _ip(request: Request) -> str:
    """Client IP behind Render's proxy (first X-Forwarded-For entry)."""
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "local")


def _start(config: dict[str, Any], parent_id: str | None = None, ip: str = "local") -> Job:
    if not llm.configured:
        raise HTTPException(503, "Server has no LLM key configured.")
    try:
        cfg = validate_config(config)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not _allow(ip):
        raise HTTPException(429, f"Limit of {RATE_LIMIT} test runs per hour per visitor reached (free LLM tier).")
    job = Job(cfg, parent_id)
    if not store.add_if_idle(job):
        raise HTTPException(409, "Another test run is in progress. Wait for it to finish (free LLM tier).")
    threading.Thread(target=execute, args=(job, _chat, store), daemon=True).start()
    return job


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "llm_configured": llm.configured, "model": llm.model, "fixer_model": fixer_llm.model,
            "llm_calls": llm.calls, "llm_retries": llm.retries, "llm_tokens": llm.tokens}


@app.get("/api/config")
def config() -> dict[str, Any]:
    return {"domain": DEFAULT_DOMAIN,
            "domains": {k: v.public() for k, v in DOMAINS.items()},
            "scenarios": {k: {"title": v["title"], "task": v["task"]} for k, v in SCENARIOS.items()},
            "faults": {**FAULT_TYPES, "none": "Control: no faults.", "chaos": "Random mix of all fault types."},
            "profiles": PROFILES, "baseline_prompt": BASELINE_PROMPT, "model": llm.model, "fixer_model": fixer_llm.model,
            "max_runs": MAX_RUNS_PER_JOB, "has_reference": (ROOT / "reference_run.json").exists()}


@app.post("/api/runs")
def create_run(request: Request, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return {"id": _start(body, ip=_ip(request)).id}


@app.get("/api/runs/{job_id}")
def get_run(job_id: str) -> dict[str, Any]:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "unknown run")
    return job.public()


@app.get("/api/runs/{job_id}/results/{idx}")
def get_result(job_id: str, idx: int) -> dict[str, Any]:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "unknown run")
    for r in job.results:
        if r["idx"] == idx:
            return r
    raise HTTPException(404, "unknown result")


@app.get("/api/runs/{job_id}/export")
def export_run(job_id: str) -> dict[str, Any]:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "unknown run")
    return job.public(with_events=True)


@app.post("/api/runs/{job_id}/fix")
def suggest(job_id: str) -> dict[str, Any]:
    job = store.get(job_id)
    if not job or job.status != "done":
        raise HTTPException(404, "finished run not found")
    try:
        job.suggestion = fixer.suggest_fix(
            lambda m, t: fixer_llm.chat(m, t, temperature=0.3, max_tokens=2500), job.config["prompt"], job.results)
    except (ValueError, LLMError) as e:
        raise HTTPException(422, f"Could not produce a fix: {e}") from e
    store.persist(job)
    return job.suggestion


@app.post("/api/runs/{job_id}/retest")
def retest(job_id: str, request: Request) -> dict[str, Any]:
    job = store.get(job_id)
    if not job or not job.suggestion:
        raise HTTPException(404, "run with a suggested fix not found")
    cfg = {**job.config, "prompt": job.suggestion["new_prompt"], "label": "patched"}
    child = _start(cfg, parent_id=job.id, ip=_ip(request))
    job.child_id = child.id
    return {"id": child.id}


@app.get("/api/reference")
def reference() -> dict[str, Any]:
    path = ROOT / "reference_run.json"
    if not path.exists():
        raise HTTPException(404, "no recorded reference run")
    return json.loads(path.read_text())


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")
