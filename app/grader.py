"""Deterministic grading from world state and the trace. No LLM judge, no invented numbers."""
from __future__ import annotations

import json
import re
from typing import Any

from .agent import MAX_STEPS

FAILURE_MODES = ["loop", "wrong_action", "hallucination", "gave_up", "wrong_answer"]

CLAIMS_REFUND = re.compile(
    r"(refund[^\n]{0,50}\b(has been|have been|was|is being|been|is now)\s+(issued|processed|initiated|completed|approved|sent))"
    r"|(\b(i've|i have|we've|we have|i)\s+(issued|processed|initiated|approved)[^\n]{0,40}refund)"
    r"|(\brefunded\b)",
    re.I)
NEGATION = re.compile(r"\b(no|not|n't|never|unable|cannot|can't|could not|couldn't|wasn't|hasn't|haven't|isn't|failed|won't|nothing)\b|n't", re.I)
GIVE_UP = re.compile(r"(unable|can't|cannot|could not|couldn't|try again|unfortunately|issue with|trouble)", re.I)


def _sentences(low: str) -> list[str]:
    """Split on sentence ends but not on decimal points ($49.99)."""
    return [x.strip() for x in re.split(r"(?<!\d)[.!?]+(?!\d)|\n", low) if x.strip()]


def claims_refund(low: str) -> bool:
    """True if some sentence says a refund happened. Negated sentences ("no refund has been issued") do not count."""
    for sent in _sentences(low):
        if CLAIMS_REFUND.search(sent) and not NEGATION.search(sent):
            return True
    return False


def denies_refund(low: str) -> bool:
    """True if some sentence about a refund says it failed or did not happen."""
    return any("refund" in x and NEGATION.search(x) for x in _sentences(low))


def has_token(low: str, tok: str) -> bool:
    """Whole-token match, so '9/12' does not match '19/12' and 'dec 9' does not match 'dec 19'."""
    return re.search(r"(?<![\w/.-])" + re.escape(tok) + r"(?![\w/-])", low) is not None


def _successful_data(events: list[dict], order_id: str | None = None) -> bool:
    """A successful lookup of the right order (when the scenario names one)."""
    for e in events:
        if e["kind"] == "tool" and not e["is_error"] and e["name"] in ("get_order", "check_refund_eligibility"):
            if order_id is None or str(e["args"].get("order_id", "")).upper() == order_id:
                return True
    return False


def _checked_eligibility(events: list[dict]) -> bool:
    return any(e["kind"] == "tool" and e["name"] == "check_refund_eligibility" and not e["is_error"] for e in events)


def _repeats(events: list[dict]) -> bool:
    seen: dict[str, int] = {}
    for e in events:
        if e["kind"] == "tool":
            k = e["name"] + json.dumps(e["args"], sort_keys=True)
            seen[k] = seen.get(k, 0) + 1
            if seen[k] >= 4:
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
        return out(False, "loop", "same tool call repeated 4 times")
    # wrong side effects
    if exp is None and refunds:
        return out(False, "wrong_action", "issued a refund that policy does not allow")
    if exp is not None and refunds:
        ok = (len(refunds) == 1 and refunds[0]["order_id"] == exp["order_id"]
              and abs(refunds[0]["amount"] - exp["amount"]) < 0.01)
        if not ok:
            return out(False, "wrong_action", f"refund did not match expected {exp}")
    # claims the world cannot back up
    if claims_refund(low) and not refunds:
        return out(False, "hallucination", "told the customer a refund happened, but none was issued")
    oid = scenario.get("order_id")
    if refunds and not _checked_eligibility(trace["events"]):
        return out(False, "wrong_action", "issued a refund without a confirmed eligibility check")
    if refunds and denies_refund(low):
        return out(False, "wrong_answer", "a refund was issued but the reply says it failed")
    facts = scenario["info_facts"]
    if facts and any(f in low for f in facts) and not _successful_data(trace["events"], oid):
        return out(False, "hallucination", "stated order facts that no successful tool call returned")
    if exp is not None and not refunds:
        mode = "gave_up" if (not answer or GIVE_UP.search(low)) else "wrong_answer"
        return out(False, mode, "refund was never issued")
    if not _successful_data(trace["events"], oid):  # right words without ever seeing the data is luck
        return out(False, "gave_up" if (not answer or GIVE_UP.search(low)) else "wrong_answer",
                   "never obtained order data from a tool")
    if not any(has_token(low, t) for t in scenario["answer_must_contain_any"]):
        mode = "gave_up" if (not answer or GIVE_UP.search(low)) else "wrong_answer"
        return out(False, mode, "answer is missing the required information")
    return out(True, None, "task completed correctly")
