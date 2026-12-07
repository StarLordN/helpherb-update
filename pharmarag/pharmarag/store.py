"""SQLite storage: sources, entities (drugs/classes), chunks with FTS5, graph edges.

Everything lives in one SQLite file so the whole knowledge base can be copied
to an offline machine. FTS5 with the ``trigram`` tokenizer is used because it
matches Thai text (which has no spaces between words) without a word
segmenter.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    url TEXT,
    citation TEXT,
    version TEXT,
    license TEXT,
    UNIQUE (title, url, version)
);
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL            -- 'drug' | 'class'
);
CREATE TABLE IF NOT EXISTS aliases (
    alias TEXT NOT NULL,          -- normalised (lower-case, trimmed)
    entity_id INTEGER NOT NULL REFERENCES entities(id),
    kind TEXT NOT NULL DEFAULT 'name',   -- 'name' (generic/substance/Thai name) | 'brand'
    PRIMARY KEY (alias, entity_id)
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    entity_id INTEGER REFERENCES entities(id),
    source_id INTEGER NOT NULL REFERENCES sources(id),
    section TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_entity ON chunks(entity_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, section, drug, content='', tokenize='trigram'
);
CREATE TABLE IF NOT EXISTS edges (
    src INTEGER NOT NULL REFERENCES entities(id),
    rel TEXT NOT NULL,            -- 'interaction_mention' | 'interacts_with' | 'has_class'
    dst INTEGER NOT NULL REFERENCES entities(id),
    chunk_id INTEGER REFERENCES chunks(id)    -- evidence text; NULL only for has_class
);
CREATE UNIQUE INDEX IF NOT EXISTS edges_uq ON edges(src, rel, dst, IFNULL(chunk_id, -1));
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
"""


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


@dataclass(frozen=True)
class Source:
    title: str
    url: str | None = None
    citation: str | None = None
    version: str | None = None
    license: str | None = None

    def validate(self) -> None:
        if not (self.title and self.title.strip()):
            raise ValueError("source has no title")
        if not ((self.url and self.url.strip()) or (self.citation and self.citation.strip())):
            raise ValueError(f"source '{self.title}' has neither a URL nor a citation")

    def label(self) -> str:
        parts = [self.title]
        if self.version:
            parts.append(f"version {self.version}")
        if self.citation:
            parts.append(self.citation)
        if self.url:
            parts.append(self.url)
        return " | ".join(parts)


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- writes -------------------------------------------------------
    def add_source(self, src: Source) -> tuple[int, bool]:
        """Return (source_id, created). Existing identical sources are reused."""
        src.validate()
        row = self.db.execute(
            "SELECT id FROM sources WHERE title=? AND url IS ? AND version IS ?",
            (src.title, src.url, src.version),
        ).fetchone()
        if row:
            return row["id"], False
        cur = self.db.execute(
            "INSERT INTO sources(title, url, citation, version, license) VALUES (?,?,?,?,?)",
            (src.title, src.url, src.citation, src.version, src.license),
        )
        return cur.lastrowid, True

    def entity(
        self,
        name: str,
        type_: str,
        aliases: list[str] | tuple[str, ...] = (),
        brands: list[str] | tuple[str, ...] = (),
    ) -> int:
        """Get or create an entity. ``brands`` are used to recognise the drug in
        questions but not to build graph edges (brand names of OTC products are
        often ordinary words such as "Pain Relief")."""
        name = name.strip()
        row = self.db.execute("SELECT id FROM entities WHERE name=?", (name,)).fetchone()
        eid = row["id"] if row else self.db.execute(
            "INSERT INTO entities(name, type) VALUES (?,?)", (name, type_)
        ).lastrowid
        for kind, values in (("name", {name, *aliases}), ("brand", set(brands))):
            for a in values:
                a = normalise(a)
                if len(a) >= 3:
                    self.db.execute("INSERT OR IGNORE INTO aliases VALUES (?,?,?)", (a, eid, kind))
        return eid

    def add_chunk(self, entity_id: int | None, source_id: int, section: str, text: str) -> int:
        cid = self.db.execute(
            "INSERT INTO chunks(entity_id, source_id, section, text) VALUES (?,?,?,?)",
            (entity_id, source_id, section, text),
        ).lastrowid
        drug = ""
        if entity_id is not None:
            drug = self.db.execute("SELECT name FROM entities WHERE id=?", (entity_id,)).fetchone()["name"]
        self.db.execute(
            "INSERT INTO chunks_fts(rowid, text, section, drug) VALUES (?,?,?,?)",
            (cid, text, section, drug),
        )
        return cid

    def add_edge(self, src: int, rel: str, dst: int, chunk_id: int | None) -> None:
        if src == dst:
            return
        self.db.execute("INSERT OR IGNORE INTO edges VALUES (?,?,?,?)", (src, rel, dst, chunk_id))

    def commit(self) -> None:
        self.db.commit()

    # ---- reads --------------------------------------------------------
    def aliases(self, include_brands: bool = True) -> list[tuple[str, int]]:
        sql = "SELECT alias, entity_id FROM aliases" + ("" if include_brands else " WHERE kind='name'")
        return [(r["alias"], r["entity_id"]) for r in self.db.execute(sql)]

    def entity_name(self, eid: int) -> str:
        return self.db.execute("SELECT name FROM entities WHERE id=?", (eid,)).fetchone()["name"]

    def chunk(self, cid: int) -> dict:
        r = self.db.execute(
            """SELECT c.id, c.section, c.text, c.entity_id, e.name AS drug,
                      s.title, s.url, s.citation, s.version, s.license
               FROM chunks c JOIN sources s ON s.id = c.source_id
               LEFT JOIN entities e ON e.id = c.entity_id WHERE c.id=?""",
            (cid,),
        ).fetchone()
        return dict(r)

    def stats(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "sources": q("SELECT count(*) FROM sources"),
            "drugs": q("SELECT count(*) FROM entities WHERE type='drug'"),
            "classes": q("SELECT count(*) FROM entities WHERE type='class'"),
            "chunks": q("SELECT count(*) FROM chunks"),
            "edges": q("SELECT count(*) FROM edges"),
        }
