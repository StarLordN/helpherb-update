"""Graph RAG layer: links between drugs, each backed by an evidence chunk.

Edges are built from the sources themselves, never from the language model:

* ``has_class``           drug -> pharmacological class (label metadata)
* ``interacts_with``      explicit link given in a JSONL monograph row
* ``interaction_mention`` drug A's interaction/contraindication/warning text
                          names drug B (or B's class); the chunk is kept as
                          evidence so the answer can cite it.

At question time, if a question names two drugs the evidence chunks that link
them are placed first in the context, even when keyword search would rank
them low.
"""

from __future__ import annotations

from .matcher import AliasMatcher
from .store import Store

INTERACTION_SECTION_WORDS = (
    "interaction", "contraindication", "warning", "precaution", "boxed",
    "อันตรกิริยา", "ปฏิกิริยา", "ข้อห้าม", "ข้อควรระวัง", "คำเตือน", "ตีกัน",
)

INTERACTION_INTENT_WORDS = (
    "interact", "together", "combine", "concomitant", "co-administ",
    "ร่วมกับ", "คู่กับ", "พร้อมกับ", "ตีกัน", "ตีกับ", "กินกับ", "ใช้กับ", "กินคู่", "อันตรกิริยา",
    "ปฏิกิริยา", "กินด้วยกัน", "ใช้ด้วยกัน",
)


def is_interaction_section(section: str) -> bool:
    s = section.lower()
    return any(w in s for w in INTERACTION_SECTION_WORDS)


def has_interaction_intent(question: str) -> bool:
    q = question.lower()
    return any(w in q for w in INTERACTION_INTENT_WORDS)


def build_interaction_edges(store: Store) -> int:
    """(Re)scan interaction-type sections for mentions of other drugs/classes."""
    matcher = AliasMatcher(store.aliases(include_brands=False))
    added = 0
    rows = store.db.execute(
        "SELECT id, entity_id, section, text FROM chunks WHERE entity_id IS NOT NULL"
    ).fetchall()
    class_members: dict[int, list[int]] = {}
    for r in store.db.execute("SELECT src, dst FROM edges WHERE rel='has_class'"):
        class_members.setdefault(r["dst"], []).append(r["src"])
    for r in rows:
        if not is_interaction_section(r["section"]):
            continue
        for other in matcher.find(r["text"]):
            if other == r["entity_id"]:
                continue
            targets = class_members.get(other, [other])  # a class mention links to each member drug
            for t in targets:
                if t == r["entity_id"]:
                    continue
                before = store.db.total_changes
                store.add_edge(r["entity_id"], "interaction_mention", t, r["id"])
                added += store.db.total_changes - before
    store.commit()
    return added


def evidence_between(store: Store, a: int, b: int) -> list[int]:
    """Chunk ids that link drug ``a`` and drug ``b`` in either direction."""
    rows = store.db.execute(
        """SELECT DISTINCT chunk_id FROM edges
           WHERE rel IN ('interaction_mention','interacts_with') AND chunk_id IS NOT NULL
             AND ((src=? AND dst=?) OR (src=? AND dst=?))
           ORDER BY chunk_id""",
        (a, b, b, a),
    ).fetchall()
    return [r["chunk_id"] for r in rows]


def neighbours(store: Store, eid: int, limit: int = 20) -> list[dict]:
    """Drugs linked to ``eid`` by interaction edges, with the evidence chunk."""
    rows = store.db.execute(
        """SELECT CASE WHEN src=? THEN dst ELSE src END AS other, rel, chunk_id
           FROM edges
           WHERE rel IN ('interaction_mention','interacts_with') AND (src=? OR dst=?)
           LIMIT ?""",
        (eid, eid, eid, limit),
    ).fetchall()
    return [
        {"drug": store.entity_name(r["other"]), "rel": r["rel"], "chunk_id": r["chunk_id"]}
        for r in rows
    ]
