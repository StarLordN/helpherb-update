"""Offline speech-to-text for counselling notes (Thai and English).

Uses faster-whisper (https://github.com/SYSTRAN/faster-whisper), a local
re-implementation of OpenAI Whisper. The model files are downloaded once
(e.g. on a machine with internet) and then loaded from a folder, so
transcription itself runs offline. Audio never leaves the computer.

    pip install "pharmarag[speech]"
    pharmarag transcribe visit.wav --model-dir /path/to/whisper-small

Note: Whisper can mishear drug names. Transcripts are a draft for the
pharmacist to correct, and drug names found in them are checked against the
drug database (see ``mark_drug_names``).
"""

from __future__ import annotations

from pathlib import Path

from .matcher import AliasMatcher
from .store import Store


class SpeechUnavailable(RuntimeError):
    pass


def transcribe(audio: str | Path, model: str = "small", language: str | None = "th",
               device: str = "cpu", compute_type: str = "int8") -> dict:
    """``model`` is a size name ("small", "medium", "large-v3") or a local folder."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:
        raise SpeechUnavailable(
            "faster-whisper is not installed. Install it with: pip install \"pharmarag[speech]\""
        ) from exc
    audio = Path(audio)
    if not audio.exists():
        raise FileNotFoundError(audio)
    wm = WhisperModel(model, device=device, compute_type=compute_type)
    segments, info = wm.transcribe(str(audio), language=language, vad_filter=True)
    segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]
    return {"language": info.language, "text": " ".join(s["text"] for s in segs), "segments": segs}


def mark_drug_names(text: str, store: Store) -> list[dict]:
    """Drug names recognised in a transcript, so the pharmacist can confirm them."""
    found = AliasMatcher(store.aliases()).find(text)
    out = []
    for eid, spans in found.items():
        for s, e in spans:
            out.append({"drug": store.entity_name(eid), "heard": text[s:e], "start": s, "end": e})
    return sorted(out, key=lambda d: d["start"])
