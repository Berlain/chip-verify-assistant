"""Stepwise evidence gathering: follow-up packs from first-pack citations.

A single 20K retrieval pack can miss slices that do not share surface words
with the user query. This module leaves the first pack unchanged (same query,
same default budgets, no stuffing) and derives follow-up queries from terms
that actually appear in the packed evidence — register cross-references,
novel headings, and distinctive phrases — then packs each follow-up under
the same per-pack budgets. New items are deduplicated against earlier steps
and the trail records why each later fetch happened.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Sequence

from .pack import (
    DEFAULT_CANDIDATE_K,
    DEFAULT_INPUT_BUDGET,
    PackedContext,
    PackedItem,
    pack_context,
)
from .store import ChunkStore
from .tokens import query_terms, stem_token

if TYPE_CHECKING:
    from .memory import MemoryStore

DEFAULT_MAX_FOLLOWUPS = 8
DEFAULT_HEADING_RESERVE = 2

_STOP = frozenset(
    {
        "the",
        "a",
        "an",
        "or",
        "and",
        "of",
        "to",
        "in",
        "on",
        "for",
        "by",
        "with",
        "is",
        "be",
        "as",
        "from",
        "that",
        "this",
        "it",
        "its",
        "if",
        "then",
        "than",
        "at",
        "into",
        "via",
        "per",
        "not",
        "no",
        "module",
        "file",
        "fields",
        "summary",
        "description",
        "functional",
        "theory",
        "operation",
        "operations",
        "application",
        "notes",
        "interrupts",
        "registers",
        "testpoints",
        "testplan",
        "document",
        "readme",
        "initialization",
        "guide",
        "programmer",
        "programmers",
    }
)
_GENERIC_HEADING_STEMS = _STOP | {"i2c", "tl", "agent", "tb", "dut", "csr", "ip"}
_MACRO_RE = re.compile(r"^(?:UVM|DV|ASSERT|SPDX|RAL)_", re.I)
_MACRO_NAMES = frozenset({"SEC_CM", "I2C_HIER", "TL_DW"})
_GENERIC_BANKS = frozenset({"INTR_STATE", "STATUS", "FIFO_CTRL", "INTR_ENABLE", "INTR_TEST"})
_IDENT_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(_[A-Za-z0-9]+)+\b")
_CAPS_NUM_RE = re.compile(r"\b[A-Z]{2,}[0-9]+\b")
_BACKTICK_RE = re.compile(r"`([A-Za-z][A-Za-z0-9_./]*)`")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_HEADING_SKIP_RE = re.compile(r"^(module|file)\s", re.I)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_TRAILING_PART_RE = re.compile(r"\s+\([^)]*\)\s*$")
_TRAILING_INDEX_RE = re.compile(r"\s+\(\d+\)\s*$")
_IDENT_SPLIT_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


def _stems(text: str) -> set[str]:
    out: set[str] = set()
    for term in query_terms(text or ""):
        stem = stem_token(term)
        if not stem or stem in _STOP or len(stem) <= 1:
            continue
        out.add(stem)
        matched = _IDENT_SPLIT_RE.match(term)
        if matched:
            out.add(stem_token(matched.group(1).lower()))
    return out


def _is_novel(text: str, query_stems: set[str]) -> bool:
    return bool(_stems(text) - query_stems)


def _is_macro(token: str) -> bool:
    upper = (token or "").upper()
    return bool(_MACRO_RE.match(token or "")) or upper in _MACRO_NAMES


def normalize_ident(raw: str) -> str | None:
    """Turn a backtick, dotted field, or markdown anchor into a search ident."""
    token = (raw or "").strip().rstrip(".")
    if not token:
        return None
    if "#" in token:
        token = token.split("#")[-1]
    token = token.replace("-", "_")
    if "/" in token:
        token = token.split("/")[-1]
    if token.startswith("_") or len(token) < 3:
        return None
    if _is_macro(token):
        return None
    parts = [part for part in token.split(".") if part and not part.startswith("_")]
    if not parts:
        return None
    if len(parts) >= 2 and parts[0].upper() in _GENERIC_BANKS:
        ident = parts[1]
    else:
        ident = parts[0]
    if ident.startswith("_") or len(ident) < 3 or _is_macro(ident):
        return None
    if ident.replace("_", "").isalnum():
        return ident.upper()
    return ident


def _leaf_title(title: str) -> str:
    leaf = (title or "").split(">")[-1].strip()
    leaf = _TRAILING_INDEX_RE.sub("", leaf)
    # Keep "host_mode_halt_on_nak (i2c_host_may_nack)" as a useful named heading,
    # but drop empty leftovers.
    return leaf.strip(" :")


def _heading_ident(leaf: str) -> str | None:
    """If a heading is essentially a register / named ident, return that ident.

    Spaced prose headings are left as phrases; spaces are not stripped to invent
    an identifier.
    """
    leaf = (leaf or "").strip()
    # "CTRL . MULTI_CONTROLLER_MONITOR_EN" — follow the field, not the generic bank.
    if " . " in leaf:
        parts = [part.strip() for part in leaf.split(" . ") if part.strip()]
        if len(parts) >= 2:
            field = normalize_ident(parts[-1])
            if field and ("_" in field or any(ch.isdigit() for ch in field)):
                return field
            root = normalize_ident(parts[0])
            if root and field:
                return f"{root}.{field}"
            return field or root
        return None
    if " " in leaf:
        return None
    if _CAPS_NUM_RE.fullmatch(leaf):
        return leaf.upper()
    ident = normalize_ident(leaf)
    if ident and ident.lower() == leaf.lower():
        return ident
    return None


def _is_ident_query(text: str) -> bool:
    token = (text or "").strip()
    if not token or " " in token:
        return False
    if _CAPS_NUM_RE.fullmatch(token):
        return True
    ident = normalize_ident(token)
    return bool(ident and ident.lower() == token.lower())


def _iter_evidence(packed: PackedContext) -> Iterable[Any]:
    yield from packed.items
    yield from packed.memory_items


def _citation_of(item: Any) -> str:
    value = getattr(item, "citation", "") or ""
    return value() if callable(value) else value


def _is_spec_like(item: Any) -> bool:
    source = getattr(item, "source_type", None) or getattr(item, "memory_type", "") or ""
    if source in {"spec", "conclusion"}:
        return True
    path = (getattr(item, "path", "") or "").lower()
    return any(marker in path for marker in (".md", "registers", "testplan", ".hjson", "programmers", "theory"))


@dataclass
class FollowupCue:
    query: str
    kind: str  # xref | heading | phrase
    score: float
    sources: list[str] = field(default_factory=list)

    def key(self) -> str:
        return " ".join(query_terms(self.query)).lower()


def _add_cue(
    buckets: dict[str, FollowupCue],
    query: str,
    kind: str,
    score: float,
    citation: str,
) -> None:
    query = (query or "").strip()
    if not query:
        return
    key = " ".join(query_terms(query)).lower()
    if not key:
        return
    existing = buckets.get(key)
    if existing is None:
        buckets[key] = FollowupCue(query=query, kind=kind, score=score, sources=[citation] if citation else [])
        return
    existing.score += score
    if citation and citation not in existing.sources:
        existing.sources.append(citation)
    # Prefer a CSR-style uppercase surface form when both appear.
    if kind == "xref" and query.isupper() and not existing.query.isupper():
        existing.query = query
    if existing.kind == "phrase" and kind in {"xref", "heading"}:
        existing.kind = kind


def extract_followup_cues(
    packed: PackedContext,
    query: str,
) -> list[FollowupCue]:
    """Derive novel search cues from a packed context (and its memory hits)."""
    query_stems = _stems(query)
    xrefs: dict[str, FollowupCue] = {}
    headings: dict[str, FollowupCue] = {}
    phrases: dict[str, FollowupCue] = {}

    for item in _iter_evidence(packed):
        citation = _citation_of(item)
        title = getattr(item, "title", "") or ""
        text = getattr(item, "text", "") or ""
        spec = _is_spec_like(item)
        xref_bt = 3.0 if spec else 1.0
        xref_md = 2.5 if spec else 0.8
        xref_plain = 0.6 if spec else 0.2

        for raw in _BACKTICK_RE.findall(title) + _BACKTICK_RE.findall(text):
            ident = normalize_ident(raw)
            if ident and _is_novel(ident, query_stems):
                _add_cue(xrefs, ident, "xref", xref_bt, citation)

        for raw in _MARKDOWN_LINK_RE.findall(text):
            ident = normalize_ident(raw)
            if ident and _is_novel(ident, query_stems):
                _add_cue(xrefs, ident, "xref", xref_md, citation)

        if spec:
            for raw in _IDENT_RE.findall(title) + _IDENT_RE.findall(text) + _CAPS_NUM_RE.findall(
                title + "\n" + text
            ):
                ident = normalize_ident(raw)
                if ident and _is_novel(ident, query_stems):
                    _add_cue(xrefs, ident, "xref", xref_plain, citation)

        leaf = _leaf_title(title)
        if leaf and not _HEADING_SKIP_RE.match(leaf) and _is_novel(leaf, query_stems):
            extra = _stems(leaf) - query_stems
            meaningful = {stem for stem in extra if stem not in _GENERIC_HEADING_STEMS and "_" not in stem}
            if meaningful:
                ident = _heading_ident(leaf)
                heading_query = ident or leaf
                score = 4.0 + 0.5 * len(meaningful)
                # Compact register-style headings (TIMING0) are precise follow-ups.
                if ident and _is_ident_query(ident):
                    score += 3.0
                _add_cue(headings, heading_query, "heading", score, citation)

        if spec:
            cleaned = _MARKDOWN_LINK_RE.sub(" ", f"{title} {text}")
            cleaned = _BACKTICK_RE.sub(" ", cleaned)
            words = _WORD_RE.findall(cleaned)
            for first, second in zip(words, words[1:]):
                if len(first) < 4 or len(second) < 4:
                    continue
                if stem_token(first.lower()) in _STOP or stem_token(second.lower()) in _STOP:
                    continue
                phrase = f"{first} {second}"
                if _is_novel(phrase, query_stems):
                    _add_cue(phrases, phrase, "phrase", 1.2, citation)

    cues = list(xrefs.values()) + list(headings.values()) + [
        cue for cue in phrases.values() if cue.score >= 2.4
    ]
    cues.sort(key=lambda cue: (-cue.score, cue.kind, cue.query))
    return cues


def _cue_stems(cue: FollowupCue) -> set[str]:
    return _stems(cue.query)


def _is_redundant(candidate: FollowupCue, selected: Sequence[FollowupCue]) -> bool:
    cand_stems = _cue_stems(candidate)
    if not cand_stems:
        return True
    cand_key = candidate.key()
    for other in selected:
        if cand_key == other.key():
            return True
        other_stems = _cue_stems(other)
        if cand_stems <= other_stems:
            return True
    return False


def select_followup_queries(
    cues: Sequence[FollowupCue],
    *,
    max_followups: int = DEFAULT_MAX_FOLLOWUPS,
    heading_reserve: int = DEFAULT_HEADING_RESERVE,
) -> list[FollowupCue]:
    """Pick a bounded, diverse set of follow-up queries from ranked cues."""
    if max_followups < 1 or not cues:
        return []
    heading_reserve = max(0, min(heading_reserve, max_followups))
    xrefs = [cue for cue in cues if cue.kind == "xref"]
    ident_headings = [
        cue for cue in cues if cue.kind == "heading" and _is_ident_query(cue.query)
    ]
    other_headings = [
        cue for cue in cues if cue.kind == "heading" and cue not in ident_headings
    ]
    xrefs.sort(key=lambda cue: (-cue.score, cue.query))
    # Compact register-style headings (TIMING0) first: they make focused follow-ups.
    ident_headings.sort(key=lambda cue: (len(cue.query), -cue.score, cue.query))
    other_headings.sort(key=lambda cue: (-cue.score, cue.query))

    selected: list[FollowupCue] = []

    def _take(pool: Sequence[FollowupCue], limit: int) -> None:
        for cue in pool:
            if len(selected) >= limit:
                return
            if _is_redundant(cue, selected):
                continue
            selected.append(
                FollowupCue(
                    query=cue.query,
                    kind=cue.kind,
                    score=cue.score,
                    sources=list(cue.sources),
                )
            )

    xref_slots = max_followups - heading_reserve
    _take(xrefs, xref_slots)
    # Reserved slots prefer compact register-style headings (e.g. TIMING0)
    # that do not already appear as a cross-reference.
    _take(ident_headings, max_followups)
    _take(other_headings, max_followups)
    if len(selected) < max_followups:
        _take(cues, max_followups)
    return selected[:max_followups]


def _reason_for(cue: FollowupCue) -> str:
    sources = cue.sources[:3]
    cited = "; ".join(sources) if sources else "first-pack evidence"
    return f"{cue.kind} {cue.query} appeared in {cited}"


def _new_retrieved(packed: PackedContext, seen_ids: set[str]) -> list[PackedItem]:
    new: list[PackedItem] = []
    for item in packed.items:
        if item.chunk_id in seen_ids:
            continue
        new.append(item)
    return new


def _new_memory(packed: PackedContext, seen_mem: set[str]) -> list[Any]:
    new = []
    for item in packed.memory_items:
        ident = getattr(item, "item_id", None) or _citation_of(item)
        if ident in seen_mem:
            continue
        new.append(item)
    return new


@dataclass
class FetchStep:
    step: int
    query: str
    reason: str
    cues: list[FollowupCue]
    packed: PackedContext
    new_items: list[PackedItem]
    new_memory_items: list[Any] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "query": self.query,
            "reason": self.reason,
            "cues": [
                {"query": cue.query, "kind": cue.kind, "score": round(cue.score, 3), "sources": cue.sources}
                for cue in self.cues
            ],
            "input_budget": self.packed.input_budget,
            "retrieved_budget": self.packed.retrieved_budget,
            "packed_tokens": self.packed.packed_tokens,
            "unused_retrieved_tokens": self.packed.unused_retrieved_tokens,
            "packed_items": len(self.packed.items),
            "new_items": len(self.new_items),
            "citations": [item.citation for item in self.packed.items],
            "new_citations": [item.citation for item in self.new_items],
            "packed_memory_tokens": self.packed.packed_memory_tokens,
            "packed_memory_items": len(self.packed.memory_items),
            "new_memory_items": len(self.new_memory_items),
            "memory_citations": [item.citation for item in self.packed.memory_items],
            "new_memory_citations": [item.citation for item in self.new_memory_items],
        }


@dataclass
class StepwiseContext:
    original_query: str
    steps: list[FetchStep]
    cues: list[FollowupCue] = field(default_factory=list)

    @property
    def first(self) -> PackedContext:
        return self.steps[0].packed

    def trail(self) -> list[dict[str, Any]]:
        return [step.summary() for step in self.steps]

    def all_new_followup_items(self) -> list[PackedItem]:
        items: list[PackedItem] = []
        for step in self.steps[1:]:
            items.extend(step.new_items)
        return items

    def summary(self) -> dict[str, Any]:
        first = self.first
        follow_items = self.all_new_followup_items()
        return {
            "original_query": self.original_query,
            "input_budget": first.input_budget,
            "retrieved_budget": first.retrieved_budget,
            "reserved_memory_tokens": first.reserved_memory_tokens,
            "reserved_instruction_tokens": first.reserved_instruction_tokens,
            "output_reserve_tokens": first.output_reserve_tokens,
            "steps": len(self.steps),
            "followups": max(0, len(self.steps) - 1),
            "first_packed_items": len(first.items),
            "first_packed_tokens": first.packed_tokens,
            "new_followup_items": len(follow_items),
            "cues": [
                {"query": cue.query, "kind": cue.kind, "score": round(cue.score, 3), "sources": cue.sources}
                for cue in self.cues
            ],
            "trail": self.trail(),
        }

    def to_record(self) -> dict[str, Any]:
        rec = self.summary()
        rec["first"] = self.first.to_record()
        rec["steps"] = []
        for step in self.steps:
            row = step.summary()
            row["packed"] = step.packed.to_record()
            row["new_items"] = [asdict(item) for item in step.new_items]
            row["new_memory_items"] = [asdict(item) for item in step.new_memory_items]
            rec["steps"].append(row)
        return rec


def pack_context_stepwise(
    store: ChunkStore,
    query: str,
    *,
    input_budget: int | None = None,
    retrieved_budget: int | None = None,
    memory_budget: int | None = None,
    instruction_budget: int | None = None,
    tier: str | None = None,
    max_tier: str | None = None,
    candidate_k: int = DEFAULT_CANDIDATE_K,
    diversify_types: bool = True,
    memory_store: MemoryStore | None = None,
    memory_k: int = 32,
    max_followups: int = DEFAULT_MAX_FOLLOWUPS,
    log_sources: Iterable[Any] | None = None,
    entrypoint: str = "stepwise",
    accounting: bool | None = None,
    accounting_path: Any = None,
    task_id: str | None = None,
    task_store: Any = None,
) -> StepwiseContext:
    """Run the first pack, then bounded follow-up packs from its evidence.

    The first pack is exactly `pack_context` for `query` with the same budgets.
    Follow-up packs also use those per-pack budgets; they are not merged into a
    larger window and do not raise the 20K / 32K / 64K defaults.
    Failure logs (debug tier) go into the first pack's log bucket only;
    follow-up packs do not repeat them. A stage 6 task_id likewise
    counts one task round on the first pack only; follow-ups are
    evidence fetches within that round, not new rounds.
    """
    if not (query or "").strip():
        raise ValueError("pack_context_stepwise requires a query")
    if max_followups < 0:
        raise ValueError("max_followups must be >= 0")

    pack_kwargs = dict(
        input_budget=input_budget,
        retrieved_budget=retrieved_budget,
        memory_budget=memory_budget,
        instruction_budget=instruction_budget,
        tier=tier,
        max_tier=max_tier,
        candidate_k=candidate_k,
        diversify_types=diversify_types,
        memory_store=memory_store,
        memory_k=memory_k,
        entrypoint=entrypoint,
        accounting=accounting,
        accounting_path=accounting_path,
    )
    first = pack_context(store, query=query, log_sources=log_sources,
                         task_id=task_id, task_store=task_store, **pack_kwargs)
    steps = [
        FetchStep(
            step=1,
            query=query,
            reason="original query",
            cues=[],
            packed=first,
            new_items=list(first.items),
            new_memory_items=list(first.memory_items),
        )
    ]
    cues = extract_followup_cues(first, query)
    followups = select_followup_queries(cues, max_followups=max_followups)
    seen_ids = {item.chunk_id for item in first.items}
    seen_mem = {
        (getattr(item, "item_id", None) or _citation_of(item)) for item in first.memory_items
    }

    for offset, cue in enumerate(followups, start=2):
        packed = pack_context(store, query=cue.query, **pack_kwargs)
        new_items = _new_retrieved(packed, seen_ids)
        new_mem = _new_memory(packed, seen_mem)
        for item in new_items:
            seen_ids.add(item.chunk_id)
        for item in new_mem:
            seen_mem.add(getattr(item, "item_id", None) or _citation_of(item))
        steps.append(
            FetchStep(
                step=offset,
                query=cue.query,
                reason=_reason_for(cue),
                cues=[cue],
                packed=packed,
                new_items=new_items,
                new_memory_items=new_mem,
            )
        )

    return StepwiseContext(original_query=query, steps=steps, cues=cues)
