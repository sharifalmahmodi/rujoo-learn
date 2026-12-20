#!/usr/bin/env python3
"""Run the disclosed scheduling simulator and merge results into
docs/evaluation.json. Simulation only -- see docs/benchmarks.md for what
this can and cannot claim."""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from rujoo.simulator import run_benchmark  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--learners", type=int, default=60)
    parser.add_argument("--seeds", default="11,22,33")
    args = parser.parse_args()
    seeds = tuple(int(s) for s in args.seeds.split(","))
    results = run_benchmark(seeds=seeds, learners=args.learners)
    eval_path = os.path.join(ROOT, "docs/evaluation.json")
    existing = {}
    if os.path.exists(eval_path):
        try:
            existing = json.load(open(eval_path, encoding="utf-8"))
        except ValueError:
            existing = {}
    existing["scheduling_simulation"] = {
        "note": "Disclosed simulator; ground truth differs from planner model. "
                "Not evidence of learning gains with real children.",
        "learners_per_seed": args.learners, "seeds": list(seeds),
        "days": 180, "session_budget_minutes": 24,
        "policies": results,
    }
    with open(eval_path, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=1, ensure_ascii=False)
    print(json.dumps(results, indent=1))
