"""Find drug/class names inside free text (Thai or English) with a character trie.

Latin-script names must sit on word boundaries ("aspirin" does not match inside
"aspirinate"); Thai names are matched as substrings because Thai is written
without spaces. At each position the longest name wins.
"""

from __future__ import annotations

from collections import defaultdict


def _is_latin_alnum(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


class AliasMatcher:
    def __init__(self, aliases: list[tuple[str, int]]):
        self.root: dict = {}
        for alias, eid in aliases:
            node = self.root
            for ch in alias:
                node = node.setdefault(ch, {})
            node.setdefault("$", set()).add(eid)

    def find(self, text: str) -> dict[int, list[tuple[int, int]]]:
        """Return {entity_id: [(start, end), ...]} for every match in ``text``."""
        text = text.lower()
        hits: dict[int, list[tuple[int, int]]] = defaultdict(list)
        n, i = len(text), 0
        while i < n:
            node, j, best = self.root, i, None
            while j < n and text[j] in node:
                node = node[text[j]]
                j += 1
                if "$" in node and self._boundary_ok(text, i, j):
                    best = (j, node["$"])
            if best:
                end, eids = best
                for eid in eids:
                    hits[eid].append((i, end))
                i = end
            else:
                i += 1
        return dict(hits)

    @staticmethod
    def _boundary_ok(text: str, start: int, end: int) -> bool:
        if _is_latin_alnum(text[start]) and start > 0 and _is_latin_alnum(text[start - 1]):
            return False
        if _is_latin_alnum(text[end - 1]) and end < len(text) and _is_latin_alnum(text[end]):
            return False
        return True
