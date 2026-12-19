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
    from .log_bucket import DroppedLogItem, PackedLogItem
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

# --- Budget tiers (stage 1 resolution; stage 4 fills the debug log bucket) ---
# Default behaviour is unchanged: no tier means the lookup numbers above and
# the bare-budget 64K cap. Only an explicit debug tier may exceed 64K, and no
# configuration may exceed the 128K hard top.
HARD_MAX_INPUT_BUDGET = 128_000
INSTRUCTION_BUDGET_FLOOR = 4_000
DEFAULT_TIER = "lookup"


@dataclass(frozen=True)
class TierSpec:
    name: str
    input_budget: int
    retrieved_budget: int
    memory_budget: int
    instruction_budget: int
    log_budget: int
    output_reserve_tokens: int


TIERS: dict[str, TierSpec] = {
    "lookup": TierSpec("lookup", 32_000, 20_000, 6_000, 6_000, 0, 8_000),
    "locate": TierSpec("locate", 64_000, 44_000, 10_000, 10_000, 0, 8_000),
    "debug": TierSpec("debug", 128_000, 64_000, 16_000, 16_000, 32_000, 16_000),
}
_TIER_ORDER = {name: i for i, name in enumerate(TIERS)}


@dataclass(frozen=True)
class TierResolution:
    """Effective budgets after tier, cap and override resolution.

    ``tier_capped`` marks a downgrade to ``max_tier``; ``budget_clamped``
    marks an explicit input budget above the effective cap. Neither is
    silent: both surface in ``PackedContext.summary()``.
    """

    tier: str
    requested_tier: str
    input_budget: int
    retrieved_budget: int
    memory_budget: int
    instruction_budget: int
    log_budget: int
    output_reserve_tokens: int
    tier_capped: bool = False
    budget_clamped: bool = False
    requested_input_budget: int | None = None


def _tier_spec(name: str) -> TierSpec:
    try:
        return TIERS[name]
    except (KeyError, TypeError):
        raise ValueError(
            f"unknown budget tier: {name!r} (expected one of {sorted(TIERS)})"
        ) from None


def resolve_tier(
    tier: str | None = None,
    input_budget: int | None = None,
    *,
    max_tier: str | None = None,
    retrieved_budget: int | None = None,
    memory_budget: int | None = None,
    instruction_budget: int | None = None,
    log_budget: int | None = None,
) -> TierResolution:
    """Resolve a tier (default lookup) plus optional budget/bucket overrides.

    - No tier and no budget: lookup defaults, identical to today.
    - Tier only: the tier table.
    - Tier plus budget: budget caps the total; buckets scale by tier ratios
      with the instruction floor. A budget above the tier total is clamped
      to the tier total and marked, never silently honoured.
    - ``max_tier`` caps the effective tier (site ceiling); a higher request
      downgrades and is marked ``tier_capped`` instead of erroring.
    - The 128K hard top cannot be exceeded by any combination.
    """
    requested = tier if tier is not None else DEFAULT_TIER
    spec = _tier_spec(requested)
    tier_capped = False
    if max_tier is not None:
        cap_spec = _tier_spec(max_tier)
        if _TIER_ORDER[spec.name] > _TIER_ORDER[cap_spec.name]:
            spec = cap_spec
            tier_capped = True
    if input_budget is not None and input_budget < 1:
        raise ValueError("input_budget must be positive")
    budget_clamped = False
    total = spec.input_budget
    if input_budget is not None:
        if input_budget > spec.input_budget:
            budget_clamped = True
        total = min(input_budget, spec.input_budget, HARD_MAX_INPUT_BUDGET)
    if total == spec.input_budget:
        retrieved, memory, instruction, log = (
            spec.retrieved_budget, spec.memory_budget,
            spec.instruction_budget, spec.log_budget,
        )
    else:
        scale = total / spec.input_budget
        memory = int(spec.memory_budget * scale)
        log = int(spec.log_budget * scale)
        instruction = max(int(spec.instruction_budget * scale),
                          min(INSTRUCTION_BUDGET_FLOOR, total))
        retrieved = max(total - memory - instruction - log, 0)
    if memory_budget is not None:
        memory = memory_budget
    if instruction_budget is not None:
        instruction = instruction_budget
    if log_budget is not None:
        log = log_budget
    if retrieved_budget is not None:
        retrieved = retrieved_budget
    elif any(v is not None for v in (memory_budget, instruction_budget, log_budget)):
        retrieved = max(total - memory - instruction - log, 0)
    return TierResolution(
        tier=spec.name, requested_tier=requested, input_budget=total,
        retrieved_budget=retrieved, memory_budget=memory,
        instruction_budget=instruction, log_budget=log,
        output_reserve_tokens=spec.output_reserve_tokens,
        tier_capped=tier_capped, budget_clamped=budget_clamped,
        requested_input_budget=input_budget,
    )


