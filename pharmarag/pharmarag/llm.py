"""Client for a local Ollama server (runs MedGemma 2 offline).

Ollama's chat API with tools is documented at
https://github.com/ollama/ollama/blob/main/docs/api.md. Calls go straight to
the local server and never through an HTTP proxy, so patient questions stay on
the machine.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

DEFAULT_MODEL = os.environ.get("PHARMARAG_MODEL", "medgemma2:e4b-q4_K_M")
DEFAULT_URL = os.environ.get("PHARMARAG_OLLAMA_URL", "http://127.0.0.1:11434")


class LLMError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url: str = DEFAULT_URL, model: str = DEFAULT_MODEL, timeout: float = 600,
                 options: dict | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        # low temperature: we want the model to restate sources, not be creative
        self.options = {"temperature": 0.1, "num_ctx": 8192, **(options or {})}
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
            raise LLMError(f"Ollama returned HTTP {exc.code}: {exc.read()[:300]!r}") from exc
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
        payload = {"model": self.model, "messages": messages, "stream": False, "options": self.options}
        if tools:
            payload["tools"] = tools
        data = self._post("/api/chat", payload)
        if "message" not in data:
            raise LLMError(f"unexpected Ollama response: {str(data)[:300]}")
        return data["message"]
