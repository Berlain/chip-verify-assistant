"""Tool implementations: thin wrappers around ingest/pack/memory. No model calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ingest.logs import LOG_KINDS, classify_parsed_log, ingest_log, parse_log, search_similar_failures
from ingest.memory import MEMORY_TYPES, MemoryStore
from ingest.accounting import accounting_enabled, accounting_path
from ingest.budget_config import BudgetConfig, resolve_budget_config
from ingest.pack import (
    DEFAULT_CANDIDATE_K,
    HARD_MAX_INPUT_BUDGET,
    MAX_INPUT_BUDGET,
    OUTPUT_RESERVE_TOKENS,
    TIERS,
    pack_context,
    resolve_budgets,
    resolve_tier,
)
from ingest.stepwise import DEFAULT_MAX_FOLLOWUPS, pack_context_stepwise
from ingest.tasks import TaskStore
from ingest.store import ChunkStore

from .pack_export import ASSEMBLY_ORDER, export_pack
from .paths import (
    index_path,
    memory_path,
    project_root,
    registry_path,
    simrun_path,
    tasks_path,
)


def _accounting_info() -> dict[str, Any]:
    """Stage 5 observe-only accounting state for get_budget."""
    try:
        return {"enabled": accounting_enabled(), "path": str(accounting_path()),
                "observe_only": True}
    except ValueError as exc:  # misconfiguration is reported, not hidden
        return {"enabled": None, "error": str(exc), "observe_only": True}


def _tags(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def _citation_of(obj: Any) -> str:
    value = getattr(obj, "citation", "")
    return value() if callable(value) else (value or "")


def _cite_chunk(chunk, score: float | None = None) -> dict[str, Any]:
    rec = {
        "citation": _citation_of(chunk),
        "source_type": chunk.source_type,
        "title": chunk.title,
        "path": chunk.path,
        "start_line": chunk.start_line,
        "end_line": chunk.end_line,
        "tokens": chunk.tokens,
        "chunk_id": chunk.chunk_id,
    }
    if score is not None:
        rec["score"] = round(float(score), 4)
    return rec


def _cite_memory(item, score: float | None = None) -> dict[str, Any]:
    rec = {
        "citation": _citation_of(item),
        "memory_type": getattr(item, "memory_type", None),
        "title": item.title,
        "path": item.path,
        "start_line": item.start_line,
        "end_line": item.end_line,
        "tokens": item.tokens,
    }
    item_id = getattr(item, "item_id", None) or getattr(item, "chunk_id", None)
    if item_id:
        rec["item_id"] = item_id
    if score is not None:
        rec["score"] = round(float(score), 4)
    return rec


def _log_sources(
    log_file: str | None = None,
    log_files: Any = None,
    log_text: str | None = None,
    log_item_ids: Any = None,
    log_kind: str = "auto",
) -> list[Any]:
    """Normalize MCP log inputs into pack_context log_sources."""
    sources: list[Any] = []
    files: list[str] = []
    if log_file:
        files.append(str(log_file))
    if log_files:
        if isinstance(log_files, str):
            files.append(log_files)
        else:
            files.extend(str(f) for f in log_files)
    for path in files:
        sources.append({"path": path, "kind": log_kind or "auto"})
    if log_text:
        sources.append({"text": str(log_text), "path": "log-text",
                        "kind": log_kind or "auto"})
    if log_item_ids:
        ids = [log_item_ids] if isinstance(log_item_ids, str) else list(log_item_ids)
        sources.extend({"item_id": str(i)} for i in ids)
    return sources


def _cite_log(item) -> dict[str, Any]:
    return {
        "citation": item.citation,
        "source": item.source,
        "title": item.title,
        "path": item.path,
        "start_line": item.start_line,
        "end_line": item.end_line,
        "tokens": item.tokens,
        "kind": item.kind,
        "segment": item.segment,
    }


class VerifTools:
    def __init__(
        self,
        *,
        root: Path | None = None,
        index: Path | None = None,
        memory: Path | None = None,
        tasks: Path | None = None,
        registry: Path | None = None,
        simrun_dir: Path | None = None,
    ) -> None:
        self.root = (root or project_root()).resolve()
        self.index = (index or index_path(self.root)).resolve()
        self.memory = (memory or memory_path(self.root)).resolve()
        self.tasks = (tasks or tasks_path(self.root)).resolve()
        self.registry = (registry or registry_path(self.root)).resolve()
        self.simrun_dir = (simrun_dir or simrun_path(self.root)).resolve()
        self._chunks: ChunkStore | None = None

    def _chunk_store(self) -> ChunkStore:
        if self._chunks is None:
            if not self.index.is_file():
                raise FileNotFoundError(f"chunk index not found: {self.index}")
            self._chunks = ChunkStore.load(self.index)
        return self._chunks

    def _memory_store(self) -> MemoryStore:
        return MemoryStore.load(self.memory)

    def _task_store(self) -> TaskStore:
        return TaskStore(self.tasks)

    def _stop_info(self) -> dict[str, Any]:
        """A5 stop-enforcement state for get_budget (config-driven)."""
        try:
            limits = self._task_store().stop_limits
        except ValueError as exc:  # misconfiguration reported, not hidden
            return {"dir": str(self.tasks), "enabled": None,
                    "error": str(exc)}
        return {"dir": str(self.tasks), **limits.to_record(),
                "observe_only": not limits.enabled,
                "check_tool": "task_check_stop",
                "resume": "human CLI only (not an MCP tool)"}

    def _budget_config(self, tier: str | None = None) -> BudgetConfig:
        """Stage 2 config layers with the MCP parameter on top.

        Priority: code default < configs/budget.toml < VERIF_BUDGET_TIER /
        VERIF_BUDGET_MAX_TIER < this call's ``tier``. Invalid tier names or
        config values raise BudgetConfigError naming the field. A tier above
        max_tier is downgraded by resolve_tier and marked tier_capped.
        """
        return resolve_budget_config(tier, parameter_name="tier")

    def get_budget(
        self,
        input_budget: int | None = None,
        retrieved_budget: int | None = None,
        memory_budget: int | None = None,
        instruction_budget: int | None = None,
        tier: str | None = None,
    ) -> dict[str, Any]:
        cfg = self._budget_config(tier)
        if cfg.tier is not None or cfg.max_tier is not None:
            r = resolve_tier(
                cfg.tier, input_budget, max_tier=cfg.max_tier,
                retrieved_budget=retrieved_budget,
                memory_budget=memory_budget,
                instruction_budget=instruction_budget,
            )
            input_budget = r.input_budget
            retrieved, memory, instruction = (
                r.retrieved_budget, r.memory_budget, r.instruction_budget)
            effective_tier, requested_tier = r.tier, r.requested_tier
            tier_capped, budget_clamped = r.tier_capped, r.budget_clamped
            log_budget, output_reserve = r.log_budget, r.output_reserve_tokens
        else:
            # Legacy bare-budget path, unchanged numbers (32K default,
            # 64K cap, 20/6/6 split) when nothing is configured.
            requested_budget = input_budget
            input_budget, retrieved, memory, instruction = resolve_budgets(
                input_budget,
                retrieved_budget=retrieved_budget,
                memory_budget=memory_budget,
                instruction_budget=instruction_budget,
            )
            effective_tier = requested_tier = cfg.default_tier
            tier_capped = False
            budget_clamped = (
                requested_budget is not None
                and requested_budget > MAX_INPUT_BUDGET)
            log_budget, output_reserve = 0, OUTPUT_RESERVE_TOKENS
        return {
            "input_budget": input_budget,
            "retrieved_budget": retrieved,
            "memory_budget": memory,
            "instruction_budget": instruction,
            "output_reserve_tokens": output_reserve,
            "max_input_budget": MAX_INPUT_BUDGET,
            "hard_max_input_budget": HARD_MAX_INPUT_BUDGET,
            "tier": effective_tier,
            "requested_tier": requested_tier,
            "tier_capped": tier_capped,
            "budget_clamped": budget_clamped,
            "log_budget": log_budget,
            "default_tier": cfg.default_tier,
            "max_tier": cfg.max_tier,
            "tier_source": cfg.tier_source,
            "max_tier_source": cfg.max_tier_source,
            "tiers": {
                name: {
                    "input_budget": spec.input_budget,
                    "retrieved_budget": spec.retrieved_budget,
                    "memory_budget": spec.memory_budget,
                    "instruction_budget": spec.instruction_budget,
                    "log_budget": spec.log_budget,
                    "output_reserve_tokens": spec.output_reserve_tokens,
                }
                for name, spec in TIERS.items()
            },
            "assembly_order": list(ASSEMBLY_ORDER),
            "accounting": _accounting_info(),
            "tasks": self._stop_info(),
            "notes": (
                "Budget tiers: lookup 32K (default, ~20K retrieved / 6K memory / "
                "6K instructions), locate 64K, debug 128K (the only tier above "
                "the bare-budget 64K cap; request it explicitly with tier). "
                "128K is a hard top no configuration can raise. Priority: code "
                "default < configs/budget.toml < VERIF_BUDGET_TIER / "
                "VERIF_BUDGET_MAX_TIER < the tier parameter; a request above "
                "max_tier downgrades and is marked tier_capped. The output "
                "reserve is not consumed by packing. qwen4-35b-A3B's official "
                "1M context does not change these budgets; do not fill that "
                "window. Stepwise follow-up packs are sent one at a time and "
                "never concatenated. Assemble messages stable-prefix first "
                "(see assembly_order) so vLLM prefix caching can reuse the "
                "prefix; the debug failure-log bucket (32K) sits after "
                "retrieved context and before the user question, filled via "
                "pack_context log_file/log_text/log_item_ids. This service "
                "does not call a model; the harness "
                "should send packed context plus its own instructions (within "
                "the instruction bucket) to local qwen4-35b-A3B."
            ),
            "index": str(self.index),
            "memory": str(self.memory),
            "memory_exists": self.memory.is_file(),
        }

    def search_chunks(self, query: str, k: int = 8) -> dict[str, Any]:
        if not (query or "").strip():
            raise ValueError("query is required")
        k = int(k) if k is not None else 8
        hits = self._chunk_store().search(query, k=k)
        return {
            "query": query,
            "k": k,
            "hits": [
                {**_cite_chunk(chunk, score), "preview": (chunk.text or "")[:240]}
                for score, chunk in hits
            ],
        }

    def pack_context(
        self,
        query: str,
        input_budget: int | None = None,
        k: int = DEFAULT_CANDIDATE_K,
        include_memory: bool = True,
        retrieved_budget: int | None = None,
        memory_budget: int | None = None,
        instruction_budget: int | None = None,
        include_text: bool = True,
        tier: str | None = None,
        log_file: str | None = None,
        log_files: Any = None,
        log_text: str | None = None,
        log_item_ids: Any = None,
        log_kind: str = "auto",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        if not (query or "").strip():
            raise ValueError("query is required")
        cfg = self._budget_config(tier)
        sources = _log_sources(log_file, log_files, log_text, log_item_ids, log_kind)
        mem_store = None
        if (include_memory or sources) and self.memory.is_file():
            mem_store = self._memory_store()
        result = pack_context(
            self._chunk_store(),
            query=query,
            input_budget=int(input_budget) if input_budget is not None else None,
            tier=cfg.tier,
            max_tier=cfg.max_tier,
            retrieved_budget=retrieved_budget,
            memory_budget=memory_budget,
            instruction_budget=instruction_budget,
            candidate_k=int(k) if k is not None else DEFAULT_CANDIDATE_K,
            memory_store=mem_store,
            log_sources=sources or None,
            entrypoint="mcp",
            task_id=task_id,
            task_store=self._task_store() if task_id else None,
        )
        out: dict[str, Any] = {
            "query": result.query,
            "input_budget": result.input_budget,
            "retrieved_budget": result.retrieved_budget,
            "packed_retrieved_tokens": result.packed_tokens,
            "unused_retrieved_tokens": result.unused_retrieved_tokens,
            "reserved_memory_tokens": result.reserved_memory_tokens,
            "packed_memory_tokens": result.packed_memory_tokens,
            "unused_memory_tokens": result.unused_memory_tokens,
            "reserved_instruction_tokens": result.reserved_instruction_tokens,
            "output_reserve_tokens": result.output_reserve_tokens,
            "packed_items": len(result.items),
            "dropped_retrieved": len(result.dropped),
            "packed_memory_items": len(result.memory_items),
            "dropped_memory": len(result.dropped_memory),
            "by_source_type": result.by_source_type,
            "memory_by_type": result.memory_by_type,
            "retrieved_citations": [_cite_chunk(item) for item in result.items],
            "memory_citations": [_cite_memory(item) for item in result.memory_items],
            "memory_attached": mem_store is not None,
            "tier": result.tier,
            "requested_tier": result.requested_tier,
            "tier_capped": result.tier_capped,
            "budget_clamped": result.budget_clamped,
            "requested_input_budget": result.requested_input_budget,
            "reserved_log_tokens": result.reserved_log_tokens,
            "packed_log_tokens": result.packed_log_tokens,
            "unused_log_tokens": result.unused_log_tokens,
            "packed_log_items": len(result.log_items),
            "dropped_log": len(result.dropped_log),
            "log_truncated": result.log_truncated,
            "accounting_recorded": result.accounting_recorded,
            "accounting_warning": result.accounting_warning,
            "task_id": result.task_id,
            "task_round": result.task_round,
            "task_summary_text": result.task_summary_text,
            "task_summary_tokens": result.task_summary_tokens,
            "task_usage": result.task_usage,
            "task_stop_summary": result.task_stop_summary,
            "log_citations": [_cite_log(item) for item in result.log_items],
            "dropped_log_items": [
                {"source": d.source, "reason": d.reason, "tokens": d.tokens,
                 "citation": d.citation}
                for d in result.dropped_log
            ],
            "assembly_order": list(ASSEMBLY_ORDER),
        }
        if include_text:
            exported = export_pack(
                query=result.query,
                retrieved_text=result.text or "",
                memory_text=result.memory_text or "",
                retrieved_citations=out["retrieved_citations"],
                memory_citations=out["memory_citations"],
                log_text=result.log_text or "",
                log_citations=out["log_citations"],
                task_summary_text=result.task_summary_text or "",
            )
            if exported is None:
                out["retrieved_text"] = result.text
                out["memory_text"] = result.memory_text
                out["log_text"] = result.log_text
            else:
                out.update(exported)
        return out

    def pack_context_stepwise(
        self,
        query: str,
        input_budget: int | None = None,
        k: int = DEFAULT_CANDIDATE_K,
        include_memory: bool = True,
        retrieved_budget: int | None = None,
        memory_budget: int | None = None,
        instruction_budget: int | None = None,
        include_text: bool = True,
        max_followups: int = DEFAULT_MAX_FOLLOWUPS,
        tier: str | None = None,
        log_file: str | None = None,
        log_files: Any = None,
        log_text: str | None = None,
        log_item_ids: Any = None,
        log_kind: str = "auto",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        if not (query or "").strip():
            raise ValueError("query is required")
        cfg = self._budget_config(tier)
        sources = _log_sources(log_file, log_files, log_text, log_item_ids, log_kind)
        mem_store = None
        if (include_memory or sources) and self.memory.is_file():
            mem_store = self._memory_store()
        result = pack_context_stepwise(
            self._chunk_store(),
            query=query,
            input_budget=int(input_budget) if input_budget is not None else None,
            tier=cfg.tier,
            max_tier=cfg.max_tier,
            retrieved_budget=retrieved_budget,
            memory_budget=memory_budget,
            instruction_budget=instruction_budget,
            candidate_k=int(k) if k is not None else DEFAULT_CANDIDATE_K,
            memory_store=mem_store,
            max_followups=int(max_followups) if max_followups is not None else DEFAULT_MAX_FOLLOWUPS,
            log_sources=sources or None,
            entrypoint="mcp-stepwise",
            task_id=task_id,
            task_store=self._task_store() if task_id else None,
        )
        out = result.summary()
        out["memory_attached"] = mem_store is not None
        out["assembly_order"] = list(ASSEMBLY_ORDER)
        first = result.first
        out["tier"] = first.tier
        out["requested_tier"] = first.requested_tier
        out["tier_capped"] = first.tier_capped
        out["budget_clamped"] = first.budget_clamped
        out["requested_input_budget"] = first.requested_input_budget
        out["reserved_log_tokens"] = first.reserved_log_tokens
        out["packed_log_tokens"] = first.packed_log_tokens
        out["unused_log_tokens"] = first.unused_log_tokens
        out["packed_log_items"] = len(first.log_items)
        out["dropped_log"] = len(first.dropped_log)
        out["log_truncated"] = first.log_truncated
        out["accounting_recorded"] = first.accounting_recorded
        out["accounting_warning"] = first.accounting_warning
        out["task_id"] = first.task_id
        out["task_round"] = first.task_round
        out["task_summary_text"] = first.task_summary_text
        out["task_summary_tokens"] = first.task_summary_tokens
        out["task_usage"] = first.task_usage
        out["task_stop_summary"] = first.task_stop_summary
        out["log_citations"] = [_cite_log(item) for item in first.log_items]
        trail = []
        for step in result.steps:
            row = step.summary()
            row["retrieved_citations"] = [_cite_chunk(item) for item in step.packed.items]
            row["new_retrieved_citations"] = [_cite_chunk(item) for item in step.new_items]
            row["memory_citations"] = [_cite_memory(item) for item in step.packed.memory_items]
            row["log_citations"] = [_cite_log(item) for item in step.packed.log_items]
            row["packed_log_tokens"] = step.packed.packed_log_tokens
            row["log_truncated"] = step.packed.log_truncated
            row["new_memory_citations"] = [_cite_memory(item) for item in step.new_memory_items]
            if include_text:
                exported = export_pack(
                    query=step.packed.query if getattr(step, "packed", None) else query,
                    retrieved_text=step.packed.text or "",
                    memory_text=step.packed.memory_text or "",
                    retrieved_citations=row["retrieved_citations"],
                    memory_citations=row["memory_citations"],
                    log_text=step.packed.log_text or "",
                    log_citations=row["log_citations"],
                )
                if exported is None:
                    row["retrieved_text"] = step.packed.text
                    row["memory_text"] = step.packed.memory_text
                    row["log_text"] = step.packed.log_text
                else:
                    row.update(exported)
            trail.append(row)
        out["trail"] = trail
        return out

    def memory_search(self, query: str, k: int = 8) -> dict[str, Any]:
        if not (query or "").strip():
            raise ValueError("query is required")
        store = self._memory_store()
        hits = store.search(query, k=int(k) if k is not None else 8)
        return {
            "query": query,
            "k": k,
            "store": str(self.memory),
            "stats": store.stats(),
            "hits": [_cite_memory(item, score) for score, item in hits],
        }

    def memory_list(self, memory_type: str | None = None) -> dict[str, Any]:
        store = self._memory_store()
        if memory_type and memory_type not in MEMORY_TYPES:
            raise ValueError(f"memory_type must be one of {MEMORY_TYPES}")
        rows = [it for it in store.items if memory_type is None or it.memory_type == memory_type]
        return {
            "store": str(self.memory),
            "stats": store.stats(),
            "items": [
                {
                    **_cite_memory(it),
                    "item_id": it.item_id,
                    "tags": it.tags,
                    "sample": bool((it.extras or {}).get("sample")),
                }
                for it in rows
            ],
        }

    def memory_write(
        self,
        memory_type: str,
        *,
        text: str = "",
        path: str = "",
        start_line: int | None = None,
        end_line: int | None = None,
        title: str = "",
        tags: Any = None,
        symbols: Any = None,
        from_file: str = "",
        item_id: str = "",
        sample: bool = False,
    ) -> dict[str, Any]:
        if memory_type not in MEMORY_TYPES:
            raise ValueError(f"memory_type must be one of {MEMORY_TYPES}")
        store = self._memory_store()
        extras = {"sample": True} if sample else None
        tag_list = _tags(tags)
        sym_list = _tags(symbols)
        if from_file:
            item = store.write_from_file(
                memory_type,
                from_file,
                path=path or None,
                start_line=start_line,
                end_line=end_line,
                title=title or "",
                tags=tag_list,
                symbols=sym_list,
                item_id=item_id or None,
                extras=extras,
            )
        else:
            if not text or not path or start_line is None or end_line is None:
                raise ValueError("memory_write requires text, path, start_line, and end_line (or from_file)")
            item = store.write(
                memory_type,
                text,
                str(path),
                int(start_line),
                int(end_line),
                title=title or "",
                tags=tag_list,
                symbols=sym_list,
                item_id=item_id or None,
                extras=extras,
            )
        rec = item.to_record()
        rec["store"] = str(self.memory)
        return rec

    def memory_ingest_log(
        self,
        from_file: str,
        log_kind: str = "auto",
        sample: bool = False,
    ) -> dict[str, Any]:
        if not (from_file or "").strip():
            raise ValueError("memory_ingest_log requires from_file")
        kind = (log_kind or "auto").strip().lower()
        if kind not in LOG_KINDS:
            raise ValueError(f"log_kind must be one of {LOG_KINDS}")
        store = self._memory_store()
        items = ingest_log(store, from_file, kind=kind, sample=bool(sample))
        return {
            "store": str(self.memory),
            "log_kind": kind,
            "sample": any(bool((it.extras or {}).get("sample")) for it in items),
            "items": [it.to_record() for it in items],
            "citations": [_cite_memory(it) for it in items],
        }

    def memory_search_similar(
        self,
        query: str = "",
        from_file: str = "",
        log_kind: str = "auto",
        k: int = 8,
    ) -> dict[str, Any]:
        if not (query or "").strip() and not (from_file or "").strip():
            raise ValueError("memory_search_similar requires query and/or from_file")
        kind = (log_kind or "auto").strip().lower()
        if kind not in LOG_KINDS:
            raise ValueError(f"log_kind must be one of {LOG_KINDS}")
        store = self._memory_store()
        parsed = parse_log(from_file, kind=kind) if from_file else None
        probe = classify_parsed_log(parsed) if parsed is not None else None
        hits = search_similar_failures(
            store,
            query=query,
            path=from_file or None,
            kind=kind,
            parsed=parsed,
            k=int(k) if k is not None else 8,
        )
        return {
            "query": query,
            "from_file": from_file,
            "k": k,
            "store": str(self.memory),
            "stats": store.stats(),
            "probe": probe.to_record() if probe is not None else None,
            "note": (
                "C2 preparation on sample or public-format logs. "
                "This is not C2 calibration and does not replace desensitized real logs."
            ),
            "hits": [
                {
                    **_cite_memory(item, score),
                    "sample": bool((item.extras or {}).get("sample")),
                    "failure_class": (item.extras or {}).get("failure_class"),
                    "fingerprint": (item.extras or {}).get("failure_fingerprint"),
                }
                for score, item in hits
            ],
        }

    # --- Stage 6 task state + A5 stop enforcement ---
    # H9 (B3a): task_update/task_archive/task_resume are harness/CLI
    # only and deliberately absent from the MCP model tool surface;
    # the service methods remain for harness/CLI callers.
    # task_check_stop judges; the harness loop executes the stop.
    # There is deliberately no task_resume here (H4): resume is a
    # human CLI / out-of-band action, never a model tool.
    def task_create(self, goal: str, tier: str = "lookup",
                    task_id: str | None = None,
                    next_step: str = "", tried: Any = None,
                    rejected: Any = None) -> dict[str, Any]:
        state = self._task_store().create(
            goal, tier=tier or "lookup", task_id=task_id or None,
            next_step=next_step or "", tried=tried, rejected=rejected)
        state["tasks_dir"] = str(self.tasks)
        return state

    def task_get(self, task_id: str) -> dict[str, Any]:
        state = self._task_store().get(task_id)
        state["tasks_dir"] = str(self.tasks)
        return state

    def task_list(self, status: str | None = None) -> dict[str, Any]:
        return {"tasks_dir": str(self.tasks),
                "tasks": self._task_store().list(status or None)}

    def task_check_stop(self, task_id: str) -> dict[str, Any]:
        out = self._task_store().check_stop(task_id)
        out["tasks_dir"] = str(self.tasks)
        return out

    def task_update(self, task_id: str, **delta: Any) -> dict[str, Any]:
        delta = {k: v for k, v in delta.items() if v is not None}
        state = self._task_store().update(task_id, **delta)
        state["tasks_dir"] = str(self.tasks)
        return state

    def task_archive(self, task_id: str, *, path: str, start_line: int,
                     end_line: int, conclusion: str = "",
                     title: str = "") -> dict[str, Any]:
        # Claim spot check against the chunk index when one exists;
        # without an index the archive is marked unchecked, not blocked.
        chunk_store = self._chunk_store() if self.index.is_file() else None
        return self._task_store().archive(
            task_id, self._memory_store(), path=path,
            start_line=int(start_line), end_line=int(end_line),
            conclusion=conclusion or "", title=title or "",
            chunk_store=chunk_store)


    # --- Debug loop A1: simulation runner (registered cases only) ---
    def sim_doctor(self) -> dict[str, Any]:
        from simrun import doctor

        out = doctor()
        out["registry"] = str(self.registry)
        out["registry_exists"] = self.registry.is_file()
        return out

    def sim_run(self, case_id: str, test_id: str,
                timeout_s: float | None = None,
                task_id: str | None = None) -> dict[str, Any]:
        """Run one registered sim case/test (H2: ids only).

        top/test/defines come from configs/regress.toml; unknown ids
        are errors. With task_id, the task-level stop is judged and
        single-round sim limits are pre-charged before running
        (budget_exhausted + stop summary on refusal); only sim
        counters are written (H5/M1) -- rounds stay with the harness.
        """
        from simrun import SimRequest, load_and_run

        result = load_and_run(
            SimRequest(case_id=case_id, test_id=test_id,
                       timeout_s=timeout_s, task_id=task_id or None),
            root=self.root, registry_path=self.registry,
            work_root=self.simrun_dir,
            task_store=self._task_store() if task_id else None)
        return result.to_record()


    # --- Direction B B1: design-generation pipeline (deterministic) ---
    def gen_spec_check(self, spec_id: str) -> dict[str, Any]:
        from gen import load_spec
        return {"status": "ok", "spec": load_spec(self.root, spec_id).to_record()}

    def gen_gate(self, spec_id: str, verdict_source: str | None = None,
                 verdict_tb_id: str | None = None,
                 formal: str = "off") -> dict[str, Any]:
        from gen import gen_gate
        return gen_gate(self.root, spec_id,
                        verdict_source=verdict_source,
                        verdict_tb_id=verdict_tb_id, formal=formal)

    def gen_register(self, spec_id: str, verdict_source: str,
                     verdict_tb_id: str) -> dict[str, Any]:
        from gen import gen_register
        return gen_register(self.root, spec_id,
                            verdict_source=verdict_source,
                            verdict_tb_id=verdict_tb_id)
