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

from .loop import (classify_tb_quality,
                   remap_historical_tb_quality,
                   tb_repair_prompt)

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
           "validate_outer_replan", "validate_strategy_sketch"]
