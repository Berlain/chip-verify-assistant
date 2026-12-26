"""Design-generation pipeline (direction B, B1 skeleton)."""

from .pipeline import (
    GenError,
    Spec,
    artifact_paths,
    gen_gate,
    gen_register,
    generation_rules,
    deterministic_interface_repair,
    normalize_artifacts,
    load_spec,
    parse_spec_text,
)

from .loop import (classify_tb_quality, formal_repair_prompt,
                   remap_historical_tb_quality,
                   tb_repair_prompt)

from .formal import (
    FORMAL_GRADES,
    FormalError,
    audit_assertion_weakening,
    audit_assumptions,
    build_spec_mapping,
    extract_immediate_assertions,
    parse_checker_annotations,
    single_clock_checker_src,
    spec_clauses,
    checker_rule_hits,
    classify_counterexample,
    compare_formal_distributions,
    distribution_of,
    parse_assertions,
    run_formal,
    summarize_counterexample,
    translate_body,
    translate_checker,
)

from .envelope import (
    EnvelopeError,
    attempt_key,
    dedupe_receipts,
    envelope_errors,
    estimate_tokens_chars4,
    find_duplicate_receipt,
    find_idempotency_conflict,
    is_duplicate_receipt,
    make_envelope,
    make_receipt,
    receipt_errors,
    receipt_key,
    receipt_summary,
    render_receipt_summary,
    repair_dispatch,
    repair_receipt,
    validate_envelope,
    validate_receipt,
)

from .case_ledger import (
    CaseLedger,
    LedgerError,
    case_errors,
    ledger_errors,
)

from .review import (
    ReviewError,
    checklist_for,
    file_review_disagreements,
    finding_errors,
    review_dispatch,
    review_prompt,
    review_receipt,
    validate_findings,
    wall_clock_increment,
)

from .debug_agent import (
    DebugError,
    debug_dispatch,
    debug_prompt,
    debug_receipt,
    evidence_ref_errors,
    hypothesis_errors,
    is_excluded_repeat,
    normalize_hypothesis,
    record_debug_outcome,
    run_claim_checks,
    validate_evidence_refs,
)

from .concurrency import (
    CAPACITY_PRESETS,
    ROLE_PRIORITY,
    ConcurrencyError,
    TokenScheduler,
    capacity_errors,
    task_weight,
)

from .strategy import (
    evaluate_gen_stop,
    select_evidence,
    validate_outer_replan,
    validate_strategy_sketch,
)

__all__ = ["classify_tb_quality", "tb_repair_prompt",
           "remap_historical_tb_quality", "GenError", "Spec", "artifact_paths", "gen_gate",
           "gen_register", "generation_rules",
           "deterministic_interface_repair",
           "normalize_artifacts", "load_spec", "parse_spec_text",
           "evaluate_gen_stop", "select_evidence",
           "validate_outer_replan", "validate_strategy_sketch",
           "EnvelopeError", "attempt_key", "dedupe_receipts",
           "envelope_errors", "estimate_tokens_chars4",
           "find_duplicate_receipt", "find_idempotency_conflict",
           "is_duplicate_receipt", "make_envelope", "make_receipt",
           "receipt_errors", "receipt_key", "receipt_summary",
           "render_receipt_summary", "repair_dispatch",
           "repair_receipt", "validate_envelope", "validate_receipt",
           "CaseLedger", "LedgerError", "case_errors",
           "ledger_errors", "ReviewError", "checklist_for",
           "file_review_disagreements", "finding_errors",
           "review_dispatch", "review_prompt", "review_receipt",
           "validate_findings", "wall_clock_increment",
           "DebugError", "debug_dispatch", "debug_prompt",
           "debug_receipt", "evidence_ref_errors",
           "hypothesis_errors", "is_excluded_repeat",
           "normalize_hypothesis", "record_debug_outcome",
           "run_claim_checks", "validate_evidence_refs"]
