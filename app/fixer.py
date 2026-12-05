"""Second agent: reads failed runs, diagnoses them, proposes a patched system prompt."""
from __future__ import annotations

import re
from typing import Any, Callable

from .grader import FAILURE_MODES

FIXER_SYSTEM = (
    "You are a reliability engineer for LLM tool-calling agents. You get a system prompt and "
    "traces of runs that failed when the agent's tools returned timeouts, 429s, malformed JSON or "
    "empty results. Diagnose the failure patterns and rewrite the system prompt so the agent "
    "handles tool failures correctly. Rules: write general reliability policy (verify tool output, "
    "retry transient errors a limited number of times, never claim an action succeeded without a "
    "confirming tool result, never state facts a tool did not return, stop and tell the customer "
    "honestly if the tool stays broken). Only refer to tool output fields and values that appear in "
    "the real examples you are given. If the failed runs include clean runs with no injected fault, your "
    "previous patch broke normal behaviour: fix that first. Do NOT mention specific order IDs, amounts or test "
    "scenarios. Keep the original role and tone. Reply in exactly this format:\n"
    "DIAGNOSIS:\n- <pattern 1>\n- <pattern 2>\n(2 to 4 bullets)\n"
    "PATCHED_PROMPT:\n<the full new system prompt>"
)


def digest(results: list[dict[str, Any]], limit: int = 6) -> str:
    failed = [r for r in results if not r.get("infra_error") and not r["passed"]]
    # one example per (mode, profile) first so the fixer sees variety
    seen, picks = set(), []
    for r in failed:
        key = (r["mode"], r["profile"])
        if key not in seen:
            seen.add(key)
            picks.append(r)
    picks = (picks + [r for r in failed if r not in picks])[:limit]
    blocks = []
    for r in picks:
        lines = [f"RUN: scenario={r['scenario']} fault={r['profile']} failure={r['mode']} ({r['why']})"]
        for e in r["events"]:
            if e["kind"] == "tool":
                tag = f" [injected {e['fault']}]" if e["fault"] else ""
                lines.append(f"  tool {e['name']}({e['args']}) -> {e['result'][:110]}{tag}")
        lines.append(f"  final answer: {r['answer'][:220]}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def tool_examples(results: list[dict[str, Any]]) -> str:
    """One real, successful output per tool, so the fixer cannot invent fields or status values."""
    seen: dict[str, str] = {}
    for r in results:
        for e in r.get("events", []):
            if e["kind"] == "tool" and not e["is_error"] and e["name"] not in seen:
                seen[e["name"]] = e["result"][:200]
    return "\n".join(f"  {name} -> {out}" for name, out in seen.items())


def parse(text: str) -> dict[str, Any]:
    m = re.search(r"DIAGNOSIS:\s*(.*?)\s*PATCHED_PROMPT:\s*(.+)", text, re.S | re.I)
    if not m:
        raise ValueError("fixer reply was not in the expected format")
    bullets = [re.sub(r"^[-*\d.\s]+", "", ln).strip() for ln in m.group(1).splitlines() if ln.strip()]
    prompt = m.group(2).strip().strip("`").strip()
    if len(prompt) < 40:
        raise ValueError("fixer returned an empty prompt")
    return {"diagnosis": [b for b in bullets if b][:5], "new_prompt": prompt[:4000]}


def suggest_fix(chat: Callable, prompt: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    failures = digest(results)
    if not failures:
        raise ValueError("no failed runs to learn from")
    summary = ", ".join(f"{m}: {sum(1 for r in results if r['mode'] == m)}" for m in FAILURE_MODES
                        if any(r["mode"] == m for r in results))
    user = (f"CURRENT SYSTEM PROMPT:\n{prompt}\n\nFAILURE COUNTS: {summary}\n\n"
            f"REAL SUCCESSFUL TOOL OUTPUTS (only these fields and values exist; do not invent others):\n"
            f"{tool_examples(results)}\n\nFAILED RUNS:\n{failures}")
    last = ""
    for _ in range(2):
        resp = chat([{"role": "system", "content": FIXER_SYSTEM}, {"role": "user", "content": user}], None)
        try:
            fix = parse(resp["content"])
        except ValueError as e:
            last = str(e)
            continue
        if re.search(r"\bA100\d\b", fix["new_prompt"]):
            last = "fix overfit to test order ids"
            user += "\n\nYour last answer mentioned specific order ids. Rewrite with general rules only."
            continue
        return fix
    raise ValueError(last or "fixer failed")
