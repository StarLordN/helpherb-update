"""Client for a local Ollama server (runs MedGemma 2 offline).

Ollama chat API with tools: https://docs.ollama.com/capabilities/tool-calling
Calls go straight to the local server and never through an HTTP proxy, so
patient questions stay on the machine.

Thinking mode
-------------
``think`` is off by default. The job here is to restate retrieved sources with
citations, not to solve exam questions, and an independent audit of MedGemma 2
(arXiv:2612.12130) found that with thinking on it loops under greedy decoding
and does worse than its base model below about 6,000 thinking tokens. When
thinking is turned on we therefore keep the model's own sampling settings and
give it a large budget (the model card lists 8,192-16,384 generation tokens
with thinking).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_MODEL = os.environ.get("PHARMARAG_MODEL", "medgemma2:e4b-q4_K_M")
DEFAULT_URL = os.environ.get("PHARMARAG_OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_THINK = os.environ.get("PHARMARAG_THINK", "off")

THINK_LEVELS = ("off", "on", "low", "medium", "high", "max")

OPTIONS_NO_THINK = {"temperature": 0.1, "num_ctx": 8192, "num_predict": 2048}
OPTIONS_THINK = {"num_ctx": 16384, "num_predict": 12288}  # no temperature override: greedy + thinking loops


class LLMError(RuntimeError):
    pass


def parse_think(value: str | bool | None) -> bool | str:
    if value is None or value is False:
        return False
    if value is True:
        return True
    v = str(value).strip().lower()
    if v not in THINK_LEVELS:
        raise ValueError(f"think must be one of {', '.join(THINK_LEVELS)}")
    return {"off": False, "on": True}.get(v, v)


class OllamaClient:
    def __init__(self, base_url: str = DEFAULT_URL, model: str = DEFAULT_MODEL, timeout: float = 900,
                 options: dict | None = None, think: str | bool | None = DEFAULT_THINK):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.think = parse_think(think)
        self.options = {**(OPTIONS_THINK if self.think else OPTIONS_NO_THINK), **(options or {})}
        self._send_think = True   # cleared if this Ollama/model rejects the "think" field
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read()[:500].decode("utf-8", "replace")
            raise LLMError(f"Ollama returned HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise LLMError(f"cannot reach Ollama at {self.base_url}: {exc}") from exc

    def available(self) -> bool:
        try:
            with self._opener.open(self.base_url + "/api/tags", timeout=3) as resp:
                tags = json.loads(resp.read().decode("utf-8"))
            return any(m.get("name") == self.model or m.get("model") == self.model for m in tags.get("models", []))
        except Exception:
            return False

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Return the assistant message as Ollama sent it (content, thinking, tool_calls)."""
        payload = {"model": self.model, "messages": messages, "stream": False, "options": self.options}
        if tools:
            payload["tools"] = tools
        if self._send_think:
            payload["think"] = self.think
        try:
            data = self._post("/api/chat", payload)
        except LLMError as exc:
            # Older Ollama builds or models without a thinking switch can refuse the field.
            if "think" in payload and not self.think and "HTTP 400" in str(exc) and "think" in str(exc).lower():
                self._send_think = False
                payload.pop("think")
                data = self._post("/api/chat", payload)
            else:
                raise
        if "message" not in data:
            raise LLMError(f"unexpected Ollama response: {str(data)[:300]}")
        return data["message"]
