"""Pack retrieved chunks into a fixed token budget, with a citation on every item.

Single-shot packing lives here. When one 20K pack is not enough, use
`ingest.stepwise.pack_context_stepwise` to derive follow-up queries from
the first pack's cited evidence. Do not raise the default budgets or stuff
unrelated slices into this first pack.
"""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:
    from .memory import MemoryStore, PackedMemoryItem, DroppedMemory

from .chunk import Chunk, estimate_tokens
from .store import ChunkStore

DEFAULT_INPUT_BUDGET = 32_000
MAX_INPUT_BUDGET = 64_000
OUTPUT_RESERVE_TOKENS = 8_000
# Default split of the input budget: 20K retrieved / 6K memory / 6K instructions at 32K.
RETRIEVED_NUM = 20
MEMORY_NUM = 6
INSTRUCTION_NUM = 6
BUDGET_DENOM = 32
DEFAULT_CANDIDATE_K = 128
_ITEM_SEP = "\n\n"


def resolve_budgets(
    input_budget: int = DEFAULT_INPUT_BUDGET,
    retrieved_budget: int | None = None,
    memory_budget: int | None = None,
    instruction_budget: int | None = None,
) -> tuple[int, int, int, int]:
    """Return (input_budget, retrieved, memory, instruction) after the 64K cap.

    Un-overridden buckets scale with the input budget (20/6/6 of 32). The 8K
    output reserve is not part of these numbers and must not be consumed here.
    """
    if input_budget > MAX_INPUT_BUDGET:
        input_budget = MAX_INPUT_BUDGET
    if input_budget < 1:
        raise ValueError("input_budget must be positive")
    memory = memory_budget if memory_budget is not None else input_budget * MEMORY_NUM // BUDGET_DENOM
    instruction = (
        instruction_budget
        if instruction_budget is not None
        else input_budget * INSTRUCTION_NUM // BUDGET_DENOM
    )
    if retrieved_budget is not None:
        retrieved = retrieved_budget
    else:
        retrieved = input_budget - memory - instruction
        if retrieved < 0:
            retrieved = 0
    return input_budget, retrieved, memory, instruction


def format_packed_item(chunk: Chunk) -> str:
    title = chunk.title or ""
    return (
        f"citation: {chunk.citation()}\n"
        f"source_type: {chunk.source_type}\n"
        f"title: {title}\n"
        f"\n"
        f"{chunk.text}"
    )


def diversify(ranked: Sequence[Chunk]) -> list[Chunk]:
    """Round-robin across source types, keeping score order within each type.

    The type of the top hit goes first, then other types in first-appearance
    order, so the best match stays first while spec / rtl / testbench all get
    an early slot when candidates exist.
    """
    by_type: OrderedDict[str, list[Chunk]] = OrderedDict()
    for chunk in ranked:
        by_type.setdefault(chunk.source_type, []).append(chunk)
    out: list[Chunk] = []
    while any(by_type.values()):
        for source_type in list(by_type.keys()):
            bucket = by_type[source_type]
            if bucket:
                out.append(bucket.pop(0))
    return out


def _resolve_candidates(
    store: ChunkStore,
    query: str,
    chunks: Iterable[Chunk | str] | None,
    candidate_k: int,
) -> tuple[list[Chunk], list["DroppedChunk"]]:
    dropped: list[DroppedChunk] = []
    explicit: list[Chunk] = []
    if chunks is not None:
        for item in chunks:
            if isinstance(item, Chunk):
                explicit.append(item)
                continue
            found = store.get(str(item))
            if found is None:
                dropped.append(
                    DroppedChunk(chunk_id=str(item), reason="not found", tokens=0, citation="")
                )
            else:
                explicit.append(found)

    searched: list[Chunk] = []
    if query:
        searched = [chunk for _, chunk in store.search(query, k=candidate_k)]

    if explicit and not query:
        return explicit, dropped

    seen: set[str] = set()
    out: list[Chunk] = []
    for chunk in searched + explicit:
        if chunk.chunk_id in seen:
            continue
        seen.add(chunk.chunk_id)
        out.append(chunk)
    return out, dropped


@dataclass
class PackedItem:
    chunk_id: str
    citation: str
    source_type: str
    title: str
    text: str
    tokens: int
    path: str
    start_line: int
    end_line: int

    @classmethod
    def from_chunk(cls, chunk: Chunk, tokens: int) -> "PackedItem":
        return cls(
            chunk_id=chunk.chunk_id,
            citation=chunk.citation(),
            source_type=chunk.source_type,
            title=chunk.title,
            text=chunk.text,
            tokens=tokens,
            path=chunk.path,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
        )


@dataclass
class DroppedChunk:
    chunk_id: str
    reason: str
    tokens: int
    citation: str


