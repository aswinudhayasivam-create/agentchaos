"""Re-grade a saved run file with the current grader (deterministic, uses the stored traces only).

Usage: python scripts/regrade.py app/reference_run.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.grader import grade  # noqa: E402
from app.harness import summarize  # noqa: E402
from app.scenarios import SCENARIOS  # noqa: E402


def regrade(job: dict) -> dict:
    for r in job["results"]:
        if r.get("infra_error"):
            continue
        trace = {"events": r["events"], "final": r["answer"] or None, "steps": r["steps"], "refunds": r["refunds"]}
        r.update(grade(trace, SCENARIOS[r["scenario"]]))
    job["summary"] = summarize(job["results"])
    return job


if __name__ == "__main__":
    path = Path(sys.argv[1])
    data = json.loads(path.read_text())
    for key in ("baseline", "patched"):
        if key in data:
            before = data[key]["summary"]["score"]
            regrade(data[key])
            print(key, before, "->", data[key]["summary"]["score"], data[key]["summary"]["modes"])
    path.write_text(json.dumps(data))
