"""Measure the 0.6.0 CI learning-equity gate on the shipped fixtures.

Legacy (0.5.0, measured live before the fix): `rujoo gate` was an invalid
choice (exit 2), there was no action.yml, and `rujoo benchmark` exited 0
whatever policy it printed. This script runs the fixed gate on the
passing/regressed fixtures plus refusal cases and writes
docs/ci-gate.json. Headline metrics are not re-run.
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from rujoo.gate import GateRefusal, compare_scenarios  # noqa: E402

FIX = os.path.join(ROOT, "examples", "ci-gate")


def load(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return json.load(fh)


def cli(*args):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    r = subprocess.run([sys.executable, "-m", "rujoo", *args],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    baseline, passing, regressed = (load("baseline.json"), load("passing.json"),
                                    load("regressed.json"))
    ok = compare_scenarios(baseline, passing)
    bad = compare_scenarios(baseline, regressed)
    refusals = []
    for label, cand in (
            ("unknown policy", {**passing, "policy": "magic"}),
            ("unknown key", {**passing, "polciy": "rujoo"}),
            ("seed mismatch", {**passing, "seed": 8}),
            ("learners bool", {**passing, "learners": True})):
        try:
            compare_scenarios(baseline, cand)
            refusals.append({"case": label, "refused": False})
        except GateRefusal as exc:
            refusals.append({"case": label, "refused": True,
                             "message": str(exc)})
    code_ok, out_ok = cli("gate", "--baseline", "examples/ci-gate/baseline.json",
                          "--candidate", "examples/ci-gate/passing.json")
    code_bad, out_bad = cli("gate", "--baseline",
                            "examples/ci-gate/baseline.json",
                            "--candidate", "examples/ci-gate/regressed.json")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        fh.write("{not json")
        broken = fh.name
    code_refused, out_refused = cli(
        "gate", "--baseline", "examples/ci-gate/baseline.json",
        "--candidate", broken)
    result = {
        "legacy_0_5_0": {"gate_subcommand": "invalid choice, exit 2",
                         "action_yml": "absent",
                         "benchmark_exit": "0 for every policy"},
        "passing": {"passed": ok["passed"], "cli_exit": code_ok,
                    "baseline": ok["baseline"], "candidate": ok["candidate"]},
        "regressed": {"passed": bad["passed"], "cli_exit": code_bad,
                      "violations": bad["violations"],
                      "candidate": bad["candidate"]},
        "refusals": refusals,
        "broken_json_cli_exit": code_refused,
        "broken_json_message": out_refused.splitlines()[-1] if out_refused else "",
        "residual": "Policy gate over the disclosed simulator, not "
                    "classroom outcomes; thresholds are operator choice.",
    }
    with open(os.path.join(ROOT, "docs", "ci-gate.json"), "w",
              encoding="utf-8") as fh:
        json.dump(result, fh, indent=1, ensure_ascii=False)
    print(out_ok)
    print(out_bad)
    print(json.dumps({"refusals": refusals,
                      "broken_json_cli_exit": code_refused}, indent=1))
    assert ok["passed"] and code_ok == 0
    assert not bad["passed"] and code_bad == 1 and bad["violations"]
    assert all(r["refused"] for r in refusals) and code_refused == 3
    print("ci-gate benchmark OK -> docs/ci-gate.json")


if __name__ == "__main__":
    main()
