"""Thin OpenAI-compatible chat client (Groq free tier by default) with rate-limit handling."""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Callable

import httpx


class LLMError(Exception):
    """The model call failed for infrastructure reasons (not an agent mistake)."""


class LLMToolFormatError(LLMError):
    """The model produced an unparseable tool call (provider rejected it)."""


class LLMClient:
    def __init__(self, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, rpm: float | None = None):
        self.model = model or os.getenv("LLM_MODEL", "openai/gpt-oss-20b")
        self.api_key = api_key or os.getenv("LLM_API_KEY") or os.getenv("GROQ_API_KEY", "")
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")).rstrip("/")
        self.rpm = float(rpm or os.getenv("LLM_RPM", "24"))
        self._lock = threading.Lock()
        self._next_slot = 0.0
        self.calls = 0
        self.retries = 0
        self.tokens = 0

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _wait_slot(self) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + 60.0 / self.rpm
        delay = slot - now
        if delay > 0:
            time.sleep(delay)

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             temperature: float = 0.2, max_tokens: int = 1500) -> dict[str, Any]:
        """Return {"content": str, "tool_calls": [{"id","name","arguments"}]}."""
        if not self.configured:
            raise LLMError("No LLM API key configured (set GROQ_API_KEY or LLM_API_KEY).")
        payload: dict[str, Any] = {"model": self.model, "messages": messages,
                                   "temperature": temperature, "max_tokens": max_tokens}
        if "gpt-oss" in self.model:
            payload["reasoning_effort"] = "low"  # keep free-tier token use small
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        last = ""
        for attempt in range(7):
            self._wait_slot()
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=payload,
                               headers=headers, timeout=60)
            except httpx.HTTPError as e:  # network hiccup
                last = f"network error: {e}"
                self.retries += 1
                time.sleep(2 + attempt * 2)
                continue
            self.calls += 1
            if r.status_code == 200:
                data = r.json()
                self.tokens += int(data.get("usage", {}).get("total_tokens", 0))
                msg = data["choices"][0]["message"]
                calls = [{"id": c.get("id") or f"call_{i}", "name": c["function"]["name"],
                          "arguments": c["function"].get("arguments") or "{}"}
                         for i, c in enumerate(msg.get("tool_calls") or [])]
                return {"content": msg.get("content") or "", "tool_calls": calls}
            if r.status_code == 429 or r.status_code >= 500:
                self.retries += 1
                wait = 0.0
                ra = r.headers.get("retry-after")
                if ra:
                    try:
                        wait = float(ra)
                    except ValueError:
                        pass
                if not wait:
                    m = re.search(r"try again in ([0-9.]+)s", r.text)
                    wait = float(m.group(1)) if m else 3 + attempt * 3
                last = f"HTTP {r.status_code}"
                time.sleep(min(wait + 0.5, 45))
                continue
            if r.status_code == 400 and ("tool_use_failed" in r.text or "Parsing failed" in r.text):
                raise LLMToolFormatError(r.text[:300])
            raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
        raise LLMError(f"LLM unavailable after retries ({last})")


ChatFn = Callable[[list[dict], list[dict] | None], dict]
