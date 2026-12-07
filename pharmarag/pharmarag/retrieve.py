"""Hybrid retrieval: graph evidence + drug-scoped search + keyword (BM25) search.

Thai questions about English labels work without an embedding model: the drug
names in the question are recognised (Thai or English aliases), that drug's
chunks are pulled, and Thai question words such as "ขนาดยา" or "ตั้งครรภ์"
boost the matching label sections.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .graph import evidence_between, has_interaction_intent, is_interaction_section
from .matcher import AliasMatcher
from .store import Store

# (question cues, section-name cues). Both Thai and English section names.
SECTION_INTENTS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("ขนาดยา", "ขนาด", "dose", "dosage", "dosing", "วิธีใช้", "วิธีรับประทาน", "กินยังไง", "กินอย่างไร"),
     ("dosage", "ขนาด", "วิธีใช้")),
    (("ข้อห้าม", "ห้ามใช้", "contraindicat"), ("contraindication", "ข้อห้าม")),
    (("ข้างเคียง", "ไม่พึงประสงค์", "adverse", "side effect"), ("adverse", "ข้างเคียง", "ไม่พึงประสงค์")),
    (("ตั้งครรภ์", "pregnan"), ("pregnan", "specific_populations", "ตั้งครรภ์", "ข้อห้าม")),
    (("ให้นม", "lactat", "nursing", "breastfe"), ("nursing", "lactation", "specific_populations", "ให้นม", "ข้อห้าม")),
    (("เด็ก", "pediatric", "paediatric", "child"), ("pediatric", "specific_populations", "เด็ก")),
    (("ผู้สูงอายุ", "elderly", "geriatric"), ("geriatric", "specific_populations", "ผู้สูงอายุ")),
    (("ข้อบ่งใช้", "สรรพคุณ", "ใช้รักษา", "รักษาอะไร", "indicat", "used for"), ("indication", "ข้อบ่งใช้", "สรรพคุณ")),
    (("เก็บรักษา", "เก็บยา", "storage", "store"), ("storage", "how_supplied", "การเก็บ")),
    (("กลไก", "ออกฤทธิ์", "mechanism"), ("mechanism", "pharmacology", "กลไก")),
    (("เกินขนาด", "overdos"), ("overdos", "เกินขนาด")),
    (("ไต", "renal", "kidney", "crcl", "egfr"), ("dosage", "specific_populations", "renal", "ไต")),
    (("ตับ", "hepatic", "liver"), ("dosage", "specific_populations", "hepatic", "ตับ")),
    (("คำเตือน", "ระวัง", "warning", "caution"), ("warning", "boxed", "precaution", "คำเตือน", "ข้อควรระวัง")),
]

TH_STOP = {
    "กับ", "และ", "หรือ", "ได้ไหม", "ไหม", "อะไร", "อย่างไร", "ยังไง", "ที่", "ของ", "ได้", "ไม่",
    "ครับ", "ค่ะ", "คะ", "ผู้ป่วย", "คนไข้", "ใช้", "กิน", "บ้าง", "ยาอะไร", "ร่วมกับ", "กินร่วมกับ",
}

EN_STOP = {
    "the", "and", "for", "with", "can", "what", "how", "does", "dose", "use", "used",
    "take", "taking", "drug", "drugs", "patient", "patients", "is", "are", "of", "in",
}

# Used to pull search words out of unsegmented Thai when PyThaiNLP is absent.
THAI_CUE_WORDS = sorted(
    {w for qwords, _ in SECTION_INTENTS for w in qwords if len(w) >= 3 and not w.isascii()}
    | {"หญิงตั้งครรภ์", "ให้นมบุตร", "เบาหวาน", "ความดัน", "ไขมัน", "เลือดออก", "แข็งตัวของเลือด",
       "ท้องเสีย", "เจ็บคอ", "ปวดเมื่อย", "แน่นจุกเสียด", "ท้องอืด", "แพ้ยา", "สมุนไพร"},
    key=len, reverse=True,
)

try:  # optional Thai word segmentation for better keyword search
    from pythainlp.tokenize import word_tokenize as _thai_tokenize  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    _thai_tokenize = None


@dataclass
class Hit:
    chunk: dict
    score: float
    reason: str  # 'graph-evidence' | 'drug-section' | 'graph-neighbour' | 'keyword'


@dataclass
class Retrieval:
    question: str
    entities: list[str]
    hits: list[Hit] = field(default_factory=list)
    interaction_pairs: list[tuple[str, str, int]] = field(default_factory=list)  # (a, b, n evidence)


def _section_cues(question: str) -> set[str]:
    q = question.lower()
    cues: set[str] = set()
    for qwords, scues in SECTION_INTENTS:
        if any(w in q for w in qwords):
            cues.update(scues)
    return cues


def _fts_terms(question: str, matched_spans: list[tuple[int, int]]) -> list[str]:
    q = question.lower()
    rest = list(q)
    for s, e in matched_spans:
        for i in range(s, e):
            rest[i] = " "
    rest_s = "".join(rest)
    terms = [q[s:e] for s, e in matched_spans]
    for tok in re.split(r"[\s\.,;:!?()\[\]{}\"'/\\|+*=<>-]+", rest_s):
        if not tok:
            continue
        if re.fullmatch(r"[a-z0-9]+", tok):
            if len(tok) >= 3 and tok not in EN_STOP:
                terms.append(tok)
        elif _thai_tokenize is not None:
            terms.extend(w for w in _thai_tokenize(tok, keep_whitespace=False) if len(w) >= 3 and w not in TH_STOP)
        else:
            if len(tok) >= 3 and tok not in TH_STOP:
                terms.append(tok)
            terms.extend(w for w in THAI_CUE_WORDS if w in tok and w != tok)
    seen, out = set(), []
    for t in terms:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _fts_query(terms: list[str]) -> str:
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)


class Retriever:
    def __init__(self, store: Store):
        self.store = store
        self._matcher: AliasMatcher | None = None
        self._alias_count = -1

    def matcher(self) -> AliasMatcher:
        n = self.store.db.execute("SELECT count(*) FROM aliases").fetchone()[0]
        if self._matcher is None or n != self._alias_count:
            self._matcher = AliasMatcher(self.store.aliases())
            self._alias_count = n
        return self._matcher

    def search(self, question: str, k: int = 6) -> Retrieval:
        found = self.matcher().find(question)
        entity_ids = list(found)
        spans = sorted({sp for v in found.values() for sp in v})
        res = Retrieval(question, [self.store.entity_name(e) for e in entity_ids])
        scores: dict[int, tuple[float, str]] = {}

        def bump(cid: int, score: float, reason: str) -> None:
            if cid not in scores or scores[cid][0] < score:
                scores[cid] = (score, reason)

        # 1) graph evidence between every pair of named drugs
        for i, a in enumerate(entity_ids):
            for b in entity_ids[i + 1:]:
                ev = evidence_between(self.store, a, b)
                if ev:
                    res.interaction_pairs.append((self.store.entity_name(a), self.store.entity_name(b), len(ev)))
                for rank, cid in enumerate(ev):
                    bump(cid, 100 - rank, "graph-evidence")

        # 2) keyword BM25 (rank -> score in (0, 1])
        terms = _fts_terms(question, spans)
        kw: dict[int, float] = {}
        if terms:
            rows = self.store.db.execute(
                "SELECT rowid, bm25(chunks_fts) AS r FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY r LIMIT 200",
                (_fts_query(terms),),
            ).fetchall()
            for rank, r in enumerate(rows):
                kw[r["rowid"]] = 1.0 / (1 + rank)

        # 3) chunks of the named drugs, boosted by the section the question asks about
        cues = _section_cues(question)
        interaction_q = has_interaction_intent(question) or len(entity_ids) > 1
        if entity_ids:
            marks = ",".join("?" * len(entity_ids))
            for r in self.store.db.execute(
                f"SELECT id, section FROM chunks WHERE entity_id IN ({marks})", entity_ids
            ):
                sec = r["section"].lower()
                s = 1.0 + kw.get(r["id"], 0.0) * 3
                if cues and any(c in sec for c in cues):
                    s += 2.0
                if interaction_q and is_interaction_section(sec):
                    s += 1.5
                bump(r["id"], s, "drug-section")
        # 4) graph neighbours: other drugs' warning/interaction text that names this drug
        if interaction_q:
            for e in entity_ids:
                for r in self.store.db.execute(
                    """SELECT DISTINCT chunk_id FROM edges WHERE chunk_id IS NOT NULL
                       AND rel IN ('interaction_mention','interacts_with') AND (src=? OR dst=?)""",
                    (e, e),
                ):
                    bump(r["chunk_id"], 2.5 + kw.get(r["chunk_id"], 0.0), "graph-neighbour")

        # 5) keyword-only hits. Once a drug is named, a passage about something
        #    else is kept only if it mentions that drug.
        named = set(entity_ids)
        for cid, s in kw.items():
            if cid in scores:
                continue
            if named:
                text = self.store.db.execute("SELECT text FROM chunks WHERE id=?", (cid,)).fetchone()["text"]
                if not named & set(self.matcher().find(text)):
                    continue
            if cues:
                sec = self.store.db.execute("SELECT section FROM chunks WHERE id=?", (cid,)).fetchone()["section"]
                if any(c in sec.lower() for c in cues):
                    s += 0.5
            bump(cid, s, "keyword")

        best = sorted(scores.items(), key=lambda kv: (-kv[1][0], kv[0]))[:k]
        res.hits = [Hit(self.store.chunk(cid), s, why) for cid, (s, why) in best]
        return res