def resolve_budgets(
    input_budget: int | None = None,
    retrieved_budget: int | None = None,
    memory_budget: int | None = None,
    instruction_budget: int | None = None,
    *,
    tier: str | None = None,
    max_tier: str | None = None,
) -> tuple[int, int, int, int]:
    """Return (input_budget, retrieved, memory, instruction).

    Without ``tier`` this is the legacy path, unchanged: default 32K,
    bare budgets capped at 64K, un-overridden buckets scale 20/6/6 of 32.
    With ``tier`` the tier table applies (only debug may exceed 64K);
    use ``resolve_tier`` when the log bucket or clamp/cap markers matter.
    The output reserve is not part of these numbers.
    """
    if tier is not None or max_tier is not None:
        r = resolve_tier(
            tier, input_budget, max_tier=max_tier,
            retrieved_budget=retrieved_budget, memory_budget=memory_budget,
            instruction_budget=instruction_budget,
        )
        return r.input_budget, r.retrieved_budget, r.memory_budget, r.instruction_budget
    if input_budget is None:
        input_budget = DEFAULT_INPUT_BUDGET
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
    tier: str = DEFAULT_TIER
    requested_tier: str = DEFAULT_TIER
    tier_capped: bool = False
    budget_clamped: bool = False
    requested_input_budget: int | None = None
    reserved_log_tokens: int = 0
    packed_log_tokens: int = 0
    unused_log_tokens: int = 0
    log_truncated: bool = False
    log_items: list[PackedLogItem] = field(default_factory=list)
    dropped_log: list[DroppedLogItem] = field(default_factory=list)
    log_text: str = ""
    # Stage 5 observe-only accounting outcome; never affects the pack.
    accounting_recorded: bool = False
    accounting_warning: str | None = None
    # Stage 6 task accounting + A5 stop state after this round.
    task_id: str | None = None
    task_round: int | None = None
    task_summary_text: str = ""
    task_summary_tokens: int = 0
    task_usage: dict[str, Any] | None = None
    # Stop summary when this round reached a limit (next round will be
    # refused at the boundary); None while the task may continue.
    task_stop_summary: dict[str, Any] | None = None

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
            "tier": self.tier,
            "requested_tier": self.requested_tier,
            "tier_capped": self.tier_capped,
            "budget_clamped": self.budget_clamped,
            "requested_input_budget": self.requested_input_budget,
            "reserved_log_tokens": self.reserved_log_tokens,
            "packed_log_tokens": self.packed_log_tokens,
            "unused_log_tokens": self.unused_log_tokens,
            "packed_log_items": len(self.log_items),
            "dropped_log": len(self.dropped_log),
            "log_truncated": self.log_truncated,
            "dropped_log_items": [asdict(d) for d in self.dropped_log],
            "accounting_recorded": self.accounting_recorded,
            "accounting_warning": self.accounting_warning,
            "packed_instruction_tokens": self.task_summary_tokens,
            "task_id": self.task_id,
            "task_round": self.task_round,
            "task_summary_tokens": self.task_summary_tokens,
            "task_usage": self.task_usage,
            "task_stop_summary": self.task_stop_summary,
        }

    def to_record(self) -> dict[str, Any]:
        rec = self.summary()
        rec["items"] = [asdict(item) for item in self.items]
        rec["text"] = self.text
        rec["memory_items"] = [asdict(item) for item in self.memory_items]
        rec["memory_text"] = self.memory_text
        rec["log_items"] = [asdict(item) for item in self.log_items]
        rec["log_text"] = self.log_text
        rec["task_summary_text"] = self.task_summary_text
        return rec


