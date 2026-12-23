"""Before/after benchmark for the allocate_class equity weight (0.2.0).

Old rule (0.1.0): behind = 1 - mean(raw mastery over touched skills).
New rule (0.2.0): behind = 1 - importance-weighted mean over ALL
curriculum skills of mastery x retrievability (missing skill = 0).

Disclosed simulator, paired cohorts (same seeds both arms): 40 learners,
device rounds every 7 days for 180 days, 240 device-minutes per round
(6 min/learner average), per-learner cap 36, observed state holds only
touched skills (the deployment store shape). Retained mastery is measured
30 days after day 180. Simulation, not a classroom claim.

Run: python scripts/equity_benchmark.py [--seeds 11,22,33,44,55]
Writes docs/equity-allocation.json.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo.curriculum import default_curriculum
from rujoo.mastery import LearnerState, SkillState
from rujoo.rujoo import Rujoo, SessionPlan
from rujoo.simulator import TrueLearner

CUR = default_curriculum()
PLANNER = Rujoo(CUR)


def observed(learner_id, true, rng, noise=0.12):
    obs = LearnerState(learner_id)
    for sid in CUR.skills:
        if true.mastery[sid] <= 0.3:
            continue  # deployment shape: only touched skills are stored
        est = min(0.98, max(0.02, true.mastery[sid] + rng.gauss(0, noise)))
        obs.skills[sid] = SkillState(
            mastery=est,
            stability_days=max(1.0, true.stability[sid] * rng.uniform(0.6, 1.5)),
            attempts=3, correct=int(3 * est),
            last_seen_days_ago=max(0.0, -true.last_day[sid]), uncertainty=0.35)
    obs.total_attempts = sum(s.attempts for s in obs.skills.values())
    obs.total_correct = sum(s.correct for s in obs.skills.values())
    return obs


def behind_old(learner):
    vals = [learner.skills[s].mastery for s in learner.skills] or [0.0]
    return 1.0 - (sum(vals) / len(vals))


def behind_new(learner):
    total = weight = 0.0
    for sid, skill in CUR.skills.items():
        st = learner.skills.get(sid)
        retained = st.mastery * st.retrievability() if st and st.attempts else 0.0
        total += skill.importance * retained
        weight += skill.importance
    return 1.0 - (total / weight if weight else 0.0)


def allocate(learners, total_minutes, behind_fn, cap=36.0):
    weights = {l.learner_id: 0.5 + behind_fn(l) for l in learners}
    total_weight = sum(weights.values()) or 1.0
    plans, spent = {}, 0.0
    for learner in sorted(learners, key=lambda l: -weights[l.learner_id]):
        share = min(cap, total_minutes * weights[learner.learner_id] / total_weight)
        share = min(share, total_minutes - spent)
        if share < 3.0:
            plans[learner.learner_id] = SessionPlan(learner.learner_id, [], share)
            continue
        plan = PLANNER.plan(learner, budget_minutes=share,
                            max_new=max(PLANNER.max_new, int(share // 6)))
        plans[learner.learner_id] = plan
        spent += plan.total_minutes
    return plans


def run_arm(behind_fn, seed, learners=40, days=180, round_gap=7,
            device_minutes=240.0):
    rng = random.Random(seed)
    cohort = []
    for n in range(learners):
        lrng = random.Random(rng.random())
        true = TrueLearner(CUR, lrng)
        cohort.append([true, observed(f"learner-{n}", true, lrng), lrng, 0.0])
    initial = sorted(range(learners),
                     key=lambda i: cohort[i][0].retained(CUR, 0))
    bottom_half = set(initial[: learners // 2])
    day = 0.0
    while day + round_gap <= days:
        day += round_gap
        for _true, obs, _lrng, _mins in cohort:
            for st in obs.skills.values():
                st.last_seen_days_ago += round_gap
        plans = allocate([c[1] for c in cohort], device_minutes, behind_fn)
        for i, (true, obs, lrng, _mins) in enumerate(cohort):
            plan = plans[obs.learner_id]
            cohort[i][3] += plan.total_minutes
            for item in plan.items:
                correct, _p = true.practice(CUR, item.skill_id, day, lrng)
                obs.record(item.skill_id, correct, days_since_last_session=0.0)
    retained = [c[0].retained(CUR, days + 30) for c in cohort]
    mastered = [c[0].mastered(days + 30) for c in cohort]
    ordered = sorted(retained)
    total_min = sum(c[3] for c in cohort)
    return {
        "mean_retained": sum(retained) / len(retained),
        "worst_quartile": sum(ordered[: len(ordered) // 4]) / (len(ordered) // 4),
        "mastered": sum(mastered) / len(mastered),
        "bottom_half_minutes_share": (
            sum(cohort[i][3] for i in bottom_half) / total_min if total_min else 0.0),
        "total_minutes": total_min,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", default="11,22,33,44,55")
    args = parser.parse_args()
    seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    result = {"seeds": seeds, "learners_per_cohort": 40, "days": 180,
              "device_minutes_per_round": 240, "round_gap_days": 7,
              "note": "disclosed simulator, paired cohorts; not a classroom claim"}
    for name, fn in (("old_touched_raw_mastery", behind_old),
                     ("new_all_skills_retained", behind_new)):
        runs = [run_arm(fn, s) for s in seeds]
        result[name] = {k: round(sum(r[k] for r in runs) / len(runs), 4)
                        for k in runs[0]}
        result[name]["per_seed"] = [{k: round(v, 4) for k, v in r.items()}
                                    for r in runs]
        print(name, {k: v for k, v in result[name].items() if k != "per_seed"})
    out = os.path.join(os.path.dirname(__file__), "..", "docs",
                       "equity-allocation.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1)
    print("wrote", os.path.normpath(out))


if __name__ == "__main__":
    main()
