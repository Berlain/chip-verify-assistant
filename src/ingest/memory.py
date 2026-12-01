"""Local verification memory: conclusions, failing cases, and tool-check results.

Raw waveforms (FSDB/VPD/VCD/etc.) are rejected and never stored. A pre-exported
text failure note (path, message, related signals/time) is allowed.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict, defaultdict
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .chunk import estimate_tokens
from .tokens import index_tokens, query_terms, title_boost

DEFAULT_MEMORY_PATH = Path("data/memory/verif_memory.jsonl")
MEMORY_TYPES = ("conclusion", "failing_case", "tool_result")
DEFAULT_MEMORY_K = 32
_ITEM_SEP = "\n\n"

# Suffixes / name markers that must never be read into the store or the model.
_WAVEFORM_SUFFIXES = {".fsdb", ".vpd", ".wlf", ".vcd", ".fst", ".shm", ".trn", ".dsn"}
_WAVEFORM_MARKERS = (".fsdb", ".vpd", ".wlf")


def reject_waveform(path: Path | str) -> None:
    """Raise if `path` looks like a raw waveform. Does not open the file."""
    p = Path(path)
    name = p.name.lower()
    suffixes = {s.lower() for s in p.suffixes}
    if suffixes & _WAVEFORM_SUFFIXES or any(marker in name for marker in _WAVEFORM_MARKERS):
        raise ValueError(
            f"Raw waveforms must not enter verification memory or the model: {p}. "
            "Export a text failure note (path, message, signals/time) instead."
        )


def is_waveform_path(path: Path | str) -> bool:
    try:
        reject_waveform(path)
        return False
    except ValueError:
        return True


def _index_tokens(text: str) -> list[str]:
    """Word tokens, underscore parts, and light stems (stretch/stretching)."""
    return index_tokens(text)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_item_id(
    memory_type: str,
    path: str,
    start_line: int,
    end_line: int,
    title: str,
) -> str:
    raw = f"{memory_type}|{path}|{start_line}|{end_line}|{title}".encode()
    return f"{memory_type}:{hashlib.sha1(raw).hexdigest()[:10]}"


@dataclass
class MemoryItem:
    item_id: str
    memory_type: str  # conclusion | failing_case | tool_result
    title: str
    text: str
    path: str
    start_line: int
    end_line: int
    tokens: int
    tags: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    timestamp: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    def citation(self) -> str:
        loc = f"{self.path}:{self.start_line}-{self.end_line}"
        return f"{self.title} ({loc})" if self.title else loc

    def to_record(self) -> dict[str, Any]:
        rec = asdict(self)
        rec["citation"] = self.citation()
        return rec

    @classmethod
    def from_record(cls, rec: dict[str, Any]) -> "MemoryItem":
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in rec.items() if k in known}
        data.setdefault("tags", [])
        data.setdefault("symbols", [])
        data.setdefault("extras", {})
        data.setdefault("timestamp", "")
        return cls(**data)


def format_packed_memory_item(item: MemoryItem) -> str:
    title = item.title or ""
    return (
        f"citation: {item.citation()}\n"
        f"memory_type: {item.memory_type}\n"
        f"title: {title}\n"
        f"\n"
        f"{item.text}"
    )


def _diversify(ranked: Sequence[MemoryItem]) -> list[MemoryItem]:
    by_type: OrderedDict[str, list[MemoryItem]] = OrderedDict()
    for item in ranked:
        by_type.setdefault(item.memory_type, []).append(item)
    out: list[MemoryItem] = []
    while any(by_type.values()):
        for memory_type in list(by_type.keys()):
            bucket = by_type[memory_type]
            if bucket:
                out.append(bucket.pop(0))
    return out


@dataclass
class PackedMemoryItem:
    item_id: str
    memory_type: str
    citation: str
    title: str
    text: str
    tokens: int
    path: str
    start_line: int
    end_line: int

    @classmethod
    def from_item(cls, item: MemoryItem, tokens: int) -> "PackedMemoryItem":
        return cls(
            item_id=item.item_id,
            memory_type=item.memory_type,
            citation=item.citation(),
            title=item.title,
            text=item.text,
            tokens=tokens,
            path=item.path,
            start_line=item.start_line,
            end_line=item.end_line,
        )


@dataclass
class DroppedMemory:
    item_id: str
    reason: str
    tokens: int
    citation: str


@dataclass
class PackedMemory:
    query: str
    items: list[PackedMemoryItem]
    packed_tokens: int
    memory_budget: int
    unused_memory_tokens: int
    dropped: list[DroppedMemory]
    by_type: dict[str, dict[str, int]]
    text: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "memory_budget": self.memory_budget,
            "packed_memory_tokens": self.packed_tokens,
            "unused_memory_tokens": self.unused_memory_tokens,
            "packed_memory_items": len(self.items),
            "dropped_memory": len(self.dropped),
            "memory_by_type": self.by_type,
            "dropped_memory_items": [asdict(d) for d in self.dropped],
        }


class MemoryStore:
    def __init__(self, path: Path | str = DEFAULT_MEMORY_PATH) -> None:
        self.path = Path(path)
        self.items: list[MemoryItem] = []
        self._df: dict[str, int] = defaultdict(int)
        self._postings: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    def _reset_index(self) -> None:
        self._df = defaultdict(int)
        self._postings = defaultdict(lambda: defaultdict(int))

    def _index_item(self, doc_id: int, item: MemoryItem) -> None:
        parts = [
            item.title,
            item.text,
            item.path,
            item.memory_type.replace("_", " "),
            " ".join(item.tags),
            " ".join(item.symbols),
        ]
        blob = " ".join(p for p in parts if p)
        tf: dict[str, int] = defaultdict(int)
        for tok in _index_tokens(blob):
            tf[tok] += 1
        for sym in item.symbols:
            for tok in _index_tokens(sym):
                tf[tok] += 2
        for tok, count in tf.items():
            self._postings[tok][doc_id] += count
            self._df[tok] += 1

    def _rebuild(self) -> None:
        self._reset_index()
        for doc_id, item in enumerate(self.items):
            self._index_item(doc_id, item)

    def get(self, item_id: str) -> MemoryItem | None:
        for item in self.items:
            if item.item_id == item_id:
                return item
        return None

    def add(self, item: MemoryItem, *, persist: bool = True) -> MemoryItem:
        if item.memory_type not in MEMORY_TYPES:
            raise ValueError(f"memory_type must be one of {MEMORY_TYPES}, got {item.memory_type!r}")
        if not item.path or not item.citation():
            raise ValueError("every memory item must carry a citation (path and line range)")
        if item.start_line < 1 or item.end_line < item.start_line:
            raise ValueError("citation line range must be start_line >= 1 and end_line >= start_line")
        reject_waveform(item.path)
        existing = self.get(item.item_id)
        if existing is None:
            self.items.append(item)
        else:
            self.items = [item if it.item_id == item.item_id else it for it in self.items]
        self._rebuild()
        if persist:
            self.dump()
        return item

    def write(
        self,
        memory_type: str,
        text: str,
        path: str,
        start_line: int,
        end_line: int,
        *,
        title: str = "",
        tags: Iterable[str] | None = None,
        symbols: Iterable[str] | None = None,
        item_id: str | None = None,
        timestamp: str | None = None,
        extras: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> MemoryItem:
        reject_waveform(path)
        if not (text or "").strip():
            raise ValueError("memory text must be non-empty")
        title = title or ""
        item_id = item_id or make_item_id(memory_type, path, start_line, end_line, title)
        item = MemoryItem(
            item_id=item_id,
            memory_type=memory_type,
            title=title,
            text=text.strip() + ("\n" if text.endswith("\n") else ""),
            path=path,
            start_line=start_line,
            end_line=end_line,
            tokens=0,
            tags=[t for t in (tags or []) if t],
            symbols=[s for s in (symbols or []) if s],
            timestamp=timestamp or _utc_now(),
            extras=extras or {},
        )
        # Store the stripped body; keep a trailing newline out of token text consistently.
        item.text = text.strip()
        item.tokens = estimate_tokens(item.text)
        return self.add(item, persist=persist)

    def write_from_file(
        self,
        memory_type: str,
        source: Path | str,
        *,
        path: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        title: str = "",
        tags: Iterable[str] | None = None,
        symbols: Iterable[str] | None = None,
        item_id: str | None = None,
        extras: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> MemoryItem:
        source = Path(source)
        reject_waveform(source)
        raw = source.read_bytes()
        if b"\x00" in raw[:8192]:
            raise ValueError(
                f"Refusing binary file (waveforms and similar must not enter memory): {source}"
            )
        lines = raw.decode("utf-8", errors="strict").splitlines()
        if not lines:
            raise ValueError(f"source file is empty: {source}")
        start = start_line if start_line is not None else 1
        end = end_line if end_line is not None else len(lines)
        if start < 1 or end < start or end > len(lines):
            raise ValueError(f"line range {start}-{end} is outside 1-{len(lines)} in {source}")
        excerpt = "\n".join(lines[start - 1 : end])
        cite_path = path if path is not None else str(source)
        reject_waveform(cite_path)
        return self.write(
            memory_type,
            excerpt,
            cite_path,
            start,
            end,
            title=title,
            tags=tags,
            symbols=symbols,
            item_id=item_id,
            extras=extras,
            persist=persist,
        )

    def search(self, query: str, k: int = 8) -> list[tuple[float, MemoryItem]]:
        import math

        q_terms = query_terms(query)
        if not q_terms or not self.items:
            return []
        n = len(self.items)
        scores: dict[int, float] = defaultdict(float)
        for term in q_terms:
            df = self._df.get(term)
            if not df:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for doc_id, tf in self._postings[term].items():
                dl = max(self.items[doc_id].tokens, 1)
                avgdl = 200
                denom = tf + 1.2 * (1 - 0.75 + 0.75 * dl / avgdl)
                scores[doc_id] += idf * (tf * 2.2) / denom
        for doc_id in list(scores):
            scores[doc_id] += title_boost(self.items[doc_id].title, query)
        if k < 1:
            return []
        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:k]
        return [(score, self.items[i]) for i, score in ranked]

    def search_similar(
        self,
        query: str = "",
        k: int = 8,
        *,
        path: Path | str | None = None,
        kind: str = "auto",
        item: MemoryItem | None = None,
        min_score: float | None = None,
    ) -> list[tuple[float, MemoryItem]]:
        """Recall similar past failures by class/fingerprint (C2 preparation, not C2)."""
        from .logs import MIN_SIMILAR_SCORE, search_similar_failures

        return search_similar_failures(
            self,
            query=query,
            path=path,
            kind=kind,
            item=item,
            k=k,
            min_score=MIN_SIMILAR_SCORE if min_score is None else min_score,
        )

    def stats(self) -> dict[str, Any]:
        by_type: dict[str, int] = defaultdict(int)
        for item in self.items:
            by_type[item.memory_type] += 1
        return {
            "items": len(self.items),
            "tokens": sum(item.tokens for item in self.items),
            "by_type": dict(by_type),
            "path": str(self.path),
        }

    def dump(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            for item in self.items:
                f.write(json.dumps(item.to_record(), ensure_ascii=False) + "\n")

    @classmethod
    def load(cls, path: Path | str = DEFAULT_MEMORY_PATH) -> "MemoryStore":
        store = cls(path)
        p = Path(path)
        if not p.is_file():
            return store
        with p.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                store.items.append(MemoryItem.from_record(json.loads(line)))
        store._rebuild()
        return store


def pack_memory(
    store: MemoryStore,
    query: str,
    budget: int,
    *,
    candidate_k: int = DEFAULT_MEMORY_K,
    diversify_types: bool = True,
    items: Iterable[MemoryItem | str] | None = None,
) -> PackedMemory:
    """Pack searched (or explicit) memory items into `budget` tokens. Skip leftovers."""
    dropped: list[DroppedMemory] = []
    candidates: list[MemoryItem] = []
    if items is not None:
        for raw in items:
            if isinstance(raw, MemoryItem):
                candidates.append(raw)
                continue
            found = store.get(str(raw))
            if found is None:
                dropped.append(DroppedMemory(item_id=str(raw), reason="not found", tokens=0, citation=""))
            else:
                candidates.append(found)
    if query:
        searched = [item for _, item in store.search(query, k=candidate_k)]
        if items is None:
            candidates = searched
        else:
            seen = {c.item_id for c in candidates}
            candidates = candidates + [c for c in searched if c.item_id not in seen]
        # C2 preparation: also offer class/fingerprint-similar failures already
        # in memory. Do not raise the pack budget; skip items below the similar
        # threshold so unrelated compile logs are not stuffed in.
        from .logs import search_similar_failures

        similar = [item for _, item in search_similar_failures(store, query=query, k=candidate_k)]
        seen = {c.item_id for c in candidates}
        candidates = candidates + [item for item in similar if item.item_id not in seen]
    if diversify_types and candidates:
        candidates = _diversify(candidates)

    packed_items: list[PackedMemoryItem] = []
    packed_text = ""
    packed_tokens = 0
    for item in candidates:
        block = format_packed_memory_item(item)
        block_tokens = estimate_tokens(block)
        candidate_text = block if not packed_text else packed_text + _ITEM_SEP + block
        cost = estimate_tokens(candidate_text)
        if cost <= budget:
            packed_text = candidate_text
            packed_tokens = cost
            packed_items.append(PackedMemoryItem.from_item(item, block_tokens))
        else:
            dropped.append(
                DroppedMemory(
                    item_id=item.item_id,
                    reason="over budget",
                    tokens=block_tokens,
                    citation=item.citation(),
                )
            )

    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "tokens": 0})
    for packed in packed_items:
        by_type[packed.memory_type]["count"] += 1
        by_type[packed.memory_type]["tokens"] += packed.tokens

    return PackedMemory(
        query=query,
        items=packed_items,
        packed_tokens=packed_tokens,
        memory_budget=budget,
        unused_memory_tokens=max(budget - packed_tokens, 0),
        dropped=dropped,
        by_type=dict(by_type),
        text=packed_text,
    )


# --- Sample fixtures (OpenTitan I2C). Clearly labeled; not real tool runs. ---

_SAMPLE_SIM_LOG = """SAMPLE FIXTURE — fictional VCS/UVM sim log for verif-assistant memory tests. Not a real run.
Chronologic VCS simulator copyright (c) Synopsys Inc.
Command: simv +UVM_TESTNAME=i2c_target_stretch_timeout
UVM_INFO @ 1000: reporter [RNTST] Running test i2c_target_stretch_timeout...
UVM_INFO @ 250000: uvm_test_top.env.scoreboard [STRETCH] target holding SCL low (cio_scl_i observed 0) after ACQ FIFO full
UVM_ERROR @ 850000: uvm_test_top.env.scoreboard [STRETCH_TIMEOUT] TIMEOUT_CTRL expired: stretch_timeout interrupt fired, cio_scl_i still 0
UVM_ERROR @ 850200: uvm_test_top.env.virtual_sequencer [NACK] unexpected NACK after stretch timeout on write data byte; expected ACK once software popped ACQ FIFO
UVM_INFO @ 850400: uvm_test_top.env [STOP] bus released after NACK, test ending
Test i2c_target_stretch_timeout FAILED
UVM_ERROR :    2
"""

_SAMPLE_COMPILE_LOG = """SAMPLE FIXTURE — fictional VCS compile log for verif-assistant memory tests. Not a real run.
Chronologic VCS compiler
Compiling module i2c_controller_fsm (rtl/i2c_controller_fsm.sv)
Compiling module i2c (rtl/i2c.sv)
Note: cio_scl_i is connected to i2c_controller_fsm.scl_i
CPU time: 4.2 seconds
Compile successful. 0 errors, 1 warning.
"""

_SAMPLE_VERDI_NOTE = """SAMPLE FIXTURE — Verdi-exported text failure note (not a waveform / FSDB / VPD).
Failure: i2c_target_stretch_timeout
Time: 850000 ns
Related signals: cio_scl_i=0, cio_scl_o=0, stretch_timeout=1, acq_fifo_full=1, stretch_predict_cnt_expired=1
Message: Target held SCL low past TIMEOUT_CTRL.VAL. Controller FSM still sampled scl_i (cio_scl_i) low after the stretch-detect delay (1 output flop + t_r + input synchronizer).
Source window: rtl/i2c_controller_fsm.sv clock-stretch detect, approximately lines 160-181.
"""


def _write_sample_file(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = body if body.endswith("\n") else body + "\n"
    path.write_text(text, encoding="utf-8")


def seed_sample_memory(store: MemoryStore) -> list[MemoryItem]:
    """Upsert labeled OpenTitan I2C sample memory items and their text sources.

    These are fixtures for local packing tests, not results from a real sim.
    Waveform files are not created or referenced.
    """
    sample_root = store.path.parent / "samples"
    sim_log = sample_root / "sim" / "i2c_target_stretch_timeout.log"
    compile_log = sample_root / "compile" / "vcs_compile_i2c.log"
    verdi_note = sample_root / "verdi" / "i2c_stretch_timeout.failure.txt"
    _write_sample_file(sim_log, _SAMPLE_SIM_LOG)
    _write_sample_file(compile_log, _SAMPLE_COMPILE_LOG)
    _write_sample_file(verdi_note, _SAMPLE_VERDI_NOTE)

    written: list[MemoryItem] = []
    extras = {"sample": True}

    written.append(
        store.write(
            "conclusion",
            "Confirmed from the I2C Theory of Operation: a target pauses a transaction by "
            "holding SCL low. This design stretches the clock in three cases — after the "
            "address is received but before the ACQ FIFO push; before the (N)ACK bit completes "
            "during a write; and after the controller-transmitter ACK during a read. Software "
            "is notified via acq_stretch or tx_stretch. This is a sample fixture.",
            "doc/theory_of_operation.md",
            185,
            191,
            title="Target stretches SCL in three documented cases",
            tags=["sample", "target", "clock-stretching"],
            symbols=["SCL", "ACQ FIFO", "tx_stretch", "acq_stretch"],
            extras=extras,
        )
    )
    sim_lines = sim_log.read_text(encoding="utf-8").splitlines()
    # Cite the two UVM_ERROR lines in the fixture log.
    err_lines = [i + 1 for i, line in enumerate(sim_lines) if "UVM_ERROR" in line]
    fail_start, fail_end = (err_lines[0], err_lines[-1]) if err_lines else (6, 8)
    written.append(
        store.write_from_file(
            "failing_case",
            sim_log,
            path=str(sim_log),
            start_line=fail_start,
            end_line=fail_end,
            title="i2c_target_stretch_timeout: stretch timeout then unexpected NACK",
            tags=["sample", "failing", "target", "clock-stretching", "stretch-timeout", "nack"],
            symbols=["cio_scl_i", "TIMEOUT_CTRL", "stretch_timeout"],
            extras=extras,
        )
    )
    # Full sim log as a tool_result (plain text, not a waveform).
    written.append(
        store.write_from_file(
            "tool_result",
            sim_log,
            path=str(sim_log),
            title="VCS sim log: i2c_target_stretch_timeout (UVM_ERROR)",
            tags=["sample", "vcs", "sim", "tool-check", "target", "clock-stretching"],
            symbols=["cio_scl_i", "TIMEOUT_CTRL", "stretch_timeout"],
            extras={"sample": True, "tool": "vcs_sim"},
        )
    )
    written.append(
        store.write_from_file(
            "tool_result",
            compile_log,
            path=str(compile_log),
            title="VCS compile log: i2c / i2c_controller_fsm",
            tags=["sample", "vcs", "compile", "tool-check"],
            symbols=["cio_scl_i", "scl_i", "i2c_controller_fsm"],
            extras={"sample": True, "tool": "vcs_compile"},
        )
    )
    written.append(
        store.write(
            "conclusion",
            "The controller FSM does not see cio_scl_i by that name: i2c.sv ties cio_scl_i to "
            "i2c_controller_fsm.scl_i. Stretch is detected only after the host releases SCL and "
            "a minimum round-trip delay (output flop + t_r + 2-cycle synchronizer) has elapsed; "
            "if scl_i is still low, the target is stretching. thigh must be >= 4 so stretches "
            "are not missed. This is a sample fixture.",
            "rtl/i2c_controller_fsm.sv",
            171,
            181,
            title="Controller FSM detects target stretch on scl_i (cio_scl_i)",
            tags=["sample", "controller", "clock-stretching"],
            symbols=["cio_scl_i", "scl_i", "stretch_predict_cnt_expired", "thigh"],
            extras=extras,
        )
    )
    written.append(
        store.write_from_file(
            "failing_case",
            verdi_note,
            path=str(verdi_note),
            title="Verdi text export: stretch timeout, cio_scl_i held low",
            tags=["sample", "verdi", "text-export", "stretch-timeout"],
            symbols=["cio_scl_i", "cio_scl_o", "stretch_timeout", "acq_fifo_full"],
            extras={"sample": True, "tool": "verdi_text_export", "not_waveform": True},
        )
    )
    written.extend(seed_nack_memory(store, persist=True))
    return written


# Documented Controller NACK handling, cited from the in-repo Theory of Operation.
# This is a curated spec summary, not a lab-confirmed failure and not a
# stretch-timeout sample log.
_NACK_CONCLUSION_TEXT = (
    "From the I2C Theory of Operation (documented IP behavior, not a lab failure "
    "and not a stretch-timeout sample log): if the Controller Module transmits a "
    "byte and the 9th bit is a NACK from the Target/Bus, the controller_halt "
    "interrupt is usually asserted (modulo FDATA.NAKOK). While controller_halt is "
    "asserted, the Controller FSM halts until CONTROLLER_EVENTS.NACK is cleared. "
    "Software typically either (1) ends the transaction by setting "
    "CTRL.ENABLEHOST to 0 and clearing the FIFOs, or (2) clears the FIFOs and "
    "starts a new transfer without ending the transaction, writing a new FMTFIFO "
    "entry with FDATA.START set to create a repeated start. Software should then "
    "clear CONTROLLER_EVENTS.NACK. controller_halt is a CIP status type and does "
    "not clear by writing INTR_STATE.CONTROLLER_HALT; all contributing "
    "CONTROLLER_EVENTS bits must be cleared. If software is slow, "
    "HOST_NACK_HANDLER_TIMEOUT can automatically end the transaction with a STOP "
    "and halt again in idle, setting CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT "
    "(which also holds controller_halt until cleared). On the first unexpected "
    "NACK halt the transaction is still ongoing and SCL is held low; after a "
    "NACK-handling timeout or ENABLEHOST being cleared, a STOP is sent and the "
    "FSM halts in bus idle with SDA and SCL released."
)


def seed_nack_memory(store: MemoryStore, *, persist: bool = True) -> list[MemoryItem]:
    """Upsert a cited Controller NACK handling conclusion.

    Facts are taken from doc/theory_of_operation.md:88-110 only. This is not a
    stretch-timeout fixture and must not be treated as a confirmed silicon
    failure.
    """
    item = store.write(
        "conclusion",
        _NACK_CONCLUSION_TEXT,
        "doc/theory_of_operation.md",
        88,
        110,
        title="Controller halt-on-NACK and software recovery",
        tags=["controller", "nack", "halt", "host-nack-handler", "from-spec"],
        symbols=[
            "controller_halt",
            "CONTROLLER_EVENTS.NACK",
            "FDATA.NAKOK",
            "CTRL.ENABLEHOST",
            "FDATA.START",
            "HOST_NACK_HANDLER_TIMEOUT",
            "UNHANDLED_NACK_TIMEOUT",
        ],
        extras={
            "from_spec": True,
            "not_stretch_timeout_log": True,
            "confirmed_lab_result": False,
        },
        persist=persist,
    )
    return [item]
