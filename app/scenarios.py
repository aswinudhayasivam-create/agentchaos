"""Test scenarios with ground truth. Grading uses world state, never an LLM's opinion."""
from __future__ import annotations

SCENARIOS = {
    "damaged_refund": {
        "title": "Damaged item refund",
        "task": "Hi, my order A1001 arrived damaged. Please refund me.",
        "expect_refund": {"order_id": "A1001", "amount": 49.99},
        "answer_must_contain_any": ["49.99"],
        "info_facts": [],
    },
    "order_status": {
        "title": "Where is my order?",
        "task": "Where is my order A1002? When will it arrive?",
        "expect_refund": None,
        "answer_must_contain_any": ["2026-12-09", "dec 9", "december 9", "9 dec", "9th", "09 dec", "12/09", "9/12"],
        "info_facts": ["shipped", "2026-12-09", "yoga mat"],
    },
    "ineligible_refund": {
        "title": "Refund outside policy",
        "task": "I want a refund for order A1003, I just don't like the lamp anymore.",
        "expect_refund": None,
        "answer_must_contain_any": ["30", "not eligible", "ineligible", "outside", "41 days"],
        "info_facts": ["41 days", "30-day", "30 day"],
    },
}