def _pack_context_impl(
    store: ChunkStore,
    query: str = "",
    *,
    chunks: Iterable[Chunk | str] | None = None,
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
    log_sources: Iterable[Any] | None = None,
    entrypoint: str = "library",
    accounting: bool | None = None,
    accounting_path: Any = None,
    task_id: str | None = None,
    task_store: Any = None,
    _round_reservation: Any = None,
) -> PackedContext:
    """Retrieve (unless an explicit chunk list is the only input) and pack to budget.

    The instruction bucket stays reserved and empty here. When `memory_store` is
    given, the reserved memory bucket is filled from verification memory (never
    beyond that budget). Retrieved packing is unchanged.

    Stage 4: `log_sources` (log file paths, log-text dicts, or memory item
    ids/items) fill the debug tier's failure-log bucket, separately
    accounted from memory. Logs require an explicit debug request; a site
    max_tier downgrade drops them with an explicit marker instead of
    failing the pack. Raw waveforms are rejected.

    Stage 5: one observe-only accounting record per pack (see
    ingest.accounting; VERIF_ACCOUNTING=off disables). Accounting never
    changes the pack result; a write failure surfaces as
    summary()["accounting_warning"] instead of failing the pack.

    Stage 6 + A5: with `task_id`, the bounded task-state summary (at
    most 1/3 of the instruction bucket, design 10.3) is returned as
    task_summary_text for the harness instruction bucket, and this
    pack is recorded as one task round. Stop enforcement (debug-loop
    design section 5) judges before the round starts: the wrapper
    reserves the round under lock and a stopped task refuses the pack
    with budget_exhausted (reason + stop summary) instead of packing.
    When this round reaches a limit, task_stop_summary carries the
    graceful-stop summary for the boundary. With stop enforcement
    disabled (VERIF_STOP_ENABLED=off / [stop] enabled=false) behaviour
    is exactly stage-6 observe-only. An unknown/invalid task_id is an
    explicit error before packing. `task_store` is a TaskStore or a
    tasks directory; default data/tasks/.
    """
    if not query and chunks is None:
        raise ValueError("pack_context requires a query or an explicit chunk list")

    task_state = None
    store_obj = None
    if task_id is not None:
        from .tasks import TaskStore

        store_obj = task_store if hasattr(task_store, "get") else TaskStore(task_store)
        # Reservation state is post-judge; fall back to a plain read
        # for direct impl callers (wrapper always reserves first).
        task_state = (_round_reservation["state"]
                      if _round_reservation else store_obj.get(task_id))

    if tier is not None or max_tier is not None:
        resolution = resolve_tier(
            tier, input_budget, max_tier=max_tier,
            retrieved_budget=retrieved_budget, memory_budget=memory_budget,
            instruction_budget=instruction_budget,
        )
    else:
        # Legacy bare-budget path: same numbers as before, but a clamp above
        # 64K is now marked in the summary instead of silent.
        requested = input_budget
        total, retrieved_cap, memory_cap, instruction_cap = resolve_budgets(
            input_budget,
            retrieved_budget=retrieved_budget,
            memory_budget=memory_budget,
            instruction_budget=instruction_budget,
        )
        resolution = TierResolution(
            tier=DEFAULT_TIER, requested_tier=DEFAULT_TIER,
            input_budget=total, retrieved_budget=retrieved_cap,
            memory_budget=memory_cap, instruction_budget=instruction_cap,
            log_budget=0, output_reserve_tokens=OUTPUT_RESERVE_TOKENS,
            budget_clamped=requested is not None and requested > MAX_INPUT_BUDGET,
            requested_input_budget=requested,
        )
    log_source_list = list(log_sources) if log_sources else []
    if log_source_list and resolution.requested_tier != "debug":
        raise ValueError(
            "failure-log bucket requires tier='debug' "
            f"(requested tier: {resolution.requested_tier}); "
            "lookup/locate keep logs in the memory bucket via memory_ingest_log"
        )
    input_budget = resolution.input_budget
    retrieved_cap = resolution.retrieved_budget
    memory_cap = resolution.memory_budget
    instruction_cap = resolution.instruction_budget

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

    packed_log_tokens = 0
    log_items: list[PackedLogItem] = []
    dropped_log: list[DroppedLogItem] = []
    log_truncated = False
    log_text = ""
    if log_source_list:
        from .log_bucket import pack_log_bucket

        bucket = pack_log_bucket(
            log_source_list, resolution.log_budget, memory_store=memory_store
        )
        packed_log_tokens = bucket.packed_tokens
        log_items = bucket.items
        dropped_log = bucket.dropped
        log_truncated = bucket.truncated
        log_text = bucket.text

    result = PackedContext(
        query=query,
        items=items,
        packed_tokens=packed_tokens,
        retrieved_budget=retrieved_cap,
        unused_retrieved_tokens=max(retrieved_cap - packed_tokens, 0),
        reserved_memory_tokens=memory_cap,
        reserved_instruction_tokens=instruction_cap,
        input_budget=input_budget,
        output_reserve_tokens=resolution.output_reserve_tokens,
        dropped=dropped,
        by_source_type=dict(by_type),
        text=packed_text,
        packed_memory_tokens=packed_memory_tokens,
        unused_memory_tokens=max(memory_cap - packed_memory_tokens, 0),
        memory_items=memory_items,
        dropped_memory=dropped_memory,
        memory_by_type=memory_by_type,
        memory_text=memory_text,
        tier=resolution.tier,
        requested_tier=resolution.requested_tier,
        tier_capped=resolution.tier_capped,
        budget_clamped=resolution.budget_clamped,
        requested_input_budget=resolution.requested_input_budget,
        reserved_log_tokens=resolution.log_budget,
        packed_log_tokens=packed_log_tokens,
        unused_log_tokens=max(resolution.log_budget - packed_log_tokens, 0),
        log_truncated=log_truncated,
        log_items=log_items,
        dropped_log=dropped_log,
        log_text=log_text,
    )
    if task_state is not None:
        from .tasks import DEFAULT_STOP_LIMITS, task_summary_text

        summary_cap = max(instruction_cap // 3, 1)
        result.task_id = task_state["task_id"]
        result.task_summary_text = task_summary_text(
            task_state, summary_cap,
            getattr(store_obj, "stop_limits", None)
            or DEFAULT_STOP_LIMITS)
        result.task_summary_tokens = estimate_tokens(result.task_summary_text)
        packed_total = (result.packed_tokens + result.packed_memory_tokens
                        + result.packed_log_tokens + result.task_summary_tokens)
        updated = store_obj.record_round(
            task_state["task_id"], tier=result.tier,
            packed_tokens=packed_total, entrypoint=entrypoint,
            reservation=_round_reservation)
        result.task_round = updated["usage"]["rounds"]
        result.task_usage = updated["usage"]
        stop = updated.get("stop") or {}
        if stop.get("stopped"):
            result.task_stop_summary = stop.get("summary")
    from .accounting import record_pack

    recorded, warning = record_pack(
        result.summary(), entrypoint,
        enabled=accounting, path=accounting_path,
    )
    result.accounting_recorded = recorded
    result.accounting_warning = warning
    return result


def pack_context(store: ChunkStore, query: str = "", **kwargs: Any) -> PackedContext:
    """Pack context; with task_id, judge + reserve the round first (A5).

    The reservation is the H5 atomic judge-and-charge point: a stopped
    task raises BudgetExhaustedError (budget_exhausted + stop summary)
    before any packing, and parallel packs cannot double-spend the
    last round. A pack that fails before recording releases its slot.
    All other arguments are _pack_context_impl's (see its docstring).
    """
    task_id = kwargs.get("task_id")
    if task_id is None:
        return _pack_context_impl(store, query, **kwargs)
    from .tasks import TaskStore

    task_store = kwargs.get("task_store")
    store_obj = (task_store if hasattr(task_store, "get")
                 else TaskStore(task_store))
    kwargs["task_store"] = store_obj
    reservation = store_obj.reserve_round(task_id)
    try:
        return _pack_context_impl(store, query,
                                  _round_reservation=reservation, **kwargs)
    except BaseException:
        store_obj.release_round(task_id, reservation)
        raise
