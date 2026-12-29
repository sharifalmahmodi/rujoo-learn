"""Measure prerequisite closure of RUJOO session plans (0.7.0).

RUJOO's contract: a skill is only scheduled when every prerequisite is
already solid (mastery >= prereq_threshold) or scheduled earlier in the
same plan. The greedy pass honours that, but the local-swap improvement
pass scored trial plans without rechecking the skills that stayed: a
swap could remove a foundation skill and keep its dependents, and the
plan-value function still counted the now-blocked dependents at full
value. This benchmark builds a deterministic grid of returning-learner
states, plans at three budgets, and checks every plan item against the
closure rule, plus the budget and max_new caps.

Pre-registered bars (printed before measuring):
  * closure violations == 0 (items whose prerequisite is neither solid
    nor earlier in the plan)
  * plans with a closure violation == 0
  * budget violations == 0 and max_new violations == 0
  * mean total plan value >= 95% of the legacy 0.6.0 mean on the same
    grid (fixing closure must not collapse plan quality; legacy plans
    counted blocked skills at full value, so some drop is honest)

Legacy 0.6.0 numbers below were measured live on the unmodified code
with this script before the fix. Headline model/simulator metrics are
not re-run.
"""
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from rujoo.curriculum import default_curriculum  # noqa: E402
from rujoo.mastery import LearnerState, SkillState  # noqa: E402
from rujoo.rujoo import Rujoo  # noqa: E402

# Measured live on unmodified 0.6.0 with this script (filled in before
# the fix was implemented; see docs/prerequisite-closure.json history).
LEGACY_0_6_0 = {
    "grid": {"seeds": 150, "budgets": [12.0, 24.0, 36.0], "plans": 450},
    "items": 3568,
    "closure_violations": 25,
    "plans_with_violation": 22,
    "plans_with_violation_pct": 4.89,
    "allocate_closure_violations": 0,
    "budget_violations": 0,
    "max_new_violations": 0,
    "nonempty_plans": 450,
    "mean_total_value": 4.278,
    "mean_total_minutes": 23.79,
    "first_example": {
        "seed": 4, "budget_minutes": 36.0,
        "plan": ["whole-numbers", "addition-subtraction",
                 "multiplication", "division", "ordering-decimals",
                 "fractions-intro", "integers", "integer-operations",
                 "ratio-proportion", "equations-one-step",
                 "coordinate-plane", "area-perimeter"],
        "violations": [{"skill_id": "area-perimeter",
                        "prerequisite": "angles",
                        "prerequisite_mastery": 0.0}]},
}

SEEDS = range(150)
BUDGETS = (12.0, 24.0, 36.0)


def make_learner(curriculum, seed):
    rng = random.Random(seed)
    learner = LearnerState(f"learner-{seed}")
    for sid in curriculum.skills:
        if rng.random() < 0.6:
            mastery = rng.uniform(0, 0.95)
            learner.skills[sid] = SkillState(
                mastery=mastery,
                stability_days=rng.uniform(1, 60),
                attempts=rng.randint(1, 20),
                correct=int(10 * mastery),
                last_seen_days_ago=rng.uniform(0, 90),
                uncertainty=rng.uniform(0.1, 0.9))
    return learner


def closure_violations(curriculum, planner, learner, plan):
    """Items whose prerequisite is neither solid nor earlier in plan."""
    bad = []
    planned = set()
    for item in plan.items:
        for pre in curriculum.skills[item.skill_id].prerequisites:
            pm = learner.skills[pre].mastery if pre in learner.skills else 0.0
            if pre in planned:
                pm = max(pm, 0.65)  # planner's scheduled-earlier credit
            if pm < planner.prereq_threshold:
                bad.append({"skill_id": item.skill_id, "prerequisite": pre,
                            "prerequisite_mastery": round(pm, 3)})
        planned.add(item.skill_id)
    return bad


def measure():
    curriculum = default_curriculum()
    planner = Rujoo(curriculum)
    plans = items = violations = plans_with = 0
    budget_violations = max_new_violations = nonempty = 0
    total_value = total_minutes = 0.0
    first_example = None
    for seed in SEEDS:
        learner = make_learner(curriculum, seed)
        for budget in BUDGETS:
            plan = planner.plan(learner, budget_minutes=budget)
            bad = closure_violations(curriculum, planner, learner, plan)
            plans += 1
            items += len(plan.items)
            violations += len(bad)
            plans_with += 1 if bad else 0
            nonempty += 1 if plan.items else 0
            budget_violations += 1 if plan.total_minutes > budget + 1e-9 else 0
            new_count = sum(1 for i in plan.items if i.is_new)
            max_new_violations += 1 if new_count > planner.max_new else 0
            total_value += plan.total_value
            total_minutes += plan.total_minutes
            if bad and first_example is None:
                first_example = {
                    "seed": seed, "budget_minutes": budget,
                    "plan": [i.skill_id for i in plan.items],
                    "violations": bad}
    # Shared-device allocation door: same closure rule per learner plan.
    learners = [make_learner(curriculum, seed) for seed in range(12)]
    allocated = planner.allocate_class(learners, total_minutes=180.0)
    alloc_violations = sum(
        len(closure_violations(curriculum, planner, learner,
                               allocated[learner.learner_id]))
        for learner in learners)
    return {
        "grid": {"seeds": len(list(SEEDS)), "budgets": list(BUDGETS),
                 "plans": plans},
        "items": items,
        "closure_violations": violations,
        "plans_with_violation": plans_with,
        "plans_with_violation_pct": round(100.0 * plans_with / plans, 2),
        "allocate_closure_violations": alloc_violations,
        "budget_violations": budget_violations,
        "max_new_violations": max_new_violations,
        "nonempty_plans": nonempty,
        "mean_total_value": round(total_value / plans, 4),
        "mean_total_minutes": round(total_minutes / plans, 2),
        "first_example": first_example,
    }


def main():
    print("pre-registered bars: closure_violations == 0, "
          "plans_with_violation == 0, allocate_closure_violations == 0, "
          "budget_violations == 0, max_new_violations == 0, "
          "mean_total_value >= 95% of legacy 0.6.0 mean")
    current = measure()
    result = {"legacy_0_6_0": LEGACY_0_6_0, "current": current,
              "residual": "Closure is checked against the planner's own "
                          "rule (solid = mastery >= 0.55, scheduled-"
                          "earlier credit 0.65); it does not prove the "
                          "threshold itself is pedagogically right."}
    if LEGACY_0_6_0:
        legacy_mean = LEGACY_0_6_0["mean_total_value"]
        result["mean_value_retention_pct"] = round(
            100.0 * current["mean_total_value"] / legacy_mean, 2)
    with open(os.path.join(ROOT, "docs", "prerequisite-closure.json"),
              "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1, ensure_ascii=False)
    print(json.dumps(result, indent=1, ensure_ascii=False))
    if LEGACY_0_6_0 is None:
        print("legacy measurement only (LEGACY_0_6_0 not yet embedded)")
        return
    assert current["closure_violations"] == 0, current
    assert current["plans_with_violation"] == 0, current
    assert current["allocate_closure_violations"] == 0, current
    assert current["budget_violations"] == 0, current
    assert current["max_new_violations"] == 0, current
    assert result["mean_value_retention_pct"] >= 95.0, result
    print("prerequisite-closure benchmark OK -> "
          "docs/prerequisite-closure.json")


if __name__ == "__main__":
    main()
