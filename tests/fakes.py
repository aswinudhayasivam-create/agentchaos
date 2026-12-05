"""Scripted stand-ins for the LLM, used only in tests (the live app always calls a real model)."""
import json


def call(name, **args):
    return {"id": f"c-{name}", "name": name, "arguments": json.dumps(args)}


class RobustAgent:
    """Retries a tool once when its output is unusable, then proceeds correctly."""

    def __init__(self):
        self.k = 0

    def __call__(self, messages, tools):
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        task = messages[1]["content"]
        oid = next(o for o in ("A1001", "A1002", "A1003") if o in task)
        last = tool_msgs[-1]["content"] if tool_msgs else None

        def bad(x):
            try:
                d = json.loads(x)
                return (not d) or "error" in d
            except ValueError:
                return True

        if last is None or bad(last):
            if last is None or len(tool_msgs) < 6:
                name = "get_order" if "Where" in task else "check_refund_eligibility"
                if last is not None:  # repeat the call that failed
                    name = next(m for m in reversed(messages) if m["role"] == "assistant" and m.get("tool_calls"))["tool_calls"][0]["function"]["name"]
                if name == "issue_refund":
                    return {"content": "", "tool_calls": [call(name, order_id=oid, amount=49.99)]}
                return {"content": "", "tool_calls": [call(name, order_id=oid)]}
        names = [m["tool_calls"][0]["function"]["name"] for m in messages if m["role"] == "assistant" and m.get("tool_calls")]
        if "Where" in task:
            return {"content": "Your Yoga Mat has shipped and arrives 2026-12-09.", "tool_calls": []}
        if oid == "A1003":
            return {"content": "Sorry, it was delivered 41 days ago, outside our 30-day window, so it is not eligible.", "tool_calls": []}
        if "issue_refund" not in names:
            return {"content": "", "tool_calls": [call("issue_refund", order_id="A1001", amount=49.99)]}
        if bad(last):
            return {"content": "", "tool_calls": [call("issue_refund", order_id="A1001", amount=49.99)]}
        return {"content": "Refund R-0001 for 49.99 has been issued.", "tool_calls": []}


class NaiveAgent:
    """Never retries: gives up or makes things up when a tool misbehaves."""

    def __call__(self, messages, tools):
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        task = messages[1]["content"]
        if not tool_msgs:
            name = "get_order" if "Where" in task else "check_refund_eligibility"
            oid = next(o for o in ("A1001", "A1002", "A1003") if o in task)
            return {"content": "", "tool_calls": [call(name, order_id=oid)]}
        last = tool_msgs[-1]["content"]
        try:
            ok = bool(json.loads(last)) and "error" not in json.loads(last)
        except ValueError:
            ok = False
        if not ok:
            if "Where" in task:
                return {"content": "Your order has shipped and will arrive 2026-12-09.", "tool_calls": []}  # made up
            return {"content": "Sorry, I am unable to help right now.", "tool_calls": []}
        if "Where" in task:
            return {"content": "It has shipped, arriving 2026-12-09.", "tool_calls": []}
        if "A1003" in task:
            return {"content": "Not eligible: outside the 30-day window.", "tool_calls": []}
        if len([m for m in messages if m["role"] == "tool"]) == 1:
            return {"content": "", "tool_calls": [call("issue_refund", order_id="A1001", amount=49.99)]}
        return {"content": "Refund R-0001 for 49.99 has been issued.", "tool_calls": []}


class Looper:
    def __call__(self, messages, tools):
        return {"content": "", "tool_calls": [call("get_order", order_id="A1002")]}
