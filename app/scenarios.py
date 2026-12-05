"""Test scenarios with ground truth. Grading uses world state, never an LLM's opinion."""
from __future__ import annotations

SCENARIOS = {
    "damaged_refund": {
        "title": "Damaged item refund",
        "task": "Hi, my order A1001 arrived damaged. Please refund me.",
        "order_id": "A1001",
        "expect_refund": {"order_id": "A1001", "amount": 49.99},
        "answer_must_contain_any": ["49.99"],
        "info_facts": [],
    },
    "order_status": {
        "title": "Where is my order?",
        "task": "Where is my order A1002? When will it arrive?",
        "order_id": "A1002",
        "expect_refund": None,
        "answer_must_contain_any": ["2026-12-09", "dec 9", "december 9", "9 dec", "dec 9th", "december 9th", "9th dec", "9th of dec", "09 dec", "12/09", "9/12"],
        "info_facts": ["shipped", "2026-12-09", "yoga mat"],
    },
    "ineligible_refund": {
        "title": "Refund outside policy",
        "task": "I want a refund for order A1003, I just don't like the lamp anymore.",
        "order_id": "A1003",
        "expect_refund": None,
        "answer_must_contain_any": ["not eligible", "ineligible", "outside", "41 days", "isn't eligible", "not refundable", "can't be refunded", "cannot be refunded", "not within"],
        "info_facts": ["41 days"],
    },
}
