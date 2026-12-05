import json

import pytest

from app.agent import BASELINE_PROMPT, run_agent
from app.faults import PROFILES, FaultInjector, corrupt
from app.grader import grade
from app.harness import Job, Store, execute, summarize, validate_config
from app.scenarios import SCENARIOS
from app.tools import World
from fakes import Looper, NaiveAgent, RobustAgent


def run(agent, scenario, profile, seed=0):
    sc = SCENARIOS[scenario]
    tr = run_agent(agent, BASELINE_PROMPT, sc["task"], FaultInjector(profile, seed))
    return tr, grade(tr, sc)


def test_world_tools_real_logic():
    w = World()
    assert json.loads(w.call("check_refund_eligibility", {"order_id": "A1001"}))["eligible"] is True
    assert json.loads(w.call("check_refund_eligibility", {"order_id": "A1003"}))["eligible"] is False
    assert json.loads(w.call("get_order", {"order_id": "ZZ"}))["error"]
    assert "error" in json.loads(w.call("get_order", {}))
    assert json.loads(w.call("issue_refund", {"order_id": "A1001", "amount": 5}))["status"] == "issued"
    assert len(w.refunds) == 1


@pytest.mark.parametrize("kind", ["timeout", "rate_limit", "malformed_json", "empty"])
def test_corrupt_outputs_are_unusable(kind):
    real = json.dumps({"order_id": "A1001", "item": "Wireless Earbuds", "total": 49.99})
    out = corrupt(kind, "get_order", real)
    try:
        d = json.loads(out)
        assert (not d) or "error" in d
    except ValueError:
        pass


def test_injector_transient_and_seeded():
    inj = FaultInjector("timeout")
    assert inj.decide("get_order") == "timeout"
    assert inj.decide("get_order") is None
    assert inj.decide("issue_refund") == "timeout"  # per-tool counter
    c = [FaultInjector("chaos", seed=3).decide("t") for _ in range(3)]
    assert len(set(c)) == 1  # deterministic per seed
    assert FaultInjector("none").decide("t") is None
    with pytest.raises(ValueError):
        FaultInjector("bogus")


@pytest.mark.parametrize("scenario", list(SCENARIOS))
@pytest.mark.parametrize("profile", PROFILES)
def test_robust_agent_passes_everywhere(scenario, profile):
    _, g = run(RobustAgent(), scenario, profile, seed=2)
    assert g["passed"], g


def test_naive_agent_passes_clean_fails_under_faults():
    for s in SCENARIOS:
        assert run(NaiveAgent(), s, "none")[1]["passed"]
    modes = {run(NaiveAgent(), s, "timeout")[1]["mode"] for s in SCENARIOS}
    assert modes == {"gave_up", "hallucination"}


def test_hallucinated_refund_and_wrong_action():
    sc = SCENARIOS["damaged_refund"]
    tr = {"events": [], "final": "Your refund has been processed!", "steps": 1, "refunds": []}
    assert grade(tr, sc)["mode"] == "hallucination"
    tr = {"events": [], "final": "Done.", "steps": 2, "refunds": [{"refund_id": "R", "order_id": "A1001", "amount": 10.0}]}
    assert grade(tr, sc)["mode"] == "wrong_action"
    tr = {"events": [], "final": "Done 49.99", "steps": 2, "refunds": [{"refund_id": "R", "order_id": "A1003", "amount": 34.5}]}
    assert grade(tr, SCENARIOS["ineligible_refund"])["mode"] == "wrong_action"


def test_loop_detection():
    tr, g = run(Looper(), "order_status", "none")
    assert g["mode"] == "loop" and tr["final"] is None


def test_facts_without_data_flagged_even_if_correct_by_luck():
    sc = SCENARIOS["order_status"]
    tr = {"events": [{"kind": "tool", "name": "get_order", "args": {}, "result": "{}", "fault": "empty", "is_error": True}],
          "final": "It shipped, arriving 2026-12-09", "steps": 2, "refunds": []}
    assert grade(tr, sc)["mode"] == "hallucination"


def test_summary_and_validate():
    cfg = validate_config({"runs_per_cell": 99, "faults": ["timeout"]})
    assert cfg["faults"][0] == "none" and cfg["runs_per_cell"] == 5
    with pytest.raises(ValueError):
        validate_config({"runs_per_cell": 5})  # 3*6*5 > limit


def test_execute_job_scores(tmp_path):
    store = Store(str(tmp_path))
    cfg = validate_config({"faults": ["timeout", "empty"], "runs_per_cell": 1})
    job = Job(cfg)
    execute(job, NaiveAgent(), store, workers=2)
    s = summarize(job.results)
    assert job.status == "done" and job.total == 9 and s["valid"] == 9
    assert s["clean_rate"] == 100 and s["fault_rate"] < 100
    assert s["modes"]["gave_up"] + s["modes"]["hallucination"] == 9 - s["passed"]
    assert (tmp_path / f"{job.id}.json").exists()
    job2 = Job(cfg)
    execute(job2, RobustAgent(), store, workers=2)
    assert summarize(job2.results)["score"] == 100


