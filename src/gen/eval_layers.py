"""Eval pyramid layers: L0 deterministic + smoke sentinel configuration.

Design: docs/eval-pyramid-implementation.md. This module is the
orchestration-layer wiring only -- layer presets, stop policy, true
metering aggregation, context-utilization records and per-question
checkpointing. It never calls a model; the smoke runner entry point
(see eval_cli) resolves and dry-runs a plan, and a real run injects
its step executor. Deterministic, harness-independent: swapping the
agent/harness does not change layer discipline.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

# Sentinel questions cover the four observed failure modes:
# success path / tb_quality weak / interface mismatch / lint+behavior.
SMOKE_SENTINELS = (
    "spi_master_v1",
    "packet_fifo_v1",
    "crc_packet_parser_v1",
    "i2c_target_v1",
)


@dataclass(frozen=True)
class LayerConfig:
    """Frozen run configuration for one pyramid layer."""

    layer: str
    question_ids: tuple[str, ...] | None  # None = whole frozen set
    runs_per_question: int = 1
    max_repair_rounds: int = 3
    same_signature_stop: int = 2
    workers: int = 4
    non_cache_token_cap: int = 1_000_000  # runaway guard only
    step_wall_s: int = 1200
    heartbeat_stale_s: int = 480
    report_success_rate: bool = False

    def plan(self, all_question_ids: Iterable[str]) -> list[dict[str, Any]]:
        ids = list(self.question_ids) if self.question_ids else list(all_question_ids)
        return [{"spec_id": q, "run": r}
                for q in ids for r in range(1, self.runs_per_question + 1)]


LAYERS: dict[str, LayerConfig] = {
    # L0: zero model cost; config exists so reports name the layer.
    "l0": LayerConfig(layer="l0", question_ids=None, workers=1),
    "smoke": LayerConfig(layer="smoke", question_ids=SMOKE_SENTINELS),
    "formal": LayerConfig(layer="formal", question_ids=None),
}


def layer_config(name: str) -> LayerConfig:
    try:
        return LAYERS[name]
    except KeyError:
        raise ValueError(f"unknown eval layer: {name!r} "
                         f"(known: {sorted(LAYERS)})") from None


class StopPolicy:
    """Repair-loop stop discipline shared by smoke/formal layers.

    Same failure signature twice stops (tightened from 3: successes
    landed within 1-2 repair rounds, a third identical signature adds
    no information). Deterministic failure classes that survive
    normalize + evidence pack with the same signature are an
    orchestration defect, recorded as such instead of burning rounds.
    """

    DETERMINISTIC_PREFIXES = ("lint:", "interface:", "whitelist:", "scan:")

    def __init__(self, config: LayerConfig):
        self.config = config
        self.signatures: list[str] = []
        self.repair_rounds = 0

    def observe(self, signature: str | None,
                failure_class: str | None) -> str | None:
        """Record one gate outcome; return stop reason or None."""
        if self.repair_rounds >= self.config.max_repair_rounds:
            return "repair_rounds"
        if signature:
            self.signatures.append(signature)
            same = self.signatures.count(signature)
            if same >= self.config.same_signature_stop:
                if failure_class and failure_class.startswith(
                        self.DETERMINISTIC_PREFIXES):
                    return "deterministic_same_signature"
                return "same_signature"
        return None

    def begin_repair(self) -> None:
        self.repair_rounds += 1


@dataclass
class Metering:
    """True metering: sum over ALL internal steps, never last-step.

    The B3e/stage1 lesson: dsh usage is per internal step; taking the
    final step understated the ledger ~10x. Cache read is recorded
    separately and excluded from the non_cache budget basis.
    Context-utilization trio: peak context, compaction events,
    evidence share -- recorded per question, token cost is reference
    only (local deployment has no token-cost constraint; context is
    controlled to avoid compaction losing information).
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    steps: int = 0
    peak_context_tokens: int = 0
    compaction_events: int = 0
    evidence_tokens_est: int = 0

    @property
    def non_cache_tokens(self) -> int:
        return (self.input_tokens + self.output_tokens
                + self.cache_write_tokens)

    @property
    def total_tokens(self) -> int:
        return self.non_cache_tokens + self.cache_read_tokens

    @property
    def evidence_share(self) -> float | None:
        if not self.peak_context_tokens:
            return None
        return round(self.evidence_tokens_est / self.peak_context_tokens, 4)

    def add_step(self, usage: dict[str, Any]) -> None:
        inp = int(usage.get("inputTokens", usage.get("input", 0)) or 0)
        out = int(usage.get("outputTokens", usage.get("output", 0)) or 0)
        cache = int(usage.get("cacheReadTokens",
                              usage.get("cache_read", 0)) or 0)
        write = int(usage.get("cacheWriteTokens",
                              usage.get("cache_write", 0)) or 0)
        self.input_tokens += inp
        self.output_tokens += out
        self.cache_read_tokens += cache
        self.cache_write_tokens += write
        self.steps += 1
        # Context carried into this step: fresh input + cache hit.
        self.peak_context_tokens = max(self.peak_context_tokens, inp + cache)

    def add_transcript(self, text: str) -> None:
        """Aggregate a dsh JSONL transcript (all step_end usages)."""
        for line in text.splitlines():
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("type") == "status" and obj.get("phase") == "step_end" \
                    and isinstance(obj.get("usage"), dict):
                self.add_step(obj["usage"])
            blob = json.dumps(obj).lower()
            if "compact" in blob and obj.get("type") != "text":
                self.compaction_events += 1

    def record(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "non_cache_tokens": self.non_cache_tokens,
            "total_tokens": self.total_tokens,
            "steps": self.steps,
            "peak_context_tokens": self.peak_context_tokens,
            "compaction_events": self.compaction_events,
            "evidence_tokens_est": self.evidence_tokens_est,
            "evidence_share": self.evidence_share,
        }


