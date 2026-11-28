from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any


_TOKEN_RE = re.compile(r"\w+|[^\s\w]", re.UNICODE)


def estimate_tokens(text: str) -> int:
    """Rough token count: good enough for budget packing, not a model tokenizer."""
    if not text:
        return 0
    return max(1, len(_TOKEN_RE.findall(text)))


@dataclass
class Chunk:
    chunk_id: str
    source_type: str  # spec | rtl | testbench | other
    path: str
    title: str
    start_line: int
    end_line: int
    text: str
    tokens: int
    symbols: list[str] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_record(cls, rec: dict[str, Any]) -> "Chunk":
        """Rehydrate a Chunk from a to_record() / JSONL dict, ignoring derived keys."""
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in rec.items() if k in known}
        data.setdefault("symbols", [])
        data.setdefault("extras", {})
        return cls(**data)

    def citation(self) -> str:
        loc = f"{self.path}:{self.start_line}-{self.end_line}"
        return f"{self.title} ({loc})" if self.title else loc

    def to_record(self) -> dict[str, Any]:
        rec = asdict(self)
        rec["citation"] = self.citation()
        return rec
