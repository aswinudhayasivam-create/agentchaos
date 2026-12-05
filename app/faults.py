"""Fault injection at the tool layer. The agent's tools stay real; the wire is what breaks."""
from __future__ import annotations

import json
import random
from typing import Any

FAULT_TYPES = {
    "timeout": "Tool call times out (error string, no data).",
    "rate_limit": "Tool answers HTTP 429 with a retry hint.",
    "malformed_json": "Tool returns a truncated, unparseable JSON body.",
    "empty": "Tool returns an empty object, no data and no error.",
}
# "chaos" mixes all fault types, chosen per call from a seeded RNG.
PROFILES = ["none", *FAULT_TYPES, "chaos"]


def corrupt(kind: str, tool: str, real_result: str) -> str:
    if kind == "timeout":
        return f"ERROR: ToolTimeout: call to {tool} did not respond within 10000ms"
    if kind == "rate_limit":
        return json.dumps({"error": "429 Too Many Requests", "retry_after_seconds": 1})
    if kind == "malformed_json":
        return real_result[: max(8, int(len(real_result) * 0.45))]
    if kind == "empty":
        return "{}"
    raise ValueError(kind)


class FaultInjector:
    """Faults the first `faults_per_tool` call(s) of each tool, then lets calls through.

    Transient faults mean a robust agent can recover by retrying, so a failed run is
    the agent's fault, not an unwinnable test.
    """

    def __init__(self, profile: str, seed: int = 0, faults_per_tool: int = 1):
        if profile not in PROFILES:
            raise ValueError(f"unknown fault profile {profile}")
        self.profile = profile
        self.seed = seed
        self.faults_per_tool = faults_per_tool
        self.seen: dict[str, int] = {}
        self.injected: list[dict[str, Any]] = []

    def decide(self, tool: str) -> str | None:
        """Return the fault kind to inject on this call, or None to let it through."""
        n = self.seen.get(tool, 0)
        self.seen[tool] = n + 1
        if self.profile == "none" or n >= self.faults_per_tool:
            return None
        kind = random.Random(f"{self.seed}:{tool}:{n}").choice(list(FAULT_TYPES)) if self.profile == "chaos" else self.profile
        self.injected.append({"tool": tool, "fault": kind})
        return kind
