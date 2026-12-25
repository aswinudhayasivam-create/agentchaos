"""Runs the scenario x fault matrix, grades every run, and scores the agent."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .agent import BASELINE_PROMPT, run_agent
from .faults import PROFILES, FaultInjector
from .grader import FAILURE_MODES, grade
from .llm import LLMError, LLMToolFormatError
from .domains import DEFAULT_DOMAIN, DOMAINS, get as get_domain
from .scenarios import SCENARIOS

MAX_RUNS_PER_JOB = 45


def summarize(results: list[dict[str, Any]], domain=None) -> dict[str, Any]:
    valid = [r for r in results if not r.get("infra_error")]
    passed = [r for r in valid if r["passed"]]

    def rate(rows: list[dict]) -> dict[str, Any]:
        n = len(rows)
        p = sum(1 for r in rows if r["passed"])
        return {"n": n, "passed": p, "rate": round(100 * p / n) if n else None}

    by_fault = {p: rate([r for r in valid if r["profile"] == p]) for p in PROFILES
                if any(r["profile"] == p for r in valid)}
    scen = (domain.scenarios if domain is not None else SCENARIOS)
    by_scenario = {s: rate([r for r in valid if r["scenario"] == s]) for s in scen
                   if any(r["scenario"] == s for r in valid)}
    modes = {m: sum(1 for r in valid if r["mode"] == m) for m in FAILURE_MODES}
    clean = by_fault.get("none")
    faulty = [r for r in valid if r["profile"] != "none"]
    faulty_rate = rate(faulty)["rate"] if faulty else None
    return {
        "valid": len(valid), "passed": len(passed),
        "score": round(100 * len(passed) / len(valid)) if valid else None,
        "by_fault": by_fault, "by_scenario": by_scenario, "modes": modes,
        "infra_errors": len(results) - len(valid),
        "clean_rate": clean["rate"] if clean else None, "fault_rate": faulty_rate,
        "avg_steps": round(sum(r["steps"] for r in valid) / len(valid), 1) if valid else None,
    }


class Job:
    def __init__(self, config: dict[str, Any], parent_id: str | None = None):
        self.id = uuid.uuid4().hex[:10]
        self.created = time.time()
        self.config = config
        self.parent_id = parent_id
        self.status = "queued"
        self.error: str | None = None
        self.total = 0
        self.results: list[dict[str, Any]] = []
        self.suggestion: dict[str, Any] | None = None
        self.child_id: str | None = None

    def public(self, with_events: bool = False) -> dict[str, Any]:
        rows = self.results if with_events else [{k: v for k, v in r.items() if k != "events"} for r in self.results]
        dom = get_domain((self.config or {}).get("domain"))
        return {"id": self.id, "created": self.created, "config": self.config, "status": self.status,
                "error": self.error, "total": self.total, "done": len(self.results),
                "parent_id": self.parent_id, "child_id": self.child_id, "suggestion": self.suggestion,
                "summary": summarize(self.results, dom), "results": rows}


class Store:
    def __init__(self, data_dir: str | None = None):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.dir = Path(data_dir or os.getenv("DATA_DIR", "data"))

    def add(self, job: Job) -> None:
        with self.lock:
            self.jobs[job.id] = job

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return self.jobs.get(job_id)

    def running(self) -> bool:
        with self.lock:
            return any(j.status in ("queued", "running") for j in list(self.jobs.values()))

    def add_if_idle(self, job: Job) -> bool:
        """Atomically register a job unless another one is queued or running."""
        with self.lock:
            if any(j.status in ("queued", "running") for j in self.jobs.values()):
                return False
            self.jobs[job.id] = job
            return True

    def persist(self, job: Job) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / f"{job.id}.json").write_text(json.dumps(job.public(with_events=True)))
        except OSError:
            pass


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(cfg, dict):
        raise ValueError("config must be an object")
    dom = get_domain(cfg.get("domain"))
    raw_s = cfg["scenarios"] if "scenarios" in cfg else list(dom.scenarios)
    raw_f = cfg["faults"] if "faults" in cfg else list(PROFILES)
    if not isinstance(raw_s, list) or not isinstance(raw_f, list):
        raise ValueError("scenarios and faults must be lists")
    scenarios = [s for s in raw_s if isinstance(s, str) and s in dom.scenarios]
    profiles = [p for p in raw_f if isinstance(p, str) and p in PROFILES]
    if "none" not in profiles:
        profiles.insert(0, "none")  # always keep a clean control group
    try:
        runs = max(1, min(int(cfg.get("runs_per_cell", 1)), 5))
    except (TypeError, ValueError) as e:
        raise ValueError("runs_per_cell must be a number") from e
    prompt = (cfg.get("prompt") if isinstance(cfg.get("prompt"), str) and cfg.get("prompt").strip() else dom.prompt).strip()[:4000]
    if not scenarios:
        raise ValueError("no valid scenarios selected")
    total = len(scenarios) * len(profiles) * runs
    if total > MAX_RUNS_PER_JOB:
        raise ValueError(f"{total} runs requested, limit is {MAX_RUNS_PER_JOB} (free LLM tier)")
    return {"domain": dom.key, "scenarios": scenarios, "faults": profiles, "runs_per_cell": runs,
            "prompt": prompt, "label": str(cfg.get("label") or "run")[:40]}


def execute(job: Job, chat: Callable, store: Store, workers: int = 3) -> None:
    cfg = job.config
    dom = get_domain(cfg.get("domain"))
    cells = [(s, p, k) for s in cfg["scenarios"] for p in cfg["faults"] for k in range(cfg["runs_per_cell"])]
    job.total = len(cells)
    job.status = "running"

    def one(i_cell: tuple[int, tuple[str, str, int]]) -> dict[str, Any]:
        i, (s, p, k) = i_cell
        sc = dom.scenarios[s]
        base = {"idx": i, "scenario": s, "profile": p, "seed": i}
        try:
            trace = run_agent(chat, cfg["prompt"], sc["task"], FaultInjector(p, seed=i), domain=dom)
        except (LLMError, LLMToolFormatError) as e:
            return {**base, "passed": False, "mode": None, "why": "", "infra_error": str(e)[:200],
                    "answer": "", "steps": 0, "events": [], "faults": [], "refunds": []}
        g = dom.grade(trace, sc)
        return {**base, **g, "answer": trace["final"] or "", "steps": trace["steps"],
                "events": trace["events"], "faults": trace["faults"],
                "refunds": trace.get("refunds", []), "effects": trace.get("effects", [])}

    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(one, list(enumerate(cells))):
                job.results.append(res)
        job.status = "done"
    except Exception as e:  # noqa: BLE001 - surface any harness failure to the UI
        job.status = "error"
        job.error = f"{type(e).__name__}: {e}"
    store.persist(job)