class Checkpoint:
    """Per-question incremental checkpointing for a layer run.

    Each finished question lands in its own file immediately and the
    aggregate results-<layer>.json is rewritten; on restart finished
    questions are skipped and in-flight ones rerun from scratch
    (sample replacement must be declared in the report).
    """

    def __init__(self, run_dir: Path, layer: str):
        self.run_dir = Path(run_dir)
        self.layer = layer
        self._lock = threading.Lock()
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def _file(self, spec_id: str, run: int) -> Path:
        return self.run_dir / f"{spec_id}-run{run}.json"

    def completed(self) -> set[tuple[str, int]]:
        done = set()
        for p in self.run_dir.glob("*-run*.json"):
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
                done.add((rec["spec_id"], int(rec["run"])))
            except (ValueError, KeyError, TypeError):
                continue
        return done

    def pending(self, plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
        done = self.completed()
        return [j for j in plan if (j["spec_id"], j["run"]) not in done]

    def save(self, record: dict[str, Any]) -> Path:
        with self._lock:
            path = self._file(record["spec_id"], int(record["run"]))
            path.write_text(json.dumps(record, indent=2, ensure_ascii=False),
                            encoding="utf-8")
            rows = []
            for p in sorted(self.run_dir.glob("*-run*.json")):
                try:
                    rows.append(json.loads(p.read_text(encoding="utf-8")))
                except ValueError:
                    continue
            agg = self.run_dir / f"results-{self.layer}.json"
            agg.write_text(json.dumps(
                {"layer": self.layer, "results": rows},
                indent=2, ensure_ascii=False), encoding="utf-8")
            return path


def smoke_plan(all_question_ids: Iterable[str]) -> dict[str, Any]:
    """Resolved smoke plan; raises if a sentinel left the frozen set."""
    cfg = layer_config("smoke")
    known = set(all_question_ids)
    missing = [q for q in SMOKE_SENTINELS if q not in known]
    if missing:
        raise ValueError(f"smoke sentinels missing from frozen set: {missing}")
    return {"config": asdict(cfg), "jobs": cfg.plan(known)}
