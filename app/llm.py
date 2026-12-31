"""OpenAI-compatible LLM client (LiteLLM proxy) with a client-side rate limiter,
bounded back-off on 429s and a persistent hard budget stop."""
from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from pathlib import Path

from .config import Settings


class BudgetExceeded(Exception):
    pass


class LLMClient:
    def __init__(self, settings: Settings):
        from openai import AsyncOpenAI
        self.s = settings
        self.client = AsyncOpenAI(base_url=settings.llm_base_url or None,
                                  api_key=settings.llm_api_key or "missing", max_retries=0, timeout=180)
        self.usage_path = Path(settings.state_dir) / "usage.json"
        self.usage_path.parent.mkdir(parents=True, exist_ok=True)
        self._window: deque = deque()
        self._lock = asyncio.Lock()

    def usage(self) -> dict:
        try:
            return json.loads(self.usage_path.read_text())
        except Exception:
            return {"total_usd": 0.0, "calls": 0, "by_model": {}}

    def _add(self, model: str, usage, cost: float | None) -> None:
        u = self.usage()
        if cost is None:
            pin = getattr(usage, "prompt_tokens", 0) or 0
            pout = getattr(usage, "completion_tokens", 0) or 0
            cost = pin / 1e6 * self.s.price_in_per_m + pout / 1e6 * self.s.price_out_per_m
        u["total_usd"] = round(u.get("total_usd", 0) + cost, 6)
        u["calls"] = u.get("calls", 0) + 1
        m = u.setdefault("by_model", {}).setdefault(model, {"usd": 0.0, "calls": 0})
        m["usd"] = round(m["usd"] + cost, 6)
        m["calls"] += 1
        self.usage_path.write_text(json.dumps(u, indent=1))

    async def _acquire(self, on_wait) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                while self._window and now - self._window[0] > 60:
                    self._window.popleft()
                if len(self._window) < self.s.llm_rpm:
                    self._window.append(now)
                    return
                wait = 60 - (now - self._window[0]) + 0.2
                on_wait(f"Pacing LLM calls to stay under {self.s.llm_rpm}/min; waiting {wait:.0f}s")
                await asyncio.sleep(wait)

    async def chat(self, messages: list, tools: list, model: str | None = None, on_wait=lambda m: None):
        import openai
        if self.usage().get("total_usd", 0) >= self.s.llm_budget_usd:
            raise BudgetExceeded(f"LLM budget of {self.s.llm_budget_usd} USD reached (see .state/usage.json)")
        model = model or self.s.llm_model
        for attempt in range(4):
            await self._acquire(on_wait)
            try:
                raw = await self.client.chat.completions.with_raw_response.create(
                    model=model, messages=messages, tools=tools, max_tokens=self.s.llm_max_tokens)
                resp = raw.parse()
                h = raw.headers.get("x-litellm-response-cost")
                self._add(model, resp.usage, float(h) if h else None)
                return resp
            except openai.RateLimitError as e:
                if attempt == 3:
                    raise
                ra = e.response.headers.get("retry-after") if e.response is not None else None
                wait = float(ra) if ra and ra.replace(".", "").isdigit() else 20.0 * (attempt + 1)
                on_wait(f"Rate limited by the LLM proxy; backing off {wait:.0f}s (attempt {attempt + 1}/3)")
                await asyncio.sleep(wait)
            except (openai.APIConnectionError, openai.InternalServerError, openai.APITimeoutError):
                if attempt >= 1:
                    raise
                on_wait("LLM proxy error; retrying once in 5s")
                await asyncio.sleep(5)
