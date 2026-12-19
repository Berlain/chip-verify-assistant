from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .docs import chunk_html, chunk_markdown
from .logs import LOG_KINDS, classify_parsed_log, ingest_log, parse_log, search_similar_failures
from .memory import (
    DEFAULT_MEMORY_K,
    DEFAULT_MEMORY_PATH,
    MEMORY_TYPES,
    MemoryStore,
    reject_waveform,
    seed_nack_memory,
    seed_sample_memory,
)
from .testplan import chunk_testplan
from .accounting import AccountingConfigError, accounting_path, format_report
from .budget_config import BudgetConfigError, resolve_budget_config
from .pack import DEFAULT_CANDIDATE_K, DEFAULT_INPUT_BUDGET, MAX_INPUT_BUDGET, TIERS, pack_context
from .stepwise import DEFAULT_MAX_FOLLOWUPS, pack_context_stepwise
from .tasks import TASK_STATUSES, TaskError, TaskStore
from .store import ChunkStore
from .systemverilog import chunk_systemverilog

SPEC_SUFFIXES = {".md", ".html", ".htm"}
SV_SUFFIXES = {".sv", ".v", ".vh", ".svh"}


def classify(path: Path) -> tuple[str, str] | None:
    suffix = path.suffix.lower()
    parts = {p.lower() for p in path.parts}
    if suffix in SPEC_SUFFIXES:
        return "spec", "doc"
    if suffix in SV_SUFFIXES:
        if "dv" in parts or "tb" in parts or "tests" in parts:
            return "testbench", "sv"
        return "rtl", "sv"
    if suffix in {".hjson", ".json"} and "data" in parts:
        if "testplan" in path.name.lower():
            return "spec", "testplan"
        return "spec", "md-as-text"
    return None


def ingest_tree(root: Path, rel_base: str | None = None) -> ChunkStore:
    store = ChunkStore()
    root = root.resolve()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith("."):
            continue
        classified = classify(path)
        if not classified:
            continue
        source_type, kind = classified
        rel = str(path.relative_to(root if rel_base is None else Path(rel_base)))
        if kind == "doc":
            if path.suffix.lower() in {".html", ".htm"}:
                chunks = chunk_html(path, rel, source_type)
            else:
                chunks = chunk_markdown(path, rel, source_type)
        elif kind == "md-as-text":
            chunks = chunk_markdown(path, rel, source_type)
        elif kind == "testplan":
            chunks = chunk_testplan(path, rel, source_type)
        else:
            chunks = chunk_systemverilog(path, rel, source_type)
        store.add(chunks)
    return store


def _print_dropped(label: str, rows: list, *, id_attr: str, limit: int = 12) -> None:
    print(f"\n{label}: {len(rows)}")
    for d in rows[:limit]:
        ident = getattr(d, id_attr)
        extra = f"  tokens={d.tokens}" if d.tokens else ""
        cite = f"  {d.citation}" if d.citation else ""
        reason = f"  {d.reason}" if d.reason != "over budget" else ""
        print(f"  - {ident}{extra}{reason}{cite}")
    if len(rows) > limit:
        print(f"  ... and {len(rows) - limit} more")


