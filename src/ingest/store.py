from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from .chunk import Chunk, _TOKEN_RE


# Small additive boosts on top of BM25, not a ranking overhaul. Query terms (and
# the full query phrase) in a heading are a strong relevance signal; without
# this, lexical body matches can bury the Theory of Operation section whose
# title is the query itself.
_TITLE_PHRASE_BOOST = 2.5
_TITLE_TERM_BOOST = 0.6


def _title_boost(title: str, q_terms: list[str]) -> float:
    if not title or not q_terms:
        return 0.0
    title_l = title.lower()
    boost = 0.0
    phrase = " ".join(q_terms)
    if phrase and phrase in title_l:
        boost += _TITLE_PHRASE_BOOST
    for term in set(q_terms):
        if term and term in title_l:
            boost += _TITLE_TERM_BOOST
    return boost


class ChunkStore:
    def __init__(self) -> None:
        self.chunks: list[Chunk] = []
        self._df: dict[str, int] = defaultdict(int)
        self._postings: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, chunks: list[Chunk]) -> None:
        for chunk in chunks:
            doc_id = len(self.chunks)
            self.chunks.append(chunk)
            tf: dict[str, int] = defaultdict(int)
            for tok in _TOKEN_RE.findall(chunk.text.lower()):
                if tok.isalnum() or (tok[:1].isalpha() or tok[:1] == "_"):
                    tf[tok] += 1
            for sym in chunk.symbols:
                tf[sym.lower()] += 2
            for tok, count in tf.items():
                self._postings[tok][doc_id] += count
                self._df[tok] += 1

    def stats(self) -> dict:
        tokens = sum(c.tokens for c in self.chunks)
        by_type: dict[str, int] = defaultdict(int)
        for c in self.chunks:
            by_type[c.source_type] += 1
        return {
            "chunks": len(self.chunks),
            "tokens": tokens,
            "by_type": dict(by_type),
            "files": len({c.path for c in self.chunks}),
        }

    def get(self, chunk_id: str) -> Chunk | None:
        for chunk in self.chunks:
            if chunk.chunk_id == chunk_id:
                return chunk
        return None

    def search(self, query: str, k: int = 8) -> list[tuple[float, Chunk]]:
        q_terms = [
            t.lower()
            for t in _TOKEN_RE.findall(query)
            if t.isalnum() or t[:1].isalpha() or t[:1] == "_"
        ]
        if not q_terms or not self.chunks:
            return []
        n = len(self.chunks)
        scores: dict[int, float] = defaultdict(float)
        for term in q_terms:
            df = self._df.get(term)
            if not df:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for doc_id, tf in self._postings[term].items():
                dl = max(self.chunks[doc_id].tokens, 1)
                # BM25-ish with k1=1.2, b=0.75, avgdl ~ 400
                avgdl = 400
                denom = tf + 1.2 * (1 - 0.75 + 0.75 * dl / avgdl)
                scores[doc_id] += idf * (tf * 2.2) / denom
        for doc_id in list(scores):
            scores[doc_id] += _title_boost(self.chunks[doc_id].title, q_terms)
        if k < 1:
            return []
        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:k]
        return [(score, self.chunks[i]) for i, score in ranked]

    @classmethod
    def load(cls, path: Path) -> "ChunkStore":
        store = cls()
        chunks: list[Chunk] = []
        with Path(path).open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                chunks.append(Chunk.from_record(json.loads(line)))
        store.add(chunks)
        return store

    def dump(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            for chunk in self.chunks:
                f.write(json.dumps(chunk.to_record(), ensure_ascii=False) + "\n")
