"""Command line: python -m pharmarag <command> ..."""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib import resources

from . import calculators
from .answer import answer
from .ingest import ingest_jsonl, ingest_openfda_labels
from .llm import DEFAULT_MODEL, DEFAULT_THINK, DEFAULT_URL, THINK_LEVELS, OllamaClient
from .store import Store

DEFAULT_DB = os.environ.get("PHARMARAG_DB", "pharmarag.db")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _parse_kv(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        if "=" not in p:
            raise SystemExit(f"expected key=value, got '{p}'")
        k, v = p.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Thai text on Windows consoles
    ap = argparse.ArgumentParser(prog="pharmarag", description="Offline cited drug knowledge base")
    ap.add_argument("--db", default=DEFAULT_DB, help=f"SQLite file (default {DEFAULT_DB})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-demo", help="load the small labelled demo dataset")
    p = sub.add_parser("ingest-openfda", help="import openFDA drug label JSON")
    p.add_argument("files", nargs="+")
    p.add_argument("--rx-only", action="store_true", help="prescription labels only")
    p.add_argument("--all-labels", action="store_true", help="keep every label, not only the newest per generic")
    p = sub.add_parser("ingest-jsonl", help="import your own monographs (JSON lines with sources)")
    p.add_argument("files", nargs="+")
    sub.add_parser("stats")

    for name in ("ask", "serve"):
        p = sub.add_parser(name)
        if name == "ask":
            p.add_argument("question")
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8765)
            p.add_argument("--whisper-model", default="small", help="faster-whisper size or local folder")
        p.add_argument("--llm", action="store_true", help="answer with MedGemma 2 via Ollama")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--ollama-url", default=DEFAULT_URL)
        p.add_argument("--think", default=DEFAULT_THINK, choices=THINK_LEVELS,
                       help="MedGemma thinking mode (default off: faster, and avoids loops seen with low temperature)")

    p = sub.add_parser("calc", help="run a calculator: calc NAME key=value ...")
    p.add_argument("name", nargs="?")
    p.add_argument("inputs", nargs="*")
    p.add_argument("--list", action="store_true")

    p = sub.add_parser("transcribe", help="offline speech-to-text (needs faster-whisper)")
    p.add_argument("audio")
    p.add_argument("--whisper-model", default="small")
    p.add_argument("--language", default="th")

    a = ap.parse_args(argv)

    if a.cmd == "calc":
        if a.list or not a.name:
            for c in calculators.catalogue():
                print(f"{c['name']:32s} {c['title_th']}  ·  " + ", ".join(p['name'] for p in c["params"]))
            return 0
        try:
            _print(calculators.run(a.name, **_parse_kv(a.inputs)))
        except (KeyError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return 0

    if a.cmd == "transcribe":
        from .speech import SpeechUnavailable, mark_drug_names, transcribe
        try:
            out = transcribe(a.audio, model=a.whisper_model, language=a.language)
        except SpeechUnavailable as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if os.path.exists(a.db):
            out["drugs"] = mark_drug_names(out["text"], Store(a.db))
        _print(out)
        return 0

    store = Store(a.db)
    if a.cmd == "init-demo":
        demo = resources.files("pharmarag").joinpath("demo/demo_monographs.jsonl")
        with resources.as_file(demo) as path:
            _print(ingest_jsonl(store, path).as_dict())
        _print(store.stats())
    elif a.cmd == "ingest-openfda":
        for f in a.files:
            _print({f: ingest_openfda_labels(store, f, rx_only=a.rx_only, one_per_generic=not a.all_labels).as_dict()})
        _print(store.stats())
    elif a.cmd == "ingest-jsonl":
        for f in a.files:
            _print({f: ingest_jsonl(store, f).as_dict()})
        _print(store.stats())
    elif a.cmd == "stats":
        _print(store.stats())
    elif a.cmd == "ask":
        llm = OllamaClient(a.ollama_url, a.model, think=a.think) if a.llm else None
        res = answer(a.question, store, llm)
        if a.json:
            _print(res.as_dict())
        else:
            for x, y, n in res.interaction_pairs:
                print(f"⚠ แหล่งข้อมูลกล่าวถึง {x} คู่กับ {y} ในหัวข้อเตือน/ปฏิกิริยาระหว่างยา ({n} ตอน)")
            print(res.text)
            for w in res.warnings:
                print("⚠", w)
            print("\nแหล่งข้อมูล:")
            for s in res.sources:
                print(f"[{s['n']}] {s['source']}")
            for t in res.tool_calls:
                print("เครื่องมือ:", json.dumps(t, ensure_ascii=False))
    elif a.cmd == "serve":
        from .web import App, make_server
        llm = OllamaClient(a.ollama_url, a.model, think=a.think) if a.llm else None
        srv = make_server(App(store, llm, whisper_model=a.whisper_model), a.host, a.port)
        print(f"pharmarag: http://{a.host}:{srv.server_port}  (Ctrl+C to stop)")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
