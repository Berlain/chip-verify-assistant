"""Design-generation pipeline (direction B, B1 skeleton)."""

from .pipeline import (
    GenError,
    Spec,
    artifact_paths,
    gen_gate,
    gen_register,
    load_spec,
    parse_spec_text,
)

__all__ = ["GenError", "Spec", "artifact_paths", "gen_gate",
           "gen_register", "load_spec", "parse_spec_text"]
