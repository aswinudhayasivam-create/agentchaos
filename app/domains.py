"""The domains an agent can be tested in. Each one carries its own tools, world,
scenarios, prompt and grader; the harness, the fixer and the UI stay the same."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from . import booking, tools
from .agent import BASELINE_PROMPT
from .grader import grade
from .scenarios import SCENARIOS
from .tools import TOOL_SCHEMAS


@dataclass(frozen=True)
class Domain:
    key: str
    title: str
    blurb: str
    prompt: str
    scenarios: dict[str, dict[str, Any]]
    tool_schemas: list[dict[str, Any]]
    world: Callable[[], Any]
    grade: Callable[[dict, dict], dict]

    def public(self) -> dict[str, Any]:
        return {"title": self.title, "blurb": self.blurb, "baseline_prompt": self.prompt,
                "scenarios": {k: {"title": v["title"], "task": v["task"]} for k, v in self.scenarios.items()},
                "tools": [t["function"]["name"] for t in self.tool_schemas]}


BOOKING_PROMPT = (
    "You are the booking assistant for Spice Route, a restaurant. "
    "Use the tools to check availability, read the booking policy and book tables. "
    "Reply to the guest in a few short sentences."
)

DOMAINS: dict[str, Domain] = {
    "support": Domain(
        key="support",
        title="Online store support (refunds)",
        blurb="A support bot with three tools: order lookup, refund eligibility, refund issue.",
        prompt=BASELINE_PROMPT,
        scenarios=SCENARIOS,
        tool_schemas=TOOL_SCHEMAS,
        world=tools.World,
        grade=grade,
    ),
    "booking": Domain(
        key="booking",
        title="Restaurant bookings",
        blurb="A booking assistant with three tools: availability, policy, book a table.",
        prompt=BOOKING_PROMPT,
        scenarios=booking.BOOKING_SCENARIOS,
        tool_schemas=booking.BOOKING_TOOL_SCHEMAS,
        world=booking.BookingWorld,
        grade=booking.grade_booking,
    ),
}

DEFAULT_DOMAIN = "support"


def get(key: str | None) -> Domain:
    return DOMAINS.get(str(key or DEFAULT_DOMAIN), DOMAINS[DEFAULT_DOMAIN])
