"""Eval pyramid entry points: L0 replay/selfcheck, smoke dry-run.

Usage (from repo root):
  python -m src.gen.eval_cli replay --artifacts <work-tree> [--group main]
  python -m src.gen.eval_cli l0
  python -m src.gen.eval_cli smoke --dry-run [--run-dir <dir>]

A real smoke run needs a model step executor and is deliberately not
wired here: the layer discipline (config, stop policy, metering,
checkpoint) lives in gen.eval_layers so any harness can drive it;
this CLI resolves and validates the plan without model calls.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .eval_layers import Checkpoint, layer_config, smoke_plan
from .evalset import load_evalset, selfcheck, validate_evalset
from .replay import replay


def _root(arg: str | None) -> Path:
    return Path(arg) if arg else Path.cwd()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eval_cli")
    parser.add_argument("--root", default=None, help="repo root")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_replay = sub.add_parser("replay", help="L0 verdict replay")
    p_replay.add_argument("--artifacts", required=True)
    p_replay.add_argument("--group", default=None)
    p_replay.add_argument("--out", default=None)

    sub.add_parser("l0", help="validate + gold selfcheck formal path")

    p_smoke = sub.add_parser("smoke", help="smoke sentinel layer")
    p_smoke.add_argument("--dry-run", action="store_true",
                         help="resolve plan only; no model calls")
    p_smoke.add_argument("--run-dir", default=None)

    args = parser.parse_args(argv)
    root = _root(args.root)

    if args.cmd == "replay":
        result = replay(root, Path(args.artifacts), group=args.group)
        text = json.dumps(result, indent=2, ensure_ascii=False)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps(result["summary"], ensure_ascii=False))
        return 0

    if args.cmd == "l0":
        es = load_evalset(root)
        problems = validate_evalset(es)
        if problems:
            print(json.dumps({"validate_problems": problems},
                             ensure_ascii=False))
            return 1
        records = selfcheck(es)
        print(json.dumps({
            "freeze_digest": es.freeze_digest(),
            "validate_problems": [],
            "selfcheck_questions": len(records),
        }, ensure_ascii=False))
        return 0

    if args.cmd == "smoke":
        if not args.dry_run:
            print("smoke real run requires a harness step executor; "
                  "use --dry-run to resolve the plan", file=sys.stderr)
            return 2
        es = load_evalset(root)
        problems = validate_evalset(es)
        if problems:
            print(json.dumps({"validate_problems": problems},
                             ensure_ascii=False))
            return 1
        plan = smoke_plan([q.id for q in es.questions])
        pending = plan["jobs"]
        if args.run_dir:
            pending = Checkpoint(Path(args.run_dir), "smoke").pending(
                plan["jobs"])
        print(json.dumps({
            "layer": "smoke", "dry_run": True,
            "freeze_digest": es.freeze_digest(),
            "config": plan["config"], "jobs": plan["jobs"],
            "pending": pending,
        }, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
