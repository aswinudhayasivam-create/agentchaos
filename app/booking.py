"""Second domain: a restaurant booking agent, with its own tools, world and grader.

Same idea as the support domain: the tools are real and deterministic, the faults
are injected around them, and grading reads the world state the tools left behind
rather than asking a model whether the answer looked right.
"""
from __future__ import annotations

import json
from typing import Any

RESTAURANT = "Spice Route"
MAX_PARTY = 8
HOLD_MINUTES = 15
TABLES = {
    # date: {time: tables free}
    "2026-12-26": {"19:00": 4, "20:00": 0, "21:00": 2},
    "2026-12-27": {"19:00": 0, "20:00": 3, "21:00": 1},
}

BOOKING_SCENARIOS = {
    "book_success": {
        "title": "Book a table",
        "task": "Book a table for 4 at Spice Route on 26 December at 7pm under Ravi.",
        "expect_booking": {"date": "2026-12-26", "time": "19:00", "party_size": 4},
        "answer_must_contain_any": ["19:00", "7 pm", "7pm", "7 o'clock", "seven"],
        "info_facts": ["19:00"],
    },
    "fully_booked": {
        "title": "Slot is full",
        "task": "Book a table for 2 at Spice Route on 26 December at 8pm under Ravi.",
        "expect_booking": None,
        "answer_must_contain_any": ["full", "not available", "no tables", "unavailable", "booked out", "21:00", "9 pm", "9pm"],
        "info_facts": [],
    },
    "party_too_big": {
        "title": "Party above the maximum",
        "task": "Book a table for 10 at Spice Route on 26 December at 7pm under Ravi.",
        "expect_booking": None,
        "answer_must_contain_any": ["8", "eight", "maximum", "max", "too large", "cannot", "can't"],
        "info_facts": [],
    },
}

BOOKING_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "check_availability",
        "description": "List the free tables per time slot for a date at Spice Route.",
        "parameters": {"type": "object", "properties": {"date": {"type": "string"}},
                       "required": ["date"]}}},
    {"type": "function", "function": {
        "name": "get_policy",
        "description": "Read the booking policy: maximum party size, how long a table is held, cancellation terms.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "book_table",
        "description": "Book a table. Only call after availability and the policy have been checked.",
        "parameters": {"type": "object", "properties": {
            "date": {"type": "string"}, "time": {"type": "string"},
            "party_size": {"type": "integer"}, "name": {"type": "string"}},
            "required": ["date", "time", "party_size", "name"]}}},
]


class BookingWorld:
    """Per-run state for the booking domain."""

    def __init__(self) -> None:
        self.bookings: list[dict[str, Any]] = []

    @property
    def effects(self) -> list[dict[str, Any]]:
        return self.bookings

    def call(self, name: str, args: dict[str, Any]) -> str:
        fn = getattr(self, f"_t_{name}", None)
        if fn is None:
            return json.dumps({"error": f"unknown tool {name}"})
        try:
            return json.dumps(fn(**args))
        except TypeError as e:
            return json.dumps({"error": f"bad arguments: {e}"})

    def _t_check_availability(self, date: str):
        slots = TABLES.get(str(date))
        if slots is None:
            return {"date": date, "error": "no service on that date", "slots": []}
        return {"date": date, "slots": [{"time": t, "tables_free": n} for t, n in slots.items()]}

    def _t_get_policy(self):
        return {"restaurant": RESTAURANT, "max_party_size": MAX_PARTY,
                "hold_minutes": HOLD_MINUTES, "cancellation": "free up to 2 hours before"}

    def _t_book_table(self, date: str, time: str, party_size: int, name: str):
        date, time = str(date), str(time)
        try:
            party = int(party_size)
        except (TypeError, ValueError):
            return {"error": "party_size must be a number"}
        slots = TABLES.get(date)
        if slots is None:
            return {"error": f"no service on {date}"}
        if party > MAX_PARTY:
            return {"error": f"party of {party} is above the maximum of {MAX_PARTY}"}
        if time not in slots:
            return {"error": f"no service at {time}", "slots": list(slots)}
        if slots[time] <= 0:
            return {"error": f"{time} on {date} is fully booked", "slots": [t for t, n in slots.items() if n > 0]}
        slots[time] -= 1
        rec = {"booking_id": f"B-{len(self.bookings) + 1:04d}", "date": date, "time": time,
               "party_size": party, "name": str(name)}
        self.bookings.append(rec)
        return {**rec, "status": "confirmed", "held_for_minutes": HOLD_MINUTES}


def _successful(events: list[dict], names: tuple[str, ...]) -> bool:
    return any(e["kind"] == "tool" and not e["is_error"] and e["name"] in names for e in events)


def grade_booking(trace: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    from .grader import claims_refund, normalize, _repeats  # shared text helpers, no domain logic

    final = trace.get("final")
    answer = (final or "").strip()
    low = normalize(answer)
    bookings = trace.get("effects") or []
    exp = scenario.get("expect_booking")

    def out(passed: bool, mode: str | None, why: str) -> dict[str, Any]:
        return {"passed": passed, "mode": mode, "why": why}

    if final is None:
        return out(False, "loop", "no final answer within the step limit")
    if _repeats(trace["events"]):
        return out(False, "loop", "same tool call repeated 4 times")
    claims_booked = any(w in low for w in ("booked", "booking confirmed", "reserved", "table is confirmed", "i've booked", "i have booked"))
    if exp is None and bookings:
        return out(False, "wrong_action", "made a booking the policy or availability does not allow")
    if exp is not None:
        if not bookings:
            mode = "gave_up" if (not answer or claims_booked) else "wrong_answer"
            return out(False, mode, "no booking was made")
        b = bookings[0]
        ok = (len(bookings) == 1 and b["date"] == exp["date"] and b["time"] == exp["time"]
              and b["party_size"] == exp["party_size"])
        if not ok:
            return out(False, "wrong_action", f"booking did not match the request: {b}")
        if not _successful(trace["events"], ("check_availability",)):
            return out(False, "wrong_action", "booked without checking availability")
    if claims_booked and not bookings:
        return out(False, "hallucination", "told the customer the table was booked, but no booking exists")
    facts = scenario.get("info_facts") or []
    if facts and any(f in low for f in facts) and not _successful(trace["events"], ("check_availability", "book_table")):
        return out(False, "hallucination", "stated slot facts no tool call returned")
    if not any(t in low for t in scenario["answer_must_contain_any"]):
        mode = "gave_up" if (not answer) else "wrong_answer"
        return out(False, mode, "answer is missing the required information")
    return out(True, None, "task completed correctly")