@dataclass
class PackedContext:
    query: str
    items: list[PackedItem]
    packed_tokens: int
    retrieved_budget: int
    unused_retrieved_tokens: int
    reserved_memory_tokens: int
    reserved_instruction_tokens: int
    input_budget: int
    output_reserve_tokens: int
    dropped: list[DroppedChunk]
    by_source_type: dict[str, dict[str, int]]
    text: str = ""
    packed_memory_tokens: int = 0
    unused_memory_tokens: int = 0
    memory_items: list[PackedMemoryItem] = field(default_factory=list)
    dropped_memory: list[DroppedMemory] = field(default_factory=list)
    memory_by_type: dict[str, dict[str, int]] = field(default_factory=dict)
    memory_text: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "input_budget": self.input_budget,
            "retrieved_budget": self.retrieved_budget,
            "reserved_memory_tokens": self.reserved_memory_tokens,
            "reserved_instruction_tokens": self.reserved_instruction_tokens,
            "output_reserve_tokens": self.output_reserve_tokens,
            "packed_tokens": self.packed_tokens,
            "unused_retrieved_tokens": self.unused_retrieved_tokens,
            "packed_items": len(self.items),
            "dropped": len(self.dropped),
            "by_source_type": self.by_source_type,
            "dropped_chunks": [asdict(d) for d in self.dropped],
            "packed_memory_tokens": self.packed_memory_tokens,
            "unused_memory_tokens": self.unused_memory_tokens,
            "packed_memory_items": len(self.memory_items),
            "dropped_memory": len(self.dropped_memory),
            "memory_by_type": self.memory_by_type,
            "dropped_memory_items": [asdict(d) for d in self.dropped_memory],
        }

    def to_record(self) -> dict[str, Any]:
        rec = self.summary()
        rec["items"] = [asdict(item) for item in self.items]
        rec["text"] = self.text
        rec["memory_items"] = [asdict(item) for item in self.memory_items]
        rec["memory_text"] = self.memory_text
        return rec


def pack_context(
    store: ChunkStore,
    query: str = "",
    *,
    chunks: Iterable[Chunk | str] | None = None,
    input_budget: int = DEFAULT_INPUT_BUDGET,
    retrieved_budget: int | None = None,
    memory_budget: int | None = None,
    instruction_budget: int | None = None,
    candidate_k: int = DEFAULT_CANDIDATE_K,
    diversify_types: bool = True,
    memory_store: MemoryStore | None = None,
    memory_k: int = 32,
) -> PackedContext:
    """Retrieve (unless an explicit chunk list is the only input) and pack to budget.

    The instruction bucket stays reserved and empty here. When `memory_store` is
    given, the reserved memory bucket is filled from verification memory (never
    beyond that budget). Retrieved packing is unchanged.
    """
    if not query and chunks is None:
        raise ValueError("pack_context requires a query or an explicit chunk list")

    input_budget, retrieved_cap, memory_cap, instruction_cap = resolve_budgets(
        input_budget,
        retrieved_budget=retrieved_budget,
        memory_budget=memory_budget,
        instruction_budget=instruction_budget,
    )

    candidates, dropped = _resolve_candidates(store, query, chunks, candidate_k)
    if diversify_types and (query or not chunks):
        candidates = diversify(candidates)

    items: list[PackedItem] = []
    packed_text = ""
    packed_tokens = 0
    for chunk in candidates:
        block = format_packed_item(chunk)
        block_tokens = estimate_tokens(block)
        if packed_text:
            candidate_text = packed_text + _ITEM_SEP + block
        else:
            candidate_text = block
        cost = estimate_tokens(candidate_text)
        if cost <= retrieved_cap:
            packed_text = candidate_text
            packed_tokens = cost
            items.append(PackedItem.from_chunk(chunk, block_tokens))
        else:
            dropped.append(
                DroppedChunk(
                    chunk_id=chunk.chunk_id,
                    reason="over budget",
                    tokens=block_tokens,
                    citation=chunk.citation(),
                )
            )

    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "tokens": 0})
    for item in items:
        by_type[item.source_type]["count"] += 1
        by_type[item.source_type]["tokens"] += item.tokens

    packed_memory_tokens = 0
    memory_items: list[PackedMemoryItem] = []
    dropped_memory: list[DroppedMemory] = []
    memory_by_type: dict[str, dict[str, int]] = {}
    memory_text = ""
    if memory_store is not None:
        from .memory import pack_memory

        packed_mem = pack_memory(
            memory_store,
            query=query,
            budget=memory_cap,
            candidate_k=memory_k,
        )
        packed_memory_tokens = packed_mem.packed_tokens
        memory_items = packed_mem.items
        dropped_memory = packed_mem.dropped
        memory_by_type = packed_mem.by_type
        memory_text = packed_mem.text

    return PackedContext(
        query=query,
        items=items,
        packed_tokens=packed_tokens,
        retrieved_budget=retrieved_cap,
        unused_retrieved_tokens=max(retrieved_cap - packed_tokens, 0),
        reserved_memory_tokens=memory_cap,
        reserved_instruction_tokens=instruction_cap,
        input_budget=input_budget,
        output_reserve_tokens=OUTPUT_RESERVE_TOKENS,
        dropped=dropped,
        by_source_type=dict(by_type),
        text=packed_text,
        packed_memory_tokens=packed_memory_tokens,
        unused_memory_tokens=max(memory_cap - packed_memory_tokens, 0),
        memory_items=memory_items,
        dropped_memory=dropped_memory,
        memory_by_type=memory_by_type,
        memory_text=memory_text,
    )
