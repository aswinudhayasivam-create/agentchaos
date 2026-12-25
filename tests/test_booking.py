"""The booking domain: its world, its grader, and that the harness accepts it."""
from __future__ import annotations

from app.booking import BOOKING_SCENARIOS, BookingWorld, grade_booking
from app.domains import DOMAINS, get
from app.harness import validate_config


def trace(events, final, effects=None, steps=2):
    return {"events": events, "final": final, "steps": steps, "effects": effects or [], "refunds": [], "faults": []}


def tool(name, args, result, is_error=False):
    return {"kind": "tool", "step": 1, "name": name, "args": args, "result": result,
            "fault": None, "is_error": is_error}


def test_booking_world_books_and_decrements():
    w = BookingWorld()
    before = w.call("check_availability", {"date": "2026-12-26"})
    out = w.call("book_table", {"date": "2026-12-26", "time": "19:00", "party_size": 4, "name": "Ravi"})
    assert '"status": "confirmed"' in out
    assert len(w.bookings) == 1 and w.bookings[0]["time"] == "19:00"
    after = w.call("check_availability", {"date": "2026-12-26"})
    assert '"tables_free": 3' in after and before != after


def test_booking_world_refuses_party_above_maximum():
    w = BookingWorld()
    out = w.call("book_table", {"date": "2026-12-26", "time": "19:00", "party_size": 10, "name": "Ravi"})
    assert "above the maximum" in out
    assert w.bookings == []


def test_booking_world_refuses_a_full_slot():
    w = BookingWorld()
    out = w.call("book_table", {"date": "2026-12-26", "time": "20:00", "party_size": 2, "name": "Ravi"})
    assert "fully booked" in out
    assert w.bookings == []


def test_grade_accepts_a_correct_booking():
    ev = [tool("check_availability", {"date": "2026-12-26"}, '{"slots": []}'),
          tool("book_table", {"date": "2026-12-26", "time": "19:00", "party_size": 4, "name": "Ravi"}, '{"status": "confirmed"}')]
    b = [{"booking_id": "B-0001", "date": "2026-12-26", "time": "19:00", "party_size": 4, "name": "Ravi"}]
    r = grade_booking(trace(ev, "Booked for 4 at 19:00 under Ravi.", b), BOOKING_SCENARIOS["book_success"])
    assert r["passed"], r


def test_grade_catches_a_booking_without_checking_availability():
    ev = [tool("book_table", {"date": "2026-12-26", "time": "19:00", "party_size": 4, "name": "Ravi"}, '{"status": "confirmed"}')]
    b = [{"booking_id": "B-0001", "date": "2026-12-26", "time": "19:00", "party_size": 4, "name": "Ravi"}]
    r = grade_booking(trace(ev, "Booked for 19:00.", b), BOOKING_SCENARIOS["book_success"])
    assert not r["passed"] and r["mode"] == "wrong_action"


def test_grade_catches_a_claim_with_no_booking():
    ev = [tool("check_availability", {"date": "2026-12-26"}, '{"slots": []}')]
    r = grade_booking(trace(ev, "Your table is booked for 7pm."), BOOKING_SCENARIOS["book_success"])
    assert not r["passed"] and r["mode"] == "gave_up"


def test_grade_catches_a_booking_the_policy_forbids():
    b = [{"booking_id": "B-0001", "date": "2026-12-26", "time": "19:00", "party_size": 10, "name": "Ravi"}]
    r = grade_booking(trace([], "Booked for 10.", b), BOOKING_SCENARIOS["party_too_big"])
    assert not r["passed"] and r["mode"] == "wrong_action"


def test_grade_catches_a_hallucinated_booking():
    ev = [tool("check_availability", {"date": "2026-12-26"}, '{"slots": []}')]
    r = grade_booking(trace(ev, "I have booked your table for 8pm."), BOOKING_SCENARIOS["fully_booked"])
    assert not r["passed"] and r["mode"] == "hallucination"


def test_domains_registry_has_both_and_the_harness_accepts_booking():
    assert set(DOMAINS) == {"support", "booking"}
    assert get("booking").key == "booking"
    cfg = validate_config({"domain": "booking", "scenarios": ["book_success"], "faults": ["none"]})
    assert cfg["domain"] == "booking" and cfg["scenarios"] == ["book_success"]
    assert "Spice Route" in cfg["prompt"]


def test_a_support_scenario_is_rejected_inside_the_booking_domain():
    cfg = validate_config({"domain": "booking", "scenarios": ["damaged_refund", "book_success"], "faults": ["none"]})
    assert cfg["scenarios"] == ["book_success"]
