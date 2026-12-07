"""Importers. Every chunk is tied to a source with a title and a URL/citation.

* ``ingest_openfda_labels``: drug labels in openFDA's JSON format
  (https://open.fda.gov/apis/drug/label/), e.g. the bulk download files.
  Source link = DailyMed PDF of the label's set id, version = effective_time.
* ``ingest_jsonl``: your own monographs (Thai herbal list, NLEM, hospital
  formulary, textbook notes). Each line must say where it comes from; lines
  without ``source_title`` and ``source_url``/``source_citation`` are rejected.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .graph import build_interaction_edges
from .store import Source, Store

# openFDA label fields worth indexing, in display order.
OPENFDA_SECTIONS = [
    "boxed_warning",
    "indications_and_usage",
    "dosage_and_administration",
    "dosage_forms_and_strengths",
    "contraindications",
    "warnings_and_cautions",
    "warnings",
    "precautions",
    "drug_interactions",
    "use_in_specific_populations",
    "pregnancy",
    "nursing_mothers",
    "pediatric_use",
    "geriatric_use",
    "adverse_reactions",
    "overdosage",
    "mechanism_of_action",
    "clinical_pharmacology",
    "pharmacokinetics",
    "storage_and_handling",
    "how_supplied",
]

CHUNK_CHARS = 900
CHUNK_OVERLAP = 120


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split on sentence-ish boundaries into chunks of about ``size`` characters."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = max(text.rfind(". ", start, end), text.rfind(" ", start + size // 2, end))
            if cut > start:
                end = cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


@dataclass
class IngestReport:
    documents: int = 0
    chunks: int = 0
    skipped_duplicates: int = 0
    rejected: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "documents": self.documents,
            "chunks": self.chunks,
            "skipped_duplicates": self.skipped_duplicates,
            "rejected": len(self.rejected),
            "rejected_examples": self.rejected[:5],
            "warnings": self.warnings[:20],
        }


def _first(v) -> str | None:
    if isinstance(v, list):
        return v[0] if v else None
    return v


def ingest_openfda_labels(
    store: Store,
    path: str | Path,
    rx_only: bool = False,
    one_per_generic: bool = True,
    build_graph: bool = True,
) -> IngestReport:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    labels = data["results"] if isinstance(data, dict) else data
    report = IngestReport()

    if rx_only:
        labels = [
            l for l in labels
            if any("PRESCRIPTION" in t.upper() for t in l.get("openfda", {}).get("product_type", []))
        ]
    if one_per_generic:  # keep the newest label for each generic name
        newest: dict[str, dict] = {}
        for l in labels:
            g = (_first(l.get("openfda", {}).get("generic_name")) or "").strip().lower()
            if not g:
                newest[f"__{id(l)}"] = l
            elif g not in newest or l.get("effective_time", "") > newest[g].get("effective_time", ""):
                newest[g] = l
        labels = list(newest.values())

    for l in labels:
        ofda = l.get("openfda", {})
        generic = _first(ofda.get("generic_name"))
        set_id = l.get("set_id")
        if not generic or not set_id:
            report.rejected.append(f"label id={l.get('id')} has no generic_name or set_id")
            continue
        brand = _first(ofda.get("brand_name"))
        src = Source(
            title=f"FDA drug label: {brand or generic} ({generic})",
            url=f"https://dailymed.nlm.nih.gov/dailymed/downloadpdffile.cfm?setId={set_id}",
            version=l.get("effective_time"),
            citation=f"openFDA drug label id {l.get('id')}",
            license="openFDA: public domain / CC0 (https://open.fda.gov/license/)",
        )
        sid, created = store.add_source(src)
        if not created:
            report.skipped_duplicates += 1
            continue
        eid = store.entity(
            generic.title(),
            "drug",
            aliases=[generic, *ofda.get("substance_name", []), *ofda.get("generic_name", [])],
            brands=ofda.get("brand_name", []),
        )
        for cls in ofda.get("pharm_class_epc", []):
            cid = store.entity(cls, "class", aliases=[re.sub(r"\s*\[EPC\]$", "", cls)])
            store.add_edge(eid, "has_class", cid, None)
        report.documents += 1
        for section in OPENFDA_SECTIONS:
            for block in l.get(section, []) or []:
                for piece in chunk_text(block):
                    store.add_chunk(eid, sid, section, piece)
                    report.chunks += 1
    store.commit()
    if build_graph:
        build_interaction_edges(store)
    return report


REQUIRED_JSONL = ("drug", "section", "text", "source_title")


def ingest_jsonl(store: Store, path: str | Path, build_graph: bool = True) -> IngestReport:
    """One JSON object per line::

        {"drug": "ฟ้าทะลายโจร", "aliases": ["Andrographis paniculata"],
         "classes": ["ยาจากสมุนไพร"], "section": "ข้อควรระวัง", "text": "...",
         "interacts_with": ["warfarin"],
         "source_title": "...", "source_url": "...", "source_citation": "...",
         "source_version": "...", "source_license": "..."}
    """
    report = IngestReport()
    pending_links: list[tuple[int, str, int]] = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            missing = [k for k in REQUIRED_JSONL if not str(row.get(k, "")).strip()]
            if missing:
                raise ValueError(f"missing {', '.join(missing)}")
            src = Source(
                title=row["source_title"],
                url=row.get("source_url"),
                citation=row.get("source_citation"),
                version=row.get("source_version"),
                license=row.get("source_license"),
            )
            src.validate()
        except (ValueError, json.JSONDecodeError) as exc:
            report.rejected.append(f"line {n}: {exc}")
            continue
        sid, _ = store.add_source(src)
        eid = store.entity(row["drug"], "drug", aliases=row.get("aliases", []), brands=row.get("brands", []))
        for cls in row.get("classes", []):
            store.add_edge(eid, "has_class", store.entity(cls, "class"), None)
        report.documents += 1
        for piece in chunk_text(row["text"]):
            cid = store.add_chunk(eid, sid, row["section"], piece)
            report.chunks += 1
            for other in row.get("interacts_with", []):
                pending_links.append((eid, other, cid))
    # explicit interaction links are resolved after all rows exist
    from .matcher import AliasMatcher
    from .store import normalise

    matcher = AliasMatcher(store.aliases())
    for eid, other, cid in pending_links:
        hits = matcher.find(normalise(other))
        if not hits:
            report.warnings.append(f"interacts_with '{other}' is not a known drug name; link not created")
        for oid in hits:
            store.add_edge(eid, "interacts_with", oid, cid)
            store.add_edge(oid, "interacts_with", eid, cid)
    store.commit()
    if build_graph:
        build_interaction_edges(store)
    return report
