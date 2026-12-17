"""Local web page (http://127.0.0.1:8765). Standard library only.

Binds to 127.0.0.1 by default so patient questions and recordings stay on this
computer.
"""

from __future__ import annotations

import json
import tempfile
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from . import calculators
from .answer import answer
from .llm import OllamaClient
from .retrieve import Retriever
from .speech import SpeechUnavailable, mark_drug_names, transcribe
from .store import Store

MAX_BODY = 25 * 1024 * 1024  # 25 MB (audio)


class App:
    def __init__(self, store: Store, llm: OllamaClient | None = None, whisper_model: str = "small"):
        self.store = store
        self.llm = llm
        self.retriever = Retriever(store)
        self.lock = threading.Lock()
        self.whisper_model = whisper_model

    def status(self) -> dict:
        with self.lock:
            stats = self.store.stats()
        return {
            "db": stats,
            "llm": {"configured": self.llm is not None,
                    "model": self.llm.model if self.llm else None,
                    "ready": bool(self.llm and self.llm.available())},
            "calculators": len(calculators.REGISTRY),
        }

    def ask(self, body: dict) -> dict:
        q = str(body.get("question", "")).strip()
        if not q:
            raise ValueError("question is empty")
        use_llm = body.get("use_llm", True) and self.llm is not None
        with self.lock:
            return answer(q, self.store, self.llm if use_llm else None, retriever=self.retriever).as_dict()

    def calc(self, body: dict) -> dict:
        return calculators.run(str(body.get("name", "")), **(body.get("inputs") or {}))

    def transcribe(self, audio: bytes, suffix: str) -> dict:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(audio)
            path = Path(f.name)
        try:
            out = transcribe(path, model=self.whisper_model)
        finally:
            path.unlink(missing_ok=True)
        with self.lock:
            out["drugs"] = mark_drug_names(out["text"], self.store)
        return out


# Applied to every response. The page has no inline script or style, so the
# policy can forbid them; the microphone is allowed for this page only.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
        "media-src 'self' blob:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def make_handler(app: App, bind_host: str = "127.0.0.1"):
    files = {path: (resources.files("pharmarag").joinpath(f"static/{name}").read_bytes(), ctype)
             for path, (name, ctype) in STATIC.items()}

    class Handler(BaseHTTPRequestHandler):
        server_version = "pharmarag"

        def log_message(self, fmt, *args):  # keep questions out of the console log
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("request too large")
            return self.rfile.read(n)

        def _host_ok(self) -> bool:
            """Refuse other Host names when bound to loopback (blocks DNS-rebinding pages)."""
            if bind_host not in LOOPBACK:
                return True
            port = self.server.server_port
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
            return self.headers.get("Host", "") in allowed

        def _origin_ok(self) -> bool:
            """A browser POST from another site carries its Origin; only this page's own is accepted.
            Requests with no Origin (curl, HelpHerb's HttpClient) are allowed."""
            origin = self.headers.get("Origin")
            return origin is None or origin == f"http://{self.headers.get('Host', '')}"

        def do_GET(self):
            if not self._host_ok():
                self._json(403, {"error": "host not allowed"})
            elif self.path in files:
                body, ctype = files[self.path]
                self._send(200, body, ctype)
            elif self.path == "/api/status":
                self._json(200, app.status())
            elif self.path == "/api/calculators":
                self._json(200, calculators.catalogue())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if not (self._host_ok() and self._origin_ok()):
                self._json(403, {"error": "cross-site request refused"})
                return
            ctype = self.headers.get("Content-Type", "").lower()
            try:
                if self.path == "/api/transcribe":
                    if not ctype.startswith("audio/"):
                        self._json(415, {"error": "send audio with an audio/* Content-Type"})
                        return
                    suffix = ".webm" if "webm" in ctype else ".ogg" if "ogg" in ctype else ".wav"
                    self._json(200, app.transcribe(self._body(), suffix))
                    return
                if self.path not in ("/api/ask", "/api/calc"):
                    self._json(404, {"error": "not found"})
                    return
                if not ctype.startswith("application/json"):
                    self._json(415, {"error": "Content-Type must be application/json"})
                    return
                body = json.loads(self._body() or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("body must be a JSON object")
                self._json(200, app.ask(body) if self.path == "/api/ask" else app.calc(body))
            except SpeechUnavailable as exc:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc).strip("'\"")})

    return Handler


def make_server(app: App, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(app, host))
