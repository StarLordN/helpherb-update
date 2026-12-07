import json
from pathlib import Path

from pharmarag.answer import answer
from pharmarag.graph import evidence_between, neighbours
from pharmarag.ingest import chunk_text, ingest_jsonl, ingest_openfda_labels
from pharmarag.matcher import AliasMatcher
from pharmarag.retrieve import Retriever
from pharmarag.store import Store

FIX = Path(__file__).parent / "fixtures"


def eid(store, name):
    return store.db.execute("SELECT id FROM entities WHERE name=?", (name,)).fetchone()["id"]


# ---- import rules --------------------------------------------------------------

def test_jsonl_rows_without_a_source_are_rejected(tmp_path):
    rows = [
        {"drug": "A-drug", "section": "warnings", "text": "x", "source_title": "Book"},             # no url/citation
        {"drug": "B-drug", "section": "warnings", "text": "x", "source_url": "https://e.org"},      # no title
        {"drug": "C-drug", "section": "warnings", "text": "ok", "source_title": "T", "source_citation": "c"},
    ]
    f = tmp_path / "rows.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    store = Store()
    rep = ingest_jsonl(store, f)
    assert rep.documents == 1 and len(rep.rejected) == 3
    assert store.stats()["chunks"] == 1
    assert store.db.execute("SELECT count(*) FROM chunks c JOIN sources s ON s.id=c.source_id").fetchone()[0] == 1


def test_unknown_interaction_target_is_reported_not_invented(tmp_path):
    f = tmp_path / "r.jsonl"
    f.write_text(json.dumps({"drug": "Alpha", "section": "warnings", "text": "t", "interacts_with": ["zzzunknown"],
                             "source_title": "T", "source_url": "https://e.org"}), encoding="utf-8")
    store = Store()
    rep = ingest_jsonl(store, f)
    assert rep.warnings and store.stats()["edges"] == 0


def test_openfda_import(tmp_path):
    store = Store()
    rep = ingest_openfda_labels(store, FIX / "openfda_sample.json")
    assert rep.documents == 3                      # newest warfarin, ibuprofen, naproxen
    assert len(rep.rejected) == 1                  # label without set_id
    texts = [r["text"] for r in store.db.execute("SELECT text FROM chunks")]
    assert not any("OLD VERSION" in t for t in texts)
    src = store.db.execute("SELECT * FROM sources WHERE title LIKE '%TESTWARF%'").fetchone()
    assert src["version"] == "20240101" and "setId=00000000-test-0000-0000-000000000001" in src["url"]
    # a class mention ("Nonsteroidal Anti-inflammatory Drug") links warfarin to every NSAID member
    w = eid(store, "Warfarin Sodium")
    assert evidence_between(store, w, eid(store, "Ibuprofen"))
    assert evidence_between(store, w, eid(store, "Naproxen"))
    # OTC brand name "Pain Relief" finds ibuprofen in a question but never creates graph edges
    nb = {n["drug"] for n in neighbours(store, eid(store, "Ibuprofen"))}
    assert nb == {"Warfarin Sodium"}
    assert Retriever(store).search("pain relief dose").entities == ["Ibuprofen"]
    # importing the same file again adds nothing
    again = ingest_openfda_labels(store, FIX / "openfda_sample.json")
    assert again.documents == 0 and again.skipped_duplicates == 3


def test_openfda_rx_only():
    store = Store()
    ingest_openfda_labels(store, FIX / "openfda_sample.json", rx_only=True)
    names = {r["name"] for r in store.db.execute("SELECT name FROM entities WHERE type='drug'")}
    assert names == {"Warfarin Sodium", "Naproxen"}


def test_chunking_keeps_all_text():
    text = " ".join(f"Sentence number {i} about dosing." for i in range(200))
    chunks = chunk_text(text, size=300, overlap=50)
    assert all(len(c) <= 300 for c in chunks)
    assert "Sentence number 0 " in chunks[0] and "Sentence number 199" in chunks[-1]


# ---- name matching -----------------------------------------------------------

def test_matcher_word_boundaries_and_thai():
    m = AliasMatcher([("aspirin", 1), ("วาร์ฟาริน", 2), ("warfarin", 2)])
    assert set(m.find("Aspirin 81 mg กับวาร์ฟาริน")) == {1, 2}
    assert m.find("aspirinate") == {}
    assert m.find("ใช้ยาวาร์ฟารินอยู่") == {2: [(5, 14)]}


# ---- retrieval over the demo data ----------------------------------------------

def test_thai_question_pair_finds_graph_evidence_first(demo_store):
    r = Retriever(demo_store).search("ฟ้าทะลายโจรกินร่วมกับวาร์ฟารินได้ไหม")
    assert set(r.entities) == {"ฟ้าทะลายโจร", "Warfarin"}
    assert r.interaction_pairs and r.interaction_pairs[0][2] >= 1
    top = r.hits[0]
    assert top.reason == "graph-evidence" and "วาร์ฟาริน" in top.chunk["text"]


def test_english_pair_both_labels(demo_store):
    r = Retriever(demo_store).search("Can simvastatin be given with clarithromycin?")
    first_two = {h.chunk["drug"] for h in r.hits[:2]}
    assert first_two == {"Simvastatin", "Clarithromycin"}
    assert all(h.reason == "graph-evidence" for h in r.hits[:2])
    # unrelated herbal passages are not padded in
    assert not any(h.chunk["drug"] in ("ฟ้าทะลายโจร", "ขมิ้นชัน") for h in r.hits)


def test_single_drug_interaction_question_uses_graph_neighbours(demo_store):
    r = Retriever(demo_store).search("warfarin ตีกับยาอะไรบ้าง")
    drugs = {h.chunk["drug"] for h in r.hits}
    assert {"Warfarin", "ฟ้าทะลายโจร", "ขมิ้นชัน"} <= drugs   # herbal cautions that name warfarin in Thai/English


def test_section_cue_thai_question_on_english_label(demo_store):
    r = Retriever(demo_store).search("เมทฟอร์มิน ขนาดยา ผู้ป่วยไตเสื่อม")
    assert r.hits[0].chunk["drug"] == "Metformin" and "eGFR" in r.hits[0].chunk["text"]


def test_free_text_thai_without_drug_name(demo_store):
    r = Retriever(demo_store).search("ยาที่ห้ามใช้ในหญิงตั้งครรภ์")
    assert r.hits and r.hits[0].chunk["section"] == "ข้อห้ามใช้"


def test_unknown_drug_gives_not_found(demo_store):
    a = answer("paracetamol overdose", demo_store)
    assert a.mode == "not_found" and not a.sources


def test_every_hit_carries_its_source(demo_store):
    a = answer("aspirin warning", demo_store)
    assert a.mode == "extractive" and a.sources
    for s in a.sources:
        assert s["source"] and (s["url"] or "ประกาศ" in s["source"] or "|" in s["source"])
