import time

import pytest
from fastapi.testclient import TestClient

from app import fixer, main
from app.harness import Store
from fakes import NaiveAgent, RobustAgent

GOOD = ("DIAGNOSIS:\n- Agent gives up after a single tool error\n- Agent states facts after empty output\n"
        "PATCHED_PROMPT:\nYou are a customer support agent for ShopEase. If a tool errors, times out or returns "
        "empty or malformed output, retry that call up to twice. Never claim a refund was issued without a "
        "confirming tool result.")


def test_fixer_parse_and_overfit_guard():
    fx = fixer.parse(GOOD)
    assert len(fx["diagnosis"]) == 2 and "retry" in fx["new_prompt"]
    with pytest.raises(ValueError):
        fixer.parse("nonsense")
    results = [{"scenario": "order_status", "profile": "timeout", "mode": "gave_up", "why": "x", "passed": False,
                "answer": "Sorry", "events": [{"kind": "tool", "name": "get_order", "args": {}, "result": "ERROR", "fault": "timeout", "is_error": True}]}]
    replies = iter(["DIAGNOSIS:\n- a\nPATCHED_PROMPT:\nAlways check order A1001 first, and retry tools on error twice please.", GOOD])
    out = fixer.suggest_fix(lambda m, t: {"content": next(replies), "tool_calls": []}, "p", results)
    assert "A1001" not in out["new_prompt"]
    with pytest.raises(ValueError):
        fixer.suggest_fix(lambda m, t: {"content": GOOD, "tool_calls": []}, "p", [])


def test_api_flow(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "store", Store(str(tmp_path)))
    monkeypatch.setattr(main.llm, "api_key", "test")
    agents = {"cur": NaiveAgent()}

    def fake_chat(messages, tools=None):
        time.sleep(0.02)
        if tools is None:
            return {"content": GOOD, "tool_calls": []}
        if "retry that call" in messages[0]["content"]:
            agents["cur"] = RobustAgent()
        else:
            agents["cur"] = NaiveAgent()
        return agents["cur"](messages, tools)

    monkeypatch.setattr(main, "_chat", fake_chat)
    monkeypatch.setattr(main.fixer_llm, "chat", lambda m, t=None, **kw: fake_chat(m, t))
    c = TestClient(main.app)
    assert c.get("/api/health").json()["llm_configured"]
    assert "baseline_prompt" in c.get("/api/config").json()
    assert c.get("/").status_code == 200
    assert c.post("/api/runs", json={"runs_per_cell": 5}).status_code == 400
    rid = c.post("/api/runs", json={"faults": ["timeout", "empty"]}).json()["id"]
    assert c.post("/api/runs", json={}).status_code == 409
    for _ in range(100):
        run = c.get(f"/api/runs/{rid}").json()
        if run["status"] == "done":
            break
        time.sleep(0.1)
    assert run["status"] == "done" and run["summary"]["score"] < 100
    assert "events" not in run["results"][0]
    assert c.get(f"/api/runs/{rid}/results/0").json()["events"]
    fix = c.post(f"/api/runs/{rid}/fix").json()
    assert "retry" in fix["new_prompt"]
    cid = c.post(f"/api/runs/{rid}/retest").json()["id"]
    for _ in range(100):
        child = c.get(f"/api/runs/{cid}").json()
        if child["status"] == "done":
            break
        time.sleep(0.1)
    assert child["summary"]["score"] == 100 and child["parent_id"] == rid
    assert c.get(f"/api/runs/{rid}").json()["child_id"] == cid
    assert c.get("/api/runs/nope").status_code == 404


def test_fixer_sees_real_tool_outputs():
    ok = {"kind": "tool", "name": "issue_refund", "args": {}, "result": "{\"status\": \"issued\"}", "fault": None, "is_error": False}
    bad = {"kind": "tool", "name": "get_order", "args": {}, "result": "{}", "fault": "empty", "is_error": True}
    res = [{"scenario": "damaged_refund", "profile": "empty", "mode": "gave_up", "why": "x", "passed": False,
            "answer": "Sorry", "events": [ok, bad]}]
    assert "issue_refund" in fixer.tool_examples(res) and "get_order" not in fixer.tool_examples(res)
    seen = {}

    def chat(m, t):
        seen["user"] = m[1]["content"]
        return {"content": GOOD, "tool_calls": []}

    fixer.suggest_fix(chat, "p", res)
    assert '"status": "issued"' in seen["user"]
