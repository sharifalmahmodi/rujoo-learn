"""Before/after benchmark for session-scoped absence ageing (0.3.0).

Defect (<=0.2.0): LearnerState.record(days_since_last_session=G) added G to
last_seen_days_ago of every OTHER skill on EVERY response, and never aged
the practised skill before reading its spacing gap. The HTTP API exposes
the field per event, so a client reporting "returned after G days" on each
of n responses aged untouched skills n*G days.

Exposure on real data: ASSISTments 2009-2010 responses per
(user, assignment) -- an assignment is a session proxy, disclosed as such.
The pre-registered bar (median >= 5) did NOT trip (median 3); the ship
decision rests on the exact n*G defect plus response-weighted exposure.
Both are printed, not hidden.

Run: python scripts/session_gap_benchmark.py [--data assist2009.csv]
Writes docs/session-gap.json.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo.mastery import LearnerState, SkillState

GAP = 42.0
RESPONSES = 12


def fresh_learner():
    learner = LearnerState("replay")
    learner.skills["practised"] = SkillState(
        mastery=0.8, stability_days=10.0, attempts=10, correct=8,
        last_seen_days_ago=0.0, uncertainty=0.2)
    learner.skills["untouched"] = SkillState(
        mastery=0.8, stability_days=10.0, attempts=10, correct=8,
        last_seen_days_ago=0.0, uncertainty=0.2)
    learner.total_attempts = 20
    learner.total_correct = 16
    return learner


def legacy_replay():
    """0.2.0 record() ageing, emulated exactly for the before arm."""
    learner = fresh_learner()
    for _ in range(RESPONSES):
        for sid, st in learner.skills.items():
            if sid != "practised":
                st.last_seen_days_ago += GAP
        st = learner.skills["practised"]
        gap_days = st.last_seen_days_ago  # absence never added: stays 0
        st.last_seen_days_ago = 0.0
        bonus = 1.6 + min(gap_days, 60.0) / 30.0
        st.stability_days = min(365.0, st.stability_days * bonus)
    return learner


def fixed_replay():
    learner = fresh_learner()
    for _ in range(RESPONSES):
        learner.record("practised", True, days_since_last_session=GAP,
                       session_id="return-session")
    return learner


def assistments_exposure(path):
    counts = collections.Counter()
    rows = 0
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            rows += 1
            counts[(row["user_id"], row["assignment_id"])] += 1
    vals = list(counts.values())
    total = sum(vals)
    return {
        "rows": rows,
        "user_assignments": len(vals),
        "median_responses": statistics.median(vals),
        "mean_responses": round(statistics.mean(vals), 2),
        "share_assignments_over_1_response": round(
            sum(v > 1 for v in vals) / len(vals), 4),
        "share_assignments_10plus": round(
            sum(v >= 10 for v in vals) / len(vals), 4),
        "response_weighted_mean_multiplier": round(
            sum(v * v for v in vals) / total, 2),
        "share_responses_in_10plus": round(
            sum(v for v in vals if v >= 10) / total, 4),
        "preregistered_median_bar_5_tripped": statistics.median(vals) >= 5,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=None,
                        help="path to ASSISTments 2009-2010 csv (optional)")
    args = parser.parse_args()

    legacy, fixed = legacy_replay(), fixed_replay()
    # First-response spacing bonus: legacy read gap_days=0 (factor 1.6);
    # fixed reads the true 42-day absence (factor 1.6 + 42/30 = 3.0).
    first_fixed = fresh_learner()
    first_fixed.record("practised", True, days_since_last_session=GAP,
                       session_id="return-session")
    correct_r = (1.0 + GAP / (9.0 * 10.0)) ** -1.0
    result = {
        "gap_days": GAP,
        "responses_in_return_session": RESPONSES,
        "legacy_0_2_0": {
            "untouched_last_seen_days": legacy.skills["untouched"].last_seen_days_ago,
            "untouched_retrievability": round(
                legacy.skills["untouched"].retrievability(), 4),
            "practised_stability_days": round(
                legacy.skills["practised"].stability_days, 2),
            "first_response_bonus_factor": 1.6,
        },
        "fixed_0_3_0": {
            "untouched_last_seen_days": fixed.skills["untouched"].last_seen_days_ago,
            "untouched_retrievability": round(
                fixed.skills["untouched"].retrievability(), 4),
            "practised_stability_days": round(
                fixed.skills["practised"].stability_days, 2),
            "first_response_bonus_factor": round(
                first_fixed.skills["practised"].stability_days / 10.0, 2),
        },
        "correct_ageing_retrievability": round(correct_r, 4),
        "note": ("Legacy untouched age is n*G = 12*42 = 504 days for a "
                 "42-day absence; legacy practised-skill spacing bonus "
                 "used gap_days=0. Assignment is a session proxy."),
    }
    if args.data:
        result["assistments_2009_2010_exposure"] = assistments_exposure(args.data)
    out = os.path.join(os.path.dirname(__file__), "..", "docs", "session-gap.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
