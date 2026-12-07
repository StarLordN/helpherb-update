import json
import threading
import urllib.error
import urllib.request

import pytest

from pharmarag.speech import SpeechUnavailable, mark_drug_names, transcribe
from pharmarag.web import App, make_server

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@pytest.fixture()
def server(demo_store):
    srv = make_server(App(demo_store), port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def call(url, body=None, ctype="application/json"):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype})
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_page_and_status(server):
    code, body = call(server + "/")
    assert code == 200 and "PharmaRAG" in body.decode()
    code, body = call(server + "/api/status")
    s = json.loads(body)
    assert s["db"]["drugs"] == 8 and s["llm"]["configured"] is False and s["calculators"] >= 25


def test_ask_and_calc_endpoints(server):
    code, body = call(server + "/api/ask", {"question": "simvastatin กับ clarithromycin"})
    a = json.loads(body)
    assert code == 200 and a["mode"] == "extractive" and a["interaction_pairs"]
    code, body = call(server + "/api/calc", {"name": "bmi", "inputs": {"weight_kg": "70", "height_cm": "175"}})
    assert code == 200 and json.loads(body)["value"] == 22.9
    code, body = call(server + "/api/calc", {"name": "bmi", "inputs": {"weight_kg": "abc", "height_cm": "175"}})
    assert code == 400 and "number" in json.loads(body)["error"]
    code, _ = call(server + "/api/ask", {"question": "  "})
    assert code == 400
    code, body = call(server + "/api/calculators")
    assert any(c["name"] == "meld" for c in json.loads(body))


def test_transcribe_endpoint_reports_missing_engine(server, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_whisper(name, *a, **k):
        if name == "faster_whisper":
            raise ImportError(name)
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_whisper)
    code, body = call(server + "/api/transcribe", b"RIFF....", ctype="audio/wav")
    assert code == 503 and "faster-whisper" in json.loads(body)["error"]


def test_transcribe_missing_file_or_engine(tmp_path):
    with pytest.raises((SpeechUnavailable, FileNotFoundError)):
        transcribe(tmp_path / "none.wav")


def test_drug_names_marked_in_transcript(demo_store):
    marks = mark_drug_names("คนไข้กินวาร์ฟารินอยู่ อยากซื้อ advil กับฟ้าทะลายโจร", demo_store)
    assert [m["drug"] for m in marks] == ["Warfarin", "Ibuprofen", "ฟ้าทะลายโจร"]