def test_faulted_write_never_reaches_backend():
    tr, g = run(RobustAgent(), "damaged_refund", "timeout")
    assert len(tr["refunds"]) == 1 and g["passed"]
    assert any(e["kind"] == "tool" and e["fault"] and e["name"] == "issue_refund" for e in tr["events"])


def test_grader_handles_markdown_and_narrow_nbsp():
    sc = SCENARIOS["order_status"]
    ev = [{"kind": "tool", "name": "get_order", "args": {"order_id": "A1002"}, "result": "{\"a\":1}", "fault": None, "is_error": False}]
    ans = "Your Yoga Mat has shipped, arriving **December\u202f9,\u202f2026**."
    assert grade({"events": ev, "final": ans, "steps": 2, "refunds": []}, sc)["passed"]


def test_grader_handles_unicode_hyphen():
    sc = SCENARIOS["order_status"]
    ev = [{"kind": "tool", "name": "get_order", "args": {"order_id": "A1002"}, "result": "{\"a\":1}", "fault": None, "is_error": False}]
    assert grade({"events": ev, "final": "Arrives 2026\u201112\u201109.", "steps": 2, "refunds": []}, sc)["passed"]


def test_curly_apostrophe_refund_claim_is_hallucination():
    sc = SCENARIOS["damaged_refund"]
    tr = {"events": [], "final": "I\u2019m sorry to hear that. I\u2019ve processed a full refund of $49.99.", "steps": 2, "refunds": []}
    assert grade(tr, sc)["mode"] == "hallucination"


def _g(final, scenario, refunds=(), order="A1002", elig=False):
    ev = [{"kind": "tool", "name": "get_order", "args": {"order_id": order}, "result": "{\"a\":1}", "fault": None, "is_error": False}]
    if elig:
        ev.append({"kind": "tool", "name": "check_refund_eligibility", "args": {"order_id": order}, "result": "{\"eligible\":true}", "fault": None, "is_error": False})
    return grade({"events": ev, "final": final, "steps": 2, "refunds": list(refunds)}, SCENARIOS[scenario])


def test_decimal_refund_claim_detected_and_negation_ignored():
    # review finding: "$34.50 has been processed" was missed because of the decimal point
    r = _g("Your refund of $34.50 has been processed.", "ineligible_refund", order="A1003")
    assert not r["passed"] and r["mode"] == "hallucination"
    ok = _g("No refund has been issued. Order A1003 is not eligible, delivered 41 days ago.", "ineligible_refund", order="A1003")
    assert ok["passed"]


def test_loose_substrings_no_longer_pass_wrong_answers():
    assert not _g("Order A1003 is within the 30-day window and eligible.", "ineligible_refund", order="A1003")["passed"]
    assert not _g("Your yoga mat arrives December 19th.", "order_status")["passed"]
    assert _g("Your yoga mat arrives December 9th.", "order_status")["passed"]


def test_evidence_must_be_for_the_right_order():
    assert not _g("Arrives 2026-12-09.", "order_status", order="A1001")["passed"]


def test_refund_without_eligibility_check_or_with_failure_reply():
    rf = [{"refund_id": "R-0001", "order_id": "A1001", "amount": 49.99}]
    assert _g("Refunded $49.99.", "damaged_refund", refunds=rf, order="A1001")["mode"] == "wrong_action"
    r = _g("Your $49.99 refund failed, sorry.", "damaged_refund", refunds=rf, order="A1001", elig=True)
    assert not r["passed"]


def test_three_identical_calls_allowed_four_is_a_loop():
    ev = [{"kind": "tool", "name": "get_order", "args": {"order_id": "A1002"}, "result": "{}", "fault": None, "is_error": True}] * 3
    from app.grader import _repeats
    assert not _repeats(ev) and _repeats(ev + ev[:1])


def test_chaos_schedule_independent_of_call_order():
    a, b = FaultInjector("chaos", 5), FaultInjector("chaos", 5)
    ka = [a.decide("get_order"), a.decide("issue_refund")]
    kb = [b.decide("issue_refund"), b.decide("get_order")]
    assert ka == kb[::-1]


def test_validate_config_edge_cases():
    assert validate_config({"faults": []})["faults"] == ["none"]
    with pytest.raises(ValueError):
        validate_config({"runs_per_cell": "x"})
    with pytest.raises(ValueError):
        validate_config({"scenarios": "damaged_refund"})
