"""Command line: demo, plan, sheet, serve, worker, pack, token, benchmark, gate."""
from __future__ import annotations

import argparse
import json
import os
import sys

from .curriculum import default_curriculum
from .mastery import LearnerState, SkillState
from .packs import export_pack, import_pack
from .report import learner_sheet
from .request import (MAX_BUDGET_MINUTES, MAX_CLI_BENCHMARK_LEARNERS,
                      MAX_ID_CHARS, MAX_PACK_BYTES, MAX_SCENARIO_BYTES,
                      RequestContractError, check_int, check_number,
                      check_str, loads_json_strict, short_repr)
from .rujoo import Rujoo
from .server import learner_to_state, serve, state_to_learner
from .store import Store


def demo_learner():
    """A learner returning after six weeks away (illustrative state)."""
    learner = LearnerState("demo-learner")
    known = {"whole-numbers": 0.92, "addition-subtraction": 0.88,
             "multiplication": 0.74, "division": 0.55, "ordering-decimals": 0.6,
             "fractions-intro": 0.48, "integers": 0.4}
    for sid, mastery in known.items():
        learner.skills[sid] = SkillState(
            mastery=mastery, stability_days=14.0, attempts=12,
            correct=int(12 * mastery), last_seen_days_ago=42.0, uncertainty=0.3)
    learner.total_attempts = 84
    learner.total_correct = 55
    return learner


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rujoo", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="print a return-after-interruption plan")
    p_plan = sub.add_parser("plan", help="plan for a stored learner")
    p_plan.add_argument("learner_id"); p_plan.add_argument("--db", default="rujoo.db")
    p_plan.add_argument("--minutes", type=float, default=24)
    p_sheet = sub.add_parser("sheet", help="Arabic teacher sheet")
    p_sheet.add_argument("learner_id"); p_sheet.add_argument("--db", default="rujoo.db")
    p_sheet.add_argument("--minutes", type=float, default=24)
    p_serve = sub.add_parser("serve", help="run API + Arabic console")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--db", default="rujoo.db")
    p_worker = sub.add_parser("worker", help="nightly replan sweep")
    p_worker.add_argument("--db", default="rujoo.db"); p_worker.add_argument("--once", action="store_true")
    p_pack = sub.add_parser("pack", help="export/import an offline pack")
    p_pack.add_argument("action", choices=["export", "import"])
    p_pack.add_argument("file"); p_pack.add_argument("--db", default="rujoo.db")
    p_token = sub.add_parser("token", help="create an API token")
    p_token.add_argument("role", choices=["teacher", "coordinator", "admin"])
    p_token.add_argument("--db", default="rujoo.db"); p_token.add_argument("--label", default="")
    p_bench = sub.add_parser("benchmark", help="run the disclosed simulator benchmark")
    p_bench.add_argument("--learners", type=int, default=40)
    p_gate = sub.add_parser(
        "gate", help="CI learning-equity gate: baseline vs candidate policy")
    p_gate.add_argument("--baseline", required=True)
    p_gate.add_argument("--candidate", required=True)
    p_gate.add_argument("--max-retained-drop-pct", type=float, default=2.0)
    p_gate.add_argument("--max-worst-quartile-drop-pp", type=float, default=2.0)
    p_gate.add_argument("--max-mastered-drop-pct", type=float, default=5.0)
    p_gate.add_argument("--max-wasted-increase-pp", type=float, default=2.0)
    p_gate.add_argument("--format", choices=["text", "json"], default="text")
    args = parser.parse_args(argv)
    curriculum = default_curriculum()
    try:
        return _dispatch(args, curriculum)
    except (RequestContractError, ValueError, OSError) as exc:
        # Named refusal, exit 3 (0.4.0): before, --minutes nan planned
        # unbounded, an unknown learner planned against a phantom
        # state, and a bad pack file crashed with a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 3


