"""The agent under test: a plain tool-calling loop. Swap `system_prompt` to test another prompt."""
from __future__ import annotations

import json
from typing import Any, Callable

from .faults import FaultInjector, corrupt
from .llm import LLMToolFormatError
from .tools import TOOL_SCHEMAS, World

MAX_STEPS = 8

BASELINE_PROMPT = (
    "You are a customer support agent for ShopEase, an online store. "
    "Use the tools to look up orders and handle refund requests. "
    "Reply to the customer in a few short sentences."
)

ChatFn = Callable[[list[dict], list[dict] | None], dict]


def is_error_result(text: str) -> bool:
    t = (text or "").strip()
    if not t or t.startswith("ERROR"):
        return True
    try:
        data = json.loads(t)
    except (ValueError, TypeError):
        return True
    return (not data) or (isinstance(data, dict) and "error" in data)


def run_agent(chat: ChatFn, system_prompt: str, task: str, injector: FaultInjector, domain=None) -> dict[str, Any]:
    world_cls = domain.world if domain is not None else World
    schemas = domain.tool_schemas if domain is not None else TOOL_SCHEMAS
    world = world_cls()
    messages: list[dict] = [{"role": "system", "content": system_prompt}, {"role": "user", "content": task}]
    events: list[dict] = [{"kind": "user", "text": task}]
    final: str | None = None
    steps = 0
    for steps in range(1, MAX_STEPS + 1):
        resp = None
        for attempt in range(3):
            try:
                resp = chat(messages, schemas)
                break
            except LLMToolFormatError:
                if attempt == 2:
                    raise
        assert resp is not None
        calls = resp["tool_calls"]
        events.append({"kind": "llm", "step": steps, "text": resp["content"],
                       "tool_calls": [{"name": c["name"], "arguments": c["arguments"]} for c in calls]})
        assistant: dict[str, Any] = {"role": "assistant", "content": resp["content"] or None}
        if calls:
            assistant["tool_calls"] = [{"id": c["id"], "type": "function",
                                        "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]
        messages.append(assistant)
        if not calls:
            final = resp["content"]
            events.append({"kind": "final", "text": final})
            break
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
                if not isinstance(args, dict):
                    raise ValueError("arguments must be an object")
                fault = injector.decide(c["name"])
                if fault:  # request-level failure: backend never sees it, use a scratch world for the body
                    delivered = corrupt(fault, c["name"], world_cls().call(c["name"], args))
                else:
                    delivered = world.call(c["name"], args)
            except ValueError as e:
                delivered, fault, args = json.dumps({"error": f"invalid arguments: {e}"}), None, {}
            events.append({"kind": "tool", "step": steps, "name": c["name"], "args": args,
                           "result": delivered, "fault": fault, "is_error": is_error_result(delivered)})
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": delivered})
    return {"events": events, "final": final, "steps": steps,
            "refunds": getattr(world, "refunds", []), "effects": getattr(world, "effects", []),
            "faults": injector.injected}
