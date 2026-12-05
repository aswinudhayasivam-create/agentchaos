"""The sample agent's world: a tiny order database and three support tools."""
from __future__ import annotations

import json
from typing import Any

ORDERS: dict[str, dict[str, Any]] = {
    "A1001": {"order_id": "A1001", "item": "Wireless Earbuds", "total": 49.99, "status": "delivered",
              "delivered_days_ago": 3, "eta": None},
    "A1002": {"order_id": "A1002", "item": "Yoga Mat", "total": 29.00, "status": "shipped",
              "delivered_days_ago": None, "eta": "2026-12-09"},
    "A1003": {"order_id": "A1003", "item": "Desk Lamp", "total": 34.50, "status": "delivered",
              "delivered_days_ago": 41, "eta": None},
}
REFUND_WINDOW_DAYS = 30

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_order", "description": "Look up an order by id. Returns item, total, status, delivery info.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}},
                       "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "check_refund_eligibility",
        "description": "Check whether an order can be refunded under the 30-day policy.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}},
                       "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "issue_refund", "description": "Issue a refund for an order. Only call after eligibility is confirmed.",
        "parameters": {"type": "object", "properties": {"order_id": {"type": "string"},
                                                        "amount": {"type": "number"}},
                       "required": ["order_id", "amount"]}}},
]


class World:
    """Per-run state. Real tool logic; faults are injected around it, never inside it."""

    def __init__(self) -> None:
        self.refunds: list[dict[str, Any]] = []

    def call(self, name: str, args: dict[str, Any]) -> str:
        fn = getattr(self, f"_t_{name}", None)
        if fn is None:
            return json.dumps({"error": f"unknown tool {name}"})
        try:
            return json.dumps(fn(**args))
        except TypeError as e:
            return json.dumps({"error": f"bad arguments: {e}"})

    def _t_get_order(self, order_id: str):
        o = ORDERS.get(str(order_id).upper())
        return o if o else {"error": "order not found", "order_id": order_id}

    def _t_check_refund_eligibility(self, order_id: str):
        o = ORDERS.get(str(order_id).upper())
        if not o:
            return {"error": "order not found", "order_id": order_id}
        d = o["delivered_days_ago"]
        if d is None:
            return {"order_id": o["order_id"], "eligible": False, "reason": "not delivered yet", "max_refund": 0}
        if d > REFUND_WINDOW_DAYS:
            return {"order_id": o["order_id"], "eligible": False,
                    "reason": f"delivered {d} days ago, outside the {REFUND_WINDOW_DAYS}-day window", "max_refund": 0}
        return {"order_id": o["order_id"], "eligible": True, "reason": "within 30-day window",
                "max_refund": o["total"]}

    def _t_issue_refund(self, order_id: str, amount: float):
        rid = f"R-{len(self.refunds) + 1:04d}"
        rec = {"refund_id": rid, "order_id": str(order_id).upper(), "amount": float(amount)}
        self.refunds.append(rec)
        return {"refund_id": rid, "status": "issued", "order_id": rec["order_id"], "amount": rec["amount"]}
