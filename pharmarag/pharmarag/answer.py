"""Question -> cited answer.

Two modes:
* ``llm``: MedGemma 2 (through Ollama) writes the answer from the retrieved
  passages and calls the calculators as tools. The answer is then checked:
  citation numbers must point at passages that were actually given.
* ``extractive``: no model needed. The retrieved passages are shown as they
  are, with their sources. This always works, even on a weak PC.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from . import calculators
from .llm import LLMError, OllamaClient
from .retrieve import Retrieval, Retriever
from .store import Source, Store

NOT_FOUND = "ไม่พบข้อมูลในฐานข้อมูล"

SYSTEM_PROMPT = f"""คุณคือผู้ช่วยค้นข้อมูลยาสำหรับเภสัชกร ทำงานแบบออฟไลน์
กฎที่ต้องทำตามทุกครั้ง:
1. ตอบจาก "ข้อมูลอ้างอิง" ที่ให้มาเท่านั้น ห้ามเติมความรู้อื่นที่ไม่มีในข้อมูลอ้างอิง
2. ทุกข้อความที่เป็นข้อเท็จจริงต้องตามด้วยเลขอ้างอิงในวงเล็บเหลี่ยม เช่น [1] หรือ [2][3]
3. ถ้าข้อมูลอ้างอิงไม่พอจะตอบ ให้ขึ้นต้นด้วย "{NOT_FOUND}" แล้วบอกว่าขาดข้อมูลอะไร
4. ตัวเลขที่ต้องคำนวณ (CrCl, eGFR, BSA, ขนาดยาตามน้ำหนัก ฯลฯ) ต้องเรียกเครื่องมือคำนวณ ห้ามคิดเลขเอง
   และให้ระบุชื่อเครื่องมือที่ใช้
5. ตอบภาษาไทย กระชับ ชื่อยาใช้ตามต้นฉบับ
6. คำตอบเป็นข้อมูลประกอบการตัดสินใจของเภสัชกร ไม่ใช่การวินิจฉัยหรือสั่งการรักษา"""

MAX_TOOL_ROUNDS = 4


@dataclass
class Answer:
    question: str
    mode: str                      # 'llm' | 'extractive' | 'not_found'
    text: str
    sources: list[dict]
    entities: list[str]
    interaction_pairs: list[tuple[str, str, int]]
    tool_calls: list[dict] = field(default_factory=list)
    grounded: bool = True
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _source_view(n: int, hit) -> dict:
    c = hit.chunk
    src = Source(c["title"], c["url"], c["citation"], c["version"], c["license"])
    return {
        "n": n, "drug": c["drug"], "section": c["section"], "text": c["text"],
        "source": src.label(), "url": c["url"], "reason": hit.reason,
    }


def _context(sources: list[dict]) -> str:
    if not sources:
        return "(ไม่พบข้อมูลอ้างอิงที่เกี่ยวข้องในฐานข้อมูล)"
    return "\n\n".join(
        f"[{s['n']}] ยา: {s['drug'] or '-'} | หัวข้อ: {s['section']} | แหล่ง: {s['source']}\n{s['text']}"
        for s in sources
    )


def check_grounding(text: str, n_sources: int, used_tools: bool) -> list[str]:
    warnings = []
    cited = {int(x) for x in re.findall(r"\[(\d+)\]", text)}
    bad = sorted(c for c in cited if not 1 <= c <= n_sources)
    if bad:
        warnings.append(f"คำตอบอ้างเลขแหล่งข้อมูลที่ไม่มีอยู่จริง: {bad}")
    if not cited and not used_tools and NOT_FOUND not in text:
        warnings.append("คำตอบไม่มีการอ้างอิงแหล่งข้อมูล โปรดตรวจสอบกับแหล่งข้อมูลด้านล่างก่อนใช้")
    return warnings


def _run_tool(call: dict) -> dict:
    fn = call.get("function", {})
    name = fn.get("name", "")
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            return {"tool": name, "error": "arguments are not valid JSON"}
    try:
        return {"tool": name, "result": calculators.run(name, **args)}
    except (KeyError, ValueError, TypeError) as exc:
        return {"tool": name, "arguments": args, "error": str(exc)}


def _extractive(ret: Retrieval, sources: list[dict]) -> str:
    lines = []
    if ret.entities:
        lines.append("ยาที่พบในคำถาม: " + ", ".join(ret.entities))
    lines.append("ข้อความจากแหล่งข้อมูล (ยังไม่ผ่านการสรุปโดยโมเดล):")
    for s in sources:
        snippet = s["text"] if len(s["text"]) <= 400 else s["text"][:400] + "…"
        lines.append(f"[{s['n']}] {s['drug'] or ''} · {s['section']}: {snippet}")
    return "\n".join(lines)


def answer(question: str, store: Store, llm: OllamaClient | None = None, k: int = 6,
           retriever: Retriever | None = None) -> Answer:
    question = question.strip()
    if not question:
        raise ValueError("empty question")
    ret = (retriever or Retriever(store)).search(question, k=k)
    sources = [_source_view(i, h) for i, h in enumerate(ret.hits, 1)]
    base = dict(question=question, sources=sources, entities=ret.entities,
                interaction_pairs=ret.interaction_pairs)

    if llm is None:
        if not sources:
            return Answer(mode="not_found", text=NOT_FOUND, **base)
        return Answer(mode="extractive", text=_extractive(ret, sources), **base)

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"ข้อมูลอ้างอิง:\n{_context(sources)}\n\nคำถาม: {question}"},
    ]
    tools = calculators.tool_schemas()
    tool_log: list[dict] = []
    exhausted = False
    try:
        for _ in range(MAX_TOOL_ROUNDS + 1):
            msg = llm.chat(messages, tools=tools)
            calls = msg.get("tool_calls") or []
            if not calls:
                break
            # Pass the assistant turn back exactly as received, thinking included (Ollama tool-calling docs).
            messages.append({"role": "assistant", **msg})
            for call in calls:
                out = _run_tool(call)
                tool_log.append(out)
                messages.append({"role": "tool", "tool_name": out["tool"],
                                 "content": json.dumps(out, ensure_ascii=False)})
        else:
            msg, exhausted = {"content": ""}, True
    except LLMError as exc:
        fallback = Answer(mode="extractive" if sources else "not_found",
                          text=_extractive(ret, sources) if sources else NOT_FOUND, **base)
        fallback.warnings.append(f"ใช้โมเดลไม่ได้ จึงแสดงข้อความจากแหล่งข้อมูลแทน: {exc}")
        return fallback

    text = (msg.get("content") or "").strip()
    note = None
    if exhausted:
        note = f"โมเดลเรียกเครื่องมือเกิน {MAX_TOOL_ROUNDS} รอบ จึงหยุด"
    elif not text and (msg.get("thinking") or "").strip():
        # never show the model's reasoning as if it were the answer: it is not checked against sources
        note = "โมเดลใช้โทเคนหมดกับการคิดและไม่ได้ให้คำตอบ ลองปิดโหมดคิด (--think off) หรือเพิ่ม num_predict"
    elif not text:
        note = "โมเดลไม่ได้ให้คำตอบ"
    if not text:
        text = NOT_FOUND
    warnings = check_grounding(text, len(sources), bool(tool_log))
    if note:
        warnings.append(note)
    return Answer(mode="llm", text=text, tool_calls=tool_log, grounded=not warnings, warnings=warnings, **base)
