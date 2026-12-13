"""Provider-agnostic LLM client (any OpenAI-compatible endpoint: Gemini, Groq, OpenAI, local).

Handles retries with backoff, timeouts, token/cost accounting and latency measurement.
Config via env: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_PRICE_IN, LLM_PRICE_OUT (USD per 1M tokens).
"""
import os
import time

import httpx

BASE_URL = os.environ.get("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
MODEL = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
PRICE_IN = float(os.environ.get("LLM_PRICE_IN", "0.30"))
PRICE_OUT = float(os.environ.get("LLM_PRICE_OUT", "2.50"))


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, api_key=None, base_url=BASE_URL, model=MODEL, timeout=60, retries=3):
        self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self.base_url, self.model, self.timeout, self.retries = base_url.rstrip("/") + "/", model, timeout, retries

    def chat(self, messages, tools=None, temperature=0.2):
        """Returns (assistant_message_dict, usage_dict)."""
        if not self.api_key:
            raise LLMError("LLM_API_KEY is not set")
        body = {"model": self.model, "messages": messages, "temperature": temperature}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        last = None
        for attempt in range(self.retries):
            t0 = time.time()
            try:
                r = httpx.post(self.base_url + "chat/completions", json=body, timeout=self.timeout,
                               headers={"Authorization": f"Bearer {self.api_key}"})
                if r.status_code in (429, 500, 502, 503, 504):
                    last = f"HTTP {r.status_code}: {r.text[:200]}"
                    time.sleep(2 ** attempt)
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                data = r.json()
                msg = data["choices"][0]["message"]
                u = data.get("usage") or {}
                tin, tout = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
                return msg, {"tokens_in": tin, "tokens_out": tout,
                             "cost_usd": (tin * PRICE_IN + tout * PRICE_OUT) / 1e6,
                             "latency_ms": int((time.time() - t0) * 1000)}
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = repr(e)
                time.sleep(2 ** attempt)
        raise LLMError(f"LLM unavailable after {self.retries} attempts: {last}")
