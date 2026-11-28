from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from .chunk import Chunk
from .tokens import index_tokens, path_boost, query_terms, title_boost

# TOC / directory pages stay searchable but lose to real clauses.
_TOC_SCORE_FACTOR = 0.08

# Back-compat alias for older imports.
def _title_boost(title: str, q_terms: list[str]) -> float:
    return title_boost(title, " ".join(q_terms))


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
            for tok in index_tokens(chunk.text):
                tf[tok] += 1
            # Title and path are strong cues (vseq file names, testplan names).
            for tok in index_tokens(chunk.title or ""):
                tf[tok] += 2
            for tok in index_tokens(chunk.path or ""):
                tf[tok] += 2
            for sym in chunk.symbols:
                for tok in index_tokens(sym):
                    tf[tok] += 2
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
        q_terms = query_terms(query)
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
            chunk = self.chunks[doc_id]
            scores[doc_id] += title_boost(chunk.title, query)
            scores[doc_id] += path_boost(chunk.path, query)
            # Directory / TOC pages must not drown clause retrieval.
            if (chunk.extras or {}).get("page_kind") == "toc":
                scores[doc_id] *= _TOC_SCORE_FACTOR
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