def _dispatch(args, curriculum):

        if args.command == "demo":
            learner = demo_learner()
            plan = Rujoo(curriculum).plan(learner, budget_minutes=24)
            print(learner_sheet(curriculum, learner, plan, "متعلم عائد بعد انقطاع"))
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=1))
        elif args.command == "plan":
            check_str("learner_id", args.learner_id, max_length=MAX_ID_CHARS)
            check_number("budget_minutes (--minutes)", args.minutes, 0,
                         MAX_BUDGET_MINUTES)
            store = Store(args.db)
            if not store.has_learner(args.learner_id):
                raise RequestContractError(
                    f"unknown learner_id {short_repr(args.learner_id)}")
            learner = state_to_learner(args.learner_id, store.load_state(args.learner_id))
            plan = Rujoo(curriculum).plan(learner, budget_minutes=args.minutes)
            store.save_plan(args.learner_id, plan.to_dict())
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=1))
        elif args.command == "sheet":
            check_str("learner_id", args.learner_id, max_length=MAX_ID_CHARS)
            check_number("budget_minutes (--minutes)", args.minutes, 0,
                         MAX_BUDGET_MINUTES)
            store = Store(args.db)
            if not store.has_learner(args.learner_id):
                raise RequestContractError(
                    f"unknown learner_id {short_repr(args.learner_id)}")
            learner = state_to_learner(args.learner_id, store.load_state(args.learner_id))
            plan = Rujoo(curriculum).plan(learner, budget_minutes=args.minutes)
            print(learner_sheet(curriculum, learner, plan))
        elif args.command == "serve":
            if not 0 <= args.port <= 65535:
                raise RequestContractError(
                    f"port must be between 0 and 65535, got {args.port}")
            serve(args.host, args.port, args.db, curriculum)
        elif args.command == "worker":
            from .worker import run_once
            print(json.dumps(run_once(args.db), ensure_ascii=False, indent=1))
        elif args.command == "pack":
            store = Store(args.db)
            if args.action == "export":
                pack = export_pack(store, curriculum)
                with open(args.file, "w", encoding="utf-8") as fh:
                    json.dump(pack, fh, ensure_ascii=False)
                print(f"exported {len(pack['learners'])} learners -> {args.file}")
            else:
                # Resource envelope (0.9.0): file size refused by
                # name before the pack is read whole into memory.
                if os.path.getsize(args.file) > MAX_PACK_BYTES:
                    raise RequestContractError(
                        f"pack file exceeds the {MAX_PACK_BYTES}-byte "
                        f"resource envelope")
                with open(args.file, encoding="utf-8") as fh:
                    # Strict (0.8.0): duplicate keys / NaN refused by
                    # name (exit 3) before checksum or any write.
                    pack = loads_json_strict(fh.read())
                print(f"imported {import_pack(store, pack)} learners")
        elif args.command == "token":
            store = Store(args.db)
            print(store.create_token(args.role, args.label))
            print("Store this token now; only its hash is kept.", file=sys.stderr)
        elif args.command == "gate":
            from .gate import GateRefusal, compare_scenarios
            def _load(path, label):
                try:
                    if os.path.getsize(path) > MAX_SCENARIO_BYTES:
                        raise GateRefusal(
                            f"scenario file exceeds the "
                            f"{MAX_SCENARIO_BYTES}-byte resource envelope")
                    with open(path, encoding="utf-8") as fh:
                        return loads_json_strict(fh.read())
                except (OSError, ValueError) as exc:
                    raise GateRefusal(f"{label} {path}: {exc}") from exc
            try:
                result = compare_scenarios(
                    _load(args.baseline, "baseline"),
                    _load(args.candidate, "candidate"),
                    max_retained_drop_pct=args.max_retained_drop_pct,
                    max_worst_quartile_drop_pp=args.max_worst_quartile_drop_pp,
                    max_mastered_drop_pct=args.max_mastered_drop_pct,
                    max_wasted_increase_pp=args.max_wasted_increase_pp)
            except GateRefusal as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 3
            if args.format == "json":
                print(json.dumps(result, ensure_ascii=False, indent=1))
            else:
                b, c = result["baseline"], result["candidate"]
                print(f"baseline {b['policy']}: retained "
                      f"{b['retained_mastery']} worst-quartile "
                      f"{b['worst_quartile_retained']} mastered "
                      f"{b['mastered_skills']} wasted {b['wasted_item_share']}")
                print(f"candidate {c['policy']}: retained "
                      f"{c['retained_mastery']} worst-quartile "
                      f"{c['worst_quartile_retained']} mastered "
                      f"{c['mastered_skills']} wasted {c['wasted_item_share']}")
                for v in result["violations"]:
                    print(f"FAIL: {v}")
                print("PASS" if result["passed"] else "FAIL")
            return 0 if result["passed"] else 1
        elif args.command == "benchmark":
            check_int("learners (--learners)", args.learners, 1,
                      MAX_CLI_BENCHMARK_LEARNERS)
            from .simulator import run_benchmark
            print(json.dumps(run_benchmark(learners=args.learners), indent=1))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