def _print_pack(result, pack_out: Path | None) -> None:
    stats = result.summary()
    # Full dropped ids stay in --pack-out; stdout keeps the count plus a short list below.
    stats.pop("dropped_chunks", None)
    stats.pop("dropped_memory_items", None)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print("\npacked items:")
    for i, item in enumerate(result.items, start=1):
        print(f"  {i:3}. tokens={item.tokens:<5}  {item.source_type:<10}  {item.citation}")
    over = [d for d in result.dropped if d.reason == "over budget"]
    other = [d for d in result.dropped if d.reason != "over budget"]
    if over:
        _print_dropped("dropped (over budget)", over, id_attr="chunk_id")
    if other:
        _print_dropped("dropped (other)", other, id_attr="chunk_id")
    if result.memory_items or result.dropped_memory or result.reserved_memory_tokens:
        print("\npacked memory items:")
        if not result.memory_items:
            print("  (none)")
        for i, item in enumerate(result.memory_items, start=1):
            print(f"  {i:3}. tokens={item.tokens:<5}  {item.memory_type:<14}  {item.citation}")
        mem_over = [d for d in result.dropped_memory if d.reason == "over budget"]
        mem_other = [d for d in result.dropped_memory if d.reason != "over budget"]
        if mem_over:
            _print_dropped("dropped memory (over budget)", mem_over, id_attr="item_id")
        if mem_other:
            _print_dropped("dropped memory (other)", mem_other, id_attr="item_id")
    if result.log_items or result.dropped_log or result.reserved_log_tokens:
        print("\npacked failure-log items (debug log bucket):")
        if not result.log_items:
            print("  (none)")
        for i, item in enumerate(result.log_items, start=1):
            print(f"  {i:3}. tokens={item.tokens:<5}  {item.segment:<12}  {item.citation}")
        if result.log_truncated:
            print(f"  log bucket truncated: {len(result.dropped_log)} segment(s) dropped "
                  f"(see summary dropped_log_items)")
        for d in result.dropped_log:
            print(f"  dropped log ({d.reason}): tokens={d.tokens}  {d.citation}")
    if result.task_summary_text:
        print("\ntask summary (instruction bucket):")
        print(result.task_summary_text)
    if pack_out is not None:
        pack_out.parent.mkdir(parents=True, exist_ok=True)
        pack_out.write_text(json.dumps(result.to_record(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nwrote {pack_out}")


def _print_stepwise(result, pack_out: Path | None) -> None:
    stats = result.summary()
    # Full packed text stays in --pack-out; stdout prints the trail and new citations.
    print(json.dumps({k: v for k, v in stats.items() if k != "trail"}, ensure_ascii=False, indent=2))
    for step in result.steps:
        print(f"\n== step {step.step}: {step.query}")
        print(f"   reason: {step.reason}")
        print(
            f"   retrieved {step.packed.packed_tokens}/{step.packed.retrieved_budget} "
            f"unused={step.packed.unused_retrieved_tokens} "
            f"items={len(step.packed.items)} new={len(step.new_items)}"
        )
        label = "packed items:" if step.step == 1 else "new items (deduplicated against earlier steps):"
        print(f"   {label}")
        rows = step.packed.items if step.step == 1 else step.new_items
        if not rows:
            print("     (none)")
        for i, item in enumerate(rows, start=1):
            print(f"     {i:3}. tokens={item.tokens:<5}  {item.source_type:<10}  {item.citation}")
        if step.new_memory_items:
            print("   new memory items:")
            for i, item in enumerate(step.new_memory_items, start=1):
                print(f"     {i:3}. tokens={item.tokens:<5}  {item.memory_type:<14}  {item.citation}")
    if pack_out is not None:
        pack_out.parent.mkdir(parents=True, exist_ok=True)
        pack_out.write_text(json.dumps(result.to_record(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nwrote {pack_out}")


def _memory_path(args) -> Path:
    return args.memory if args.memory is not None else DEFAULT_MEMORY_PATH


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _cmd_memory_write(args) -> None:
    try:
        _memory_write_impl(args)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def _memory_write_impl(args) -> None:
    store = MemoryStore.load(_memory_path(args))
    extras = {"sample": True} if args.sample else {}
    if args.from_file:
        reject_waveform(args.from_file)
        item = store.write_from_file(
            args.memory_type,
            args.from_file,
            path=str(args.path) if args.path else None,
            start_line=args.start_line,
            end_line=args.end_line,
            title=args.title,
            tags=_split_csv(args.tags),
            symbols=_split_csv(args.symbols),
            item_id=args.item_id or None,
            extras=extras or None,
        )
    else:
        if not args.text:
            raise SystemExit("--memory-write requires --text or --from-file")
        if not args.path or args.start_line is None or args.end_line is None:
            raise SystemExit("--memory-write with --text requires --path, --start-line, and --end-line")
        reject_waveform(args.path)
        item = store.write(
            args.memory_type,
            args.text,
            str(args.path),
            args.start_line,
            args.end_line,
            title=args.title,
            tags=_split_csv(args.tags),
            symbols=_split_csv(args.symbols),
            item_id=args.item_id or None,
            extras=extras or None,
        )
    print(json.dumps(item.to_record(), ensure_ascii=False, indent=2))
    print(f"wrote {store.path}")


def _cmd_memory_search(args) -> None:
    if not args.query:
        raise SystemExit("--memory-search requires --query")
    store = MemoryStore.load(_memory_path(args))
    k = args.k if args.k is not None else 8
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    print(f"\nmemory search: {args.query}")
    hits = store.search(args.query, k=k)
    if not hits:
        print("  (no hits)")
        return
    for score, item in hits:
        print(f"- {score:.2f}  {item.memory_type:<14} tokens={item.tokens:<4}  {item.citation()}")


def _cmd_memory_list(args) -> None:
    store = MemoryStore.load(_memory_path(args))
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    wanted = args.memory_type
    print("\nmemory items:")
    rows = [it for it in store.items if wanted is None or it.memory_type == wanted]
    if not rows:
        print("  (none)")
        return
    for item in rows:
        sample = "  [sample]" if item.extras.get("sample") else ""
        print(f"- {item.memory_type:<14} tokens={item.tokens:<4}  {item.citation()}{sample}")


def _cmd_memory_seed(args) -> None:
    store = MemoryStore.load(_memory_path(args))
    items = seed_sample_memory(store)
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    print(f"\nseeded {len(items)} sample items into {store.path}")
    for item in items:
        print(f"- {item.memory_type:<14}  {item.citation()}")


def _cmd_memory_seed_nack(args) -> None:
    store = MemoryStore.load(_memory_path(args))
    items = seed_nack_memory(store)
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    print(f"\nupserted {len(items)} NACK conclusion item(s) into {store.path}")
    for item in items:
        print(f"- {item.memory_type:<14}  {item.citation()}")


def _cmd_memory_ingest_log(args) -> None:
    if not args.from_file:
        raise SystemExit("--memory-ingest-log requires --from-file")
    try:
        store = MemoryStore.load(_memory_path(args))
        items = ingest_log(
            store,
            args.from_file,
            kind=args.log_kind,
            sample=bool(args.sample),
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    payload = {
        "store": str(store.path),
        "items": [item.to_record() for item in items],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"wrote {len(items)} tool_result item(s) to {store.path}")
    for item in items:
        sample = "  [sample]" if item.extras.get("sample") else ""
        print(f"- {item.memory_type:<14}  {item.citation()}{sample}")


def _cmd_memory_similar(args) -> None:
    if not args.from_file and not args.query:
        raise SystemExit("--memory-similar requires --from-file and/or --query")
    try:
        if args.from_file:
            reject_waveform(args.from_file)
        store = MemoryStore.load(_memory_path(args))
        parsed = parse_log(args.from_file, kind=args.log_kind) if args.from_file else None
        probe = classify_parsed_log(parsed) if parsed is not None else None
        hits = search_similar_failures(
            store,
            query=args.query,
            path=args.from_file,
            kind=args.log_kind,
            parsed=parsed,
            k=args.k if args.k is not None else 8,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    payload = {
        "store": str(store.path),
        "query": args.query,
        "from_file": str(args.from_file) if args.from_file else "",
        "probe": probe.to_record() if probe is not None else None,
        "note": (
            "C2 preparation on sample or public-format logs. "
            "This is not C2 calibration and does not replace desensitized real logs."
        ),
        "hits": [
            {
                "score": round(float(score), 4),
                "citation": item.citation(),
                "path": item.path,
                "start_line": item.start_line,
                "end_line": item.end_line,
                "item_id": item.item_id,
                "memory_type": item.memory_type,
                "title": item.title,
                "sample": bool((item.extras or {}).get("sample")),
                "failure_class": (item.extras or {}).get("failure_class"),
                "fingerprint": (item.extras or {}).get("failure_fingerprint"),
            }
            for score, item in hits
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if not hits:
        print("  (no similar failures)")
        return
    print(f"similar failures: {len(hits)}")
    for score, item in hits:
        sample = "  [sample]" if (item.extras or {}).get("sample") else ""
        print(f"- {score:.2f}  {item.memory_type:<14} tokens={item.tokens:<4}  {item.citation()}{sample}")


def _resolve_pack_memory(args) -> MemoryStore | None:
    if args.no_memory:
        return None
    path = args.memory
    if path is None:
        path = DEFAULT_MEMORY_PATH
        if not path.is_file():
            return None
        return MemoryStore.load(path)
    if not path.is_file():
        raise SystemExit(f"memory store not found: {path}")
    return MemoryStore.load(path)


def _task_store(args) -> TaskStore:
    if getattr(args, "task_state", None):
        return TaskStore(Path(args.task_state).parent)
    return TaskStore(args.tasks_dir)


def _task_id(args) -> str | None:
    if getattr(args, "task_state", None):
        return Path(args.task_state).stem
    return args.task_id or None


def _cmd_task(args) -> None:
    store = _task_store(args)
    try:
        if args.task_create:
            if not args.task_goal:
                raise SystemExit("--task-create requires --task-goal")
            state = store.create(args.task_goal, tier=args.tier or "lookup",
                                 task_id=_task_id(args), next_step=args.next_step)
            print(json.dumps(state, ensure_ascii=False, indent=2))
        elif args.task_list:
            print(json.dumps({"tasks_dir": str(store.dir),
                              "tasks": store.list(args.task_status)},
                             ensure_ascii=False, indent=2))
        elif args.task_archive:
            tid = _task_id(args)
            if not tid or not args.path or args.start_line is None or args.end_line is None:
                raise SystemExit("--task-archive requires --task-id, --path, --start-line, --end-line")
            chunk_store = None
            index = getattr(args, "pack", None) or Path("data/index/i2c_chunks.jsonl")
            if index and Path(index).is_file():
                chunk_store = ChunkStore.load(Path(index))
            out = store.archive(tid, MemoryStore.load(_memory_path(args)),
                                path=str(args.path), start_line=args.start_line,
                                end_line=args.end_line, conclusion=args.text,
                                title=args.title, chunk_store=chunk_store)
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif args.task_update:
            tid = _task_id(args)
            if not tid:
                raise SystemExit("--task-update requires --task-id or --task-state")
            delta: dict = {}
            if args.task_status:
                delta["status"] = args.task_status
            if args.tier:
                delta["tier"] = args.tier
            if args.next_step:
                delta["next_step"] = args.next_step
            if args.tried:
                # JSON object/array strings are parsed server-side;
                # plain text keeps the round result as the entry result.
                delta["tried"] = (args.tried if args.tried.lstrip()[:1] in "{["
                                  else {"approach": args.tried,
                                        "result": args.result or "unknown"})
            if args.rejected:
                delta["rejected"] = (args.rejected
                                     if args.rejected.lstrip()[:1] in "{["
                                     else {"approach": args.rejected,
                                           "reason": args.rejected_reason})
            if args.result:
                delta["result"] = args.result
            for key, val in (("tool", args.failure_tool),
                             ("failure_class", args.failure_class),
                             ("key_error", args.key_error),
                             ("path", str(args.path) if args.path else "")):
                if val:
                    delta[key] = val
            if args.output_tokens is not None:
                delta["output_tokens"] = args.output_tokens
            print(json.dumps(store.update(tid, **delta),
                             ensure_ascii=False, indent=2))
        elif args.task_check_stop:
            tid = _task_id(args)
            if not tid:
                raise SystemExit(
                    "--task-check-stop requires --task-id or --task-state")
            out = store.check_stop(tid)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            if out["stopped"]:
                # Distinct exit for harness loop controllers: the task
                # stops gracefully here; summary is in the JSON above.
                raise SystemExit(3)
        elif args.task_resume:
            # H4: human out-of-band only. This CLI flag is the resume
            # path; there is no MCP task_resume tool and the SKILL tool
            # list does not mention it, so the model cannot self-resume.
            tid = _task_id(args)
            if not tid:
                raise SystemExit(
                    "--task-resume requires --task-id or --task-state")
            out = store.resume(
                tid, by=args.resume_by, reason=args.resume_reason,
                grant_rounds=args.grant_rounds or 0,
                grant_tokens=args.grant_tokens or 0,
                grant_no_progress_rounds=(
                    args.grant_no_progress_rounds or 0),
                grant_sim_timeouts=args.grant_sim_timeouts or 0)
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif args.task_harness_total is not None:
            # M1: harness loop writes its cumulative token total here
            # (CLI only, not an MCP tool); pack accounting JSONL is
            # audit-only and never substitutes for this ledger.
            tid = _task_id(args)
            if not tid:
                raise SystemExit(
                    "--task-harness-total requires --task-id or "
                    "--task-state")
            state = store.write_harness_total(
                tid, args.task_harness_total, by=args.resume_by or "harness")
            print(json.dumps(state, ensure_ascii=False, indent=2))
        elif args.task_get:
            tid = _task_id(args)
            if not tid:
                raise SystemExit("--task-get requires --task-id or --task-state")
            print(json.dumps(store.get(tid), ensure_ascii=False, indent=2))
    except TaskError as exc:
        raise SystemExit(str(exc)) from exc


def _cmd_sim(args) -> None:
    """Debug-loop A1 sim runner CLI; same implementation as MCP sim_run.

    Only registered case/test ids are accepted -- no raw top/defines
    back door for humans either; edit configs/regress.toml instead.
    Exit code: 0 pass, 1 any non-pass run outcome, 2 usage/registry.
    """
    from simrun import SimError, SimRequest, doctor, load_and_run
    from simrun.registry import find_registry_path

    root = Path(__file__).resolve().parents[2]
    if args.sim_doctor:
        out = doctor()
        registry = args.sim_registry or find_registry_path(root)
        out["registry"] = str(registry)
        out["registry_exists"] = Path(registry).is_file()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if not args.case or not args.test:
        raise SystemExit("--sim-run requires --case <case_id> --test <test_id>")
    registry = args.sim_registry or find_registry_path(root)
    try:
        result = load_and_run(
            SimRequest(case_id=args.case, test_id=args.test,
                       timeout_s=args.sim_timeout,
                       task_id=_task_id(args)),
            root=root, registry_path=Path(registry),
            work_root=root / "data" / "simrun",
            task_store=_task_store(args) if _task_id(args) else None)
    except SimError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(json.dumps(result.to_record(), ensure_ascii=False, indent=2))
    if result.status != "pass":
        raise SystemExit(1)


def _cmd_gen(args) -> None:
    """Direction B B1 generation pipeline CLI (same code as MCP gen_*).
    Exit 0 pass/static_pass, 1 gate fail, 2 usage/spec/registry error."""
    from gen import GenError, gen_gate, gen_register, load_spec
    root = Path(__file__).resolve().parents[2]
    try:
        if args.gen_spec_check:
            out = {"status": "ok",
                   "spec": load_spec(root, args.spec_id).to_record()}
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return
        if args.gen_register:
            out = gen_register(root, args.spec_id,
                               verdict_source=args.verdict_source,
                               verdict_tb_id=args.verdict_tb_id)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return
        out = gen_gate(root, args.spec_id,
                       verdict_source=args.verdict_source or None,
                       verdict_tb_id=args.verdict_tb_id or None)
    except GenError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if out["status"] not in ("pass", "static_pass"):
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import specs and SystemVerilog into a cited chunk index, and manage verification memory."
    )
    parser.add_argument("root", nargs="?", type=Path, help="Directory to ingest (required unless --pack or a memory command is set)")
    parser.add_argument("--out", type=Path, default=Path("data/index/chunks.jsonl"))
    parser.add_argument("--query", type=str, default="", help="Optional trial search, or the pack / memory-search query")
    parser.add_argument(
        "--k",
        type=int,
        default=None,
        help="Search hits (ingest trial default 5; pack candidate pool default 128; memory-search default 8)",
    )
    parser.add_argument("--pack", type=Path, help="Pack retrieved context from an existing JSONL index")
    parser.add_argument(
        "--tier",
        choices=sorted(TIERS),
        default=None,
        help="Budget tier: lookup 32K (default), locate 64K, debug 128K "
        "(only debug may exceed the bare-budget 64K cap; overrides "
        "VERIF_BUDGET_TIER and configs/budget.toml)",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=None,
        help=f"Total model input budget (default {DEFAULT_INPUT_BUDGET} without --tier; "
        f"bare budget max {MAX_INPUT_BUDGET}, with --tier it caps the tier total)",
    )
    parser.add_argument("--retrieved-budget", type=int, default=None, help="Override retrieved-material bucket")
    parser.add_argument("--memory-budget", type=int, default=None, help="Override reserved verification-memory bucket")
    parser.add_argument("--instruction-budget", type=int, default=None, help="Override reserved instruction bucket")
    parser.add_argument("--chunks", type=str, default="", help="Comma-separated chunk ids to include when packing")
    parser.add_argument(
        "--log-file",
        type=Path,
        action="append",
        default=[],
        help="Failure-log text file for the debug tier log bucket (repeatable; "
        "requires --tier debug or a debug default; raw waveforms are rejected)",
    )
    parser.add_argument(
        "--log-item-id",
        type=str,
        action="append",
        default=[],
        help="Verification-memory item id to place in the debug log bucket (repeatable)",
    )
    parser.add_argument("--pack-out", type=Path, default=None, help="Write the full packed context JSON")
    parser.add_argument(
        "--memory",
        type=Path,
        default=None,
        help=f"Verification memory JSONL (default {DEFAULT_MEMORY_PATH} when it exists, or for memory commands)",
    )
    parser.add_argument("--no-memory", action="store_true", help="Do not attach verification memory when packing")
    parser.add_argument("--memory-k", type=int, default=DEFAULT_MEMORY_K, help="Memory candidate pool when packing")
    parser.add_argument("--memory-write", action="store_true", help="Append or upsert a memory item")
    parser.add_argument("--memory-search", action="store_true", help="Search verification memory")
    parser.add_argument("--memory-list", action="store_true", help="List verification memory items")
    parser.add_argument(
        "--memory-seed-samples",
        action="store_true",
        help="Write labeled OpenTitan I2C sample fixtures into the memory store",
    )
    parser.add_argument(
        "--memory-seed-nack",
        action="store_true",
        help=(
            "Upsert the cited Controller NACK handling conclusion "
            "(ToO doc/theory_of_operation.md:88-110); does not replace the store"
        ),
    )
    parser.add_argument("--memory-type", choices=MEMORY_TYPES, default=None, help="Memory item type for write/list")
    parser.add_argument("--title", type=str, default="", help="Memory item title")
    parser.add_argument("--text", type=str, default="", help="Memory item text (or use --from-file)")
    parser.add_argument("--from-file", type=Path, default=None, help="Read memory text from a plain-text log or note (not a waveform)")
    parser.add_argument("--path", type=Path, default=None, help="Citation path for --memory-write")
    parser.add_argument("--start-line", type=int, default=None, help="Citation start line (1-based)")
    parser.add_argument("--end-line", type=int, default=None, help="Citation end line (inclusive)")
    parser.add_argument("--tags", type=str, default="", help="Comma-separated memory tags")
    parser.add_argument("--symbols", type=str, default="", help="Comma-separated symbol names")
    parser.add_argument("--item-id", type=str, default="", help="Optional stable memory id (default: hash of type/path/lines/title)")
    parser.add_argument("--sample", action="store_true", help="Mark a written memory item as a sample fixture")
    parser.add_argument(
        "--memory-similar",
        action="store_true",
        help=(
            "Recall similar past failures by class/fingerprint from a log and/or --query "
            "(C2 preparation on sample logs; not a substitute for real-log C2 calibration)"
        ),
    )
    parser.add_argument(
        "--memory-ingest-log",
        action="store_true",
        help=(
            "Parse a VCS compile/sim log or Verdi-exported failure text and write one or more "
            "tool_result items with path:line citations (rejects raw waveforms)"
        ),
    )
    parser.add_argument(
        "--log-kind",
        choices=LOG_KINDS,
        default="auto",
        help="Log format for --memory-ingest-log and --log-file (default: auto-detect vcs_compile, vcs_sim, or verdi_text)",
    )
    parser.add_argument(
        "--stepwise",
        action="store_true",
        help=(
            "After the first pack, derive follow-up queries from cited first-pack "
            "evidence and pack each under the same per-pack budgets (does not raise "
            "the 20K/32K defaults or stuff the first pack)"
        ),
    )
    parser.add_argument(
        "--max-followups",
        type=int,
        default=DEFAULT_MAX_FOLLOWUPS,
        help=f"Maximum follow-up packs after the first pack (default {DEFAULT_MAX_FOLLOWUPS}; only with --stepwise)",
    )
    parser.add_argument(
        "--no-accounting", action="store_true",
        help="Do not append a stage 5 usage-accounting record for this pack "
             "(default: accounting on; VERIF_ACCOUNTING=off also disables)",
    )
    parser.add_argument(
        "--accounting-report", nargs="?", const="", default=None, metavar="PATH",
        help="Print the stage 5 accounting distribution (tier mix, tokens, "
             "capped/clamped, log truncation, by day) and exit; optional "
             "PATH overrides VERIF_ACCOUNTING_PATH / the default file",
    )
    parser.add_argument("--task-create", action="store_true", help="Create a task state (data/tasks/; A5 stop enforcement on by default)")
    parser.add_argument("--task-get", action="store_true", help="Print one task state with usage markers")
    parser.add_argument("--task-list", action="store_true", help="List task states")
    parser.add_argument("--task-update", action="store_true", help="Apply a structured delta to a task (status/next-step/tried/rejected/result/signature)")
    parser.add_argument("--task-archive", action="store_true", help="Archive a done task into verification memory (needs --path/--start-line/--end-line citation)")
    parser.add_argument("--task-check-stop", action="store_true", help="Judge the A5 stop limits at a round boundary (JSON; exit 0 continue, 3 stop with summary)")
    parser.add_argument("--task-resume", action="store_true", help="Human-only resume: grant extra quota (needs --resume-by/--resume-reason and a --grant-*; never resets signature counts; no MCP equivalent)")
    parser.add_argument("--resume-by", type=str, default="", help="Resume initiator recorded in task state (with --task-resume; also ledger writer name)")
    parser.add_argument("--resume-reason", type=str, default="", help="Resume reason recorded in task state (with --task-resume)")
    parser.add_argument("--grant-rounds", type=int, default=None, help="Extra rounds granted by --task-resume")
    parser.add_argument("--grant-tokens", type=int, default=None, help="Extra harness total tokens granted by --task-resume")
    parser.add_argument("--grant-no-progress-rounds", type=int, default=None, help="Extra same-signature rounds granted by --task-resume (count itself is not reset)")
    parser.add_argument("--grant-sim-timeouts", type=int, default=None, help="Extra consecutive sim timeouts granted by --task-resume")
    parser.add_argument("--task-harness-total", type=int, default=None, metavar="TOKENS", help="Write the harness cumulative token total into task state (M1 ledger; CLI only)")
    parser.add_argument("--task-id", type=str, default="", help="Task id (with --pack: record this pack as one task round; a stopped task refuses)")
    parser.add_argument("--task-state", type=Path, default=None, help="Task state file path data/tasks/<task_id>.json (alternative to --task-id)")
    parser.add_argument("--tasks-dir", type=Path, default=None, help="Task state directory (default data/tasks/ or VERIF_TASKS_DIR)")
    parser.add_argument("--task-goal", type=str, default="", help="Task goal for --task-create")
    parser.add_argument("--task-status", choices=TASK_STATUSES, default=None, help="Task status filter/update")
    parser.add_argument("--next-step", type=str, default="", help="Task next step")
    parser.add_argument("--tried", type=str, default="", help="Approach tried (task update; plain text or JSON object/array)")
    parser.add_argument("--rejected", type=str, default="", help="Rejected approach (task update; plain text or JSON object/array)")
    parser.add_argument("--rejected-reason", type=str, default="", help="Why the approach was rejected")
    parser.add_argument("--result", choices=("packed", "pass", "fail", "unknown"), default=None, help="Round result (task update)")
    parser.add_argument("--failure-tool", type=str, default="", help="Failure signature: tool name")
    parser.add_argument("--failure-class", type=str, default="", help="Failure signature: failure class")
    parser.add_argument("--key-error", type=str, default="", help="Failure signature: key error/assertion")
    parser.add_argument("--output-tokens", type=int, default=None, help="Round output tokens (task update)")
    parser.add_argument("--sim-doctor", action="store_true", help="Report sim tool availability/versions (Verilator/Icarus/cocotb) and the registry path")
    parser.add_argument("--sim-run", action="store_true", help="Run one registered sim case/test (configs/regress.toml; ids only, no raw top/defines)")
    parser.add_argument("--case", type=str, default="", help="Registered sim case id (with --sim-run)")
    parser.add_argument("--test", type=str, default="", help="Registered sim test id within the case (with --sim-run)")
    parser.add_argument("--sim-timeout", type=float, default=None, help="Per-phase sim timeout seconds; may only shrink the registered cap")
    parser.add_argument("--sim-registry", type=Path, default=None, help="Sim registry TOML (default configs/regress.toml or VERIF_SIMRUN_REGISTRY)")
    parser.add_argument("--gen-spec-check", action="store_true", help="Validate a registered generation spec (specs/<spec_id>.md)")
    parser.add_argument("--gen-gate", action="store_true", help="Run the B1 gate chain on gen/<spec_id>/ artifacts")
    parser.add_argument("--gen-register", action="store_true", help="Register gate-passing artifacts as a simrun case (needs verdict source/id)")
    parser.add_argument("--spec-id", type=str, default="", help="Registered spec id (with --gen-*)")
    parser.add_argument("--verdict-source", type=str, default="", choices=("", "gold_tb", "human_tb", "degraded"), help="Verdict TB source (H1; generated TB never counts)")
    parser.add_argument("--verdict-tb-id", type=str, default="", help="Registered verdict TB id from configs/verdict_tbs.toml")
    args = parser.parse_args()

    if args.gen_spec_check or args.gen_gate or args.gen_register:
        if not args.spec_id:
            parser.error("--gen-* requires --spec-id")
        if args.pack or args.root is not None:
            parser.error("--gen-* cannot be combined with --pack or an ingest root")
        _cmd_gen(args)
        return

    if args.sim_doctor or args.sim_run:
        if args.pack or args.root is not None:
            parser.error("--sim-run/--sim-doctor cannot be combined with --pack or an ingest root")
        _cmd_sim(args)
        return

    if args.accounting_report is not None:
        try:
            target = accounting_path(args.accounting_report or None)
        except AccountingConfigError as exc:
            parser.error(str(exc))
        print(format_report(target))
        return

    task_cmds = (args.task_create, args.task_get, args.task_list,
                 args.task_update, args.task_archive, args.task_check_stop,
                 args.task_resume, args.task_harness_total is not None)
    if sum(bool(flag) for flag in task_cmds) > 1:
        parser.error("choose only one task command")
    if any(task_cmds):
        if args.pack:
            parser.error("task commands cannot be combined with --pack (use --task-id with --pack)")
        _cmd_task(args)
        return

    memory_cmds = (
        args.memory_write,
        args.memory_search,
        args.memory_list,
        args.memory_seed_samples,
        args.memory_seed_nack,
        args.memory_ingest_log,
        args.memory_similar,
    )
    if sum(bool(flag) for flag in memory_cmds) > 1:
        parser.error(
            "choose only one of --memory-write, --memory-search, --memory-list, "
            "--memory-seed-samples, --memory-seed-nack, --memory-ingest-log, "
            "--memory-similar"
        )
    if any(memory_cmds) and args.pack:
        parser.error("memory write/search/list/seed/ingest-log cannot be combined with --pack")

    if args.memory_write:
        if not args.memory_type:
            parser.error("--memory-write requires --memory-type")
        _cmd_memory_write(args)
        return
    if args.memory_search:
        _cmd_memory_search(args)
        return
    if args.memory_list:
        _cmd_memory_list(args)
        return
    if args.memory_seed_samples:
        _cmd_memory_seed(args)
        return
    if args.memory_seed_nack:
        _cmd_memory_seed_nack(args)
        return
    if args.memory_ingest_log:
        _cmd_memory_ingest_log(args)
        return
    if args.memory_similar:
        _cmd_memory_similar(args)
        return

    if (args.log_file or args.log_item_id) and not args.pack:
        parser.error("--log-file/--log-item-id require --pack (debug tier log bucket)")
    if args.stepwise and not args.pack:
        parser.error("--stepwise requires --pack")
    if args.pack:
        explicit = [part.strip() for part in args.chunks.split(",") if part.strip()]
        if not args.query and not explicit:
            parser.error("--pack requires --query or --chunks")
        store = ChunkStore.load(args.pack)
        try:
            budget_cfg = resolve_budget_config(args.tier)
        except BudgetConfigError as exc:
            parser.error(str(exc))
        log_sources = [
            {"path": str(path), "kind": args.log_kind} for path in args.log_file
        ] + [{"item_id": item_id} for item_id in args.log_item_id]
        if args.stepwise:
            if not args.query:
                parser.error("--stepwise requires --query")
            if explicit:
                parser.error("--stepwise does not take --chunks; follow-ups are derived from the first pack")
            try:
                result = pack_context_stepwise(
                    store,
                    query=args.query,
                    input_budget=args.budget,
                    retrieved_budget=args.retrieved_budget,
                    memory_budget=args.memory_budget,
                    instruction_budget=args.instruction_budget,
                    tier=budget_cfg.tier,
                    max_tier=budget_cfg.max_tier,
                    candidate_k=args.k if args.k is not None else DEFAULT_CANDIDATE_K,
                    memory_store=_resolve_pack_memory(args),
                    memory_k=args.memory_k,
                    max_followups=args.max_followups,
                    log_sources=log_sources or None,
                    entrypoint="cli-stepwise",
                    accounting=False if args.no_accounting else None,
                    task_id=_task_id(args),
                    task_store=_task_store(args) if _task_id(args) else None,
                )
            except ValueError as exc:
                parser.error(str(exc))
            _print_stepwise(result, args.pack_out)
            return
        try:
            result = pack_context(
                store,
                query=args.query,
                chunks=explicit or None,
                input_budget=args.budget,
                retrieved_budget=args.retrieved_budget,
                memory_budget=args.memory_budget,
                instruction_budget=args.instruction_budget,
                tier=budget_cfg.tier,
                max_tier=budget_cfg.max_tier,
                candidate_k=args.k if args.k is not None else DEFAULT_CANDIDATE_K,
                memory_store=_resolve_pack_memory(args),
                memory_k=args.memory_k,
                log_sources=log_sources or None,
                entrypoint="cli",
                accounting=False if args.no_accounting else None,
                task_id=_task_id(args),
                task_store=_task_store(args) if _task_id(args) else None,
            )
        except ValueError as exc:
            parser.error(str(exc))
        _print_pack(result, args.pack_out)
        return

    if args.root is None:
        parser.error("root is required unless --pack or a memory command is set")

    store = ingest_tree(args.root)
    store.dump(args.out)
    print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
    print(f"wrote {args.out}")
    if args.query:
        k = args.k if args.k is not None else 5
        print(f"\nsearch: {args.query}")
        for score, chunk in store.search(args.query, k=k):
            print(f"- {score:.2f}  {chunk.citation()}  tokens={chunk.tokens}")


if __name__ == "__main__":
    main()
