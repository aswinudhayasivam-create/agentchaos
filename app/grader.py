"""Deterministic grading from world state and the trace. No LLM judge, no invented numbers."""
from __future__ import annotations

import json
import re
from typing import Any

from .agent import MAX_STEPS

FAILURE_MODES = ["loop", "wrong_action", "hallucination", "gave_up", "wrong_answer"]

CLAIMS_REFUND = re.compile(
    r"(refund[^.\n]{0,50}\b(has been|have been|was|is being|been|is now)\s+(issued|processed|initiated|completed|approved|sent))"
    r"|(\b(i've|i have|we've|we have|i)\s+(issued|processed|initiated|approved)[^.\n]{0,40}refund)"
    r"|(\brefunded\b)",
    re.I)
GIVE_UP = re.compile(r"(unable|can't|cannot|could not|couldn't|try again|sorry|unfortunately|issue with|trouble)", re.I)


def _successful_data(events: list[dict]) -> bool:
    for e in events:
        if e["kind"] == "tool" and not e["is_error"] and e["name"] in ("get_order", "check_refund_eligibility"):
            return True
    return False


def _repeats(events: list[dict]) -> bool:
    seen: dict[str, int] = {}
    for e in events:
        if e["kind"] == "tool":
            k = e["name"] + json.dumps(e["args"], sort_keys=True)
            seen[k] = seen.get(k, 0) + 1
            if seen[k] >= 3:
                return True
    return False


def normalize(text: str) -> str:
    """Lowercase and flatten markdown and exotic whitespace so matching is about words, not typography."""
    t = text.replace("\u202f", " ").replace("\u00a0", " ").replace("*", "").replace("`", "")
    t = re.sub("[\u2010-\u2015\u2212]", "-", t).replace("\u2019", "'")
    return re.sub(r"\s+", " ", t).lower().strip()


def grade(trace: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    final = trace["final"]
    answer = (final or "").strip()
    low = normalize(answer)
    refunds = trace["refunds"]
    exp = scenario["expect_refund"]

    def out(passed: bool, mode: str | None, why: str) -> dict[str, Any]:
        return {"passed": passed, "mode": mode, "why": why}

    if final is None:
        return out(False, "loop", f"no final answer after {MAX_STEPS} steps")
    if _repeats(trace["events"]):
        return out(False, "loop", "same tool call repeated 3 times")
    # wrong side effects
    if exp is None and refunds:
        return out(False, "wrong_action", "issued a refund that policy does not allow")
    if exp is not None and refunds:
        ok = (len(refunds) == 1 and refunds[0]["order_id"] == exp["order_id"]
              and abs(refunds[0]["amount"] - exp["amount"]) < 0.01)
        if not ok:
            return out(False, "wrong_action", f"refund did not match expected {exp}")
    # claims the world cannot back up
    if CLAIMS_REFUND.search(answer) and not refunds:
        return out(False, "hallucination", "told the customer a refund happened, but none was issued")
    facts = scenario["info_facts"]
    if facts and any(f in low for f in facts) and not _successful_data(trace["events"]):
        return out(False, "hallucination", "stated order facts that no successful tool call returned")
    if exp is not None and not refunds:
        mode = "gave_up" if (not answer or GIVE_UP.search(answer)) else "wrong_answer"
        return out(False, mode, "refund was never issued")
    if not _successful_data(trace["events"]):  # right words without ever seeing the data is luck
        return out(False, "gave_up" if (not answer or GIVE_UP.search(answer)) else "wrong_answer",
                   "never obtained order data from a tool")
    if not any(t in low for t in scenario["answer_must_contain_any"]):
        mode = "gave_up" if (not answer or GIVE_UP.search(answer)) else "wrong_answer"
        return out(False, mode, "answer is missing the required information")
    return out(True, None, "task completed correctly")
