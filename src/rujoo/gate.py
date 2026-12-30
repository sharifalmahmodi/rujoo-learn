"""CI learning-equity gate (0.6.0): fail a pipeline when a scheduling-policy
change collapses retained mastery for the worst quartile of returning
learners.

Before 0.6.0 Rujoo had no gate subcommand and no GitHub Action, so swapping
the RUJOO planner for plain curriculum order passed any pipeline silently —
`rujoo benchmark` exits 0 whatever it prints. On the shipped fixture
(seed 7, 24 simulated learners, disclosed simulator), curriculum order
retains materially less than RUJOO and its worst quartile falls further:
a mean-only check cannot see who gets left behind. `rujoo gate` runs a
baseline and a candidate scenario on the same simulator seed/cohort and
compares retained mastery, worst-quartile retained mastery, mastered
skills and wasted-item share.

This is a policy gate over the disclosed simulator, not classroom
outcomes: thresholds are the operator's choice, and passing does not
prove learning gains. Scenarios are parsed strictly; anything
uninterpretable is refused by name (CLI exit 3).
"""
from __future__ import annotations

import math

from .request import short_repr
from .simulator import run_policy

POLICIES = ("rujoo", "rujoo-no-unlock", "rujoo-no-diagnostic",
            "rujoo-point-horizon", "rujoo-no-frustration",
            "curriculum", "weakest", "due", "random")


class GateRefusal(ValueError):
    """Scenario refused by name (CLI exit 3)."""


_KEYS = {"policy", "seed", "learners", "days", "budget_minutes"}


def _num(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or not lo <= value <= hi:
        raise GateRefusal(f"{name} must be a number in [{lo}, {hi}], "
                          f"got {short_repr(value)}")
    return float(value)


def _int(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not lo <= value <= hi:
        raise GateRefusal(f"{name} must be an int in [{lo}, {hi}], "
                          f"got {short_repr(value)}")
    return value


def parse_scenario(body, label="scenario"):
    if not isinstance(body, dict):
        raise GateRefusal(f"{label} must be a JSON object")
    unknown = set(body) - _KEYS
    if unknown:
        shown = ", ".join(short_repr(u, 40)
                          for u in sorted(unknown, key=str)[:8])
        raise GateRefusal(f"{label}: unknown keys {shown}")
    policy = body.get("policy", "rujoo")
    if policy not in POLICIES:
        raise GateRefusal(
            f"{label}.policy {short_repr(policy)} not in {POLICIES}")
    return {
        "policy": policy,
        "seed": _int(body.get("seed", 7), f"{label}.seed", 0, 2**31 - 1),
        "learners": _int(body.get("learners", 24), f"{label}.learners", 4, 500),
        "days": _int(body.get("days", 180), f"{label}.days", 7, 730),
        "budget_minutes": _num(body.get("budget_minutes", 24),
                               f"{label}.budget_minutes", 1, 240),
    }


def scenario_metrics(body, label="scenario") -> dict:
    s = parse_scenario(body, label)
    r = run_policy(s["policy"], seed=s["seed"], learners=s["learners"],
                   days=s["days"], budget=s["budget_minutes"])
    return {**s, "retained_mastery": r["retained_mastery"],
            "worst_quartile_retained": r["worst_quartile_retained"],
            "mastered_skills": r["mastered_skills"],
            "wasted_item_share": r["wasted_item_share"],
            "items": r["items"]}


def _drop_pct(base, cand):
    if base == 0:
        return float("inf") if cand < 0 else 0.0
    return 100.0 * (base - cand) / base


def compare_scenarios(baseline, candidate, max_retained_drop_pct=2.0,
                      max_worst_quartile_drop_pp=2.0,
                      max_mastered_drop_pct=5.0,
                      max_wasted_increase_pp=2.0) -> dict:
    for name, v in (("max_retained_drop_pct", max_retained_drop_pct),
                    ("max_worst_quartile_drop_pp",
                     max_worst_quartile_drop_pp),
                    ("max_mastered_drop_pct", max_mastered_drop_pct),
                    ("max_wasted_increase_pp", max_wasted_increase_pp)):
        _num(v, name, 0, 1e9)
    b_s, c_s = parse_scenario(baseline, "baseline"), \
        parse_scenario(candidate, "candidate")
    for key in ("seed", "learners", "days", "budget_minutes"):
        if b_s[key] != c_s[key]:
            raise GateRefusal(
                f"baseline/candidate {key} differ ({b_s[key]} vs "
                f"{c_s[key]}); compare like with like")
    b, c = scenario_metrics(baseline, "baseline"), \
        scenario_metrics(candidate, "candidate")
    violations = []
    for metric, delta, limit in (
            ("retained_mastery",
             _drop_pct(b["retained_mastery"], c["retained_mastery"]),
             max_retained_drop_pct),
            ("mastered_skills",
             _drop_pct(b["mastered_skills"], c["mastered_skills"]),
             max_mastered_drop_pct)):
        if delta > limit:
            violations.append(
                f"{metric} dropped {delta:.2f}% "
                f"({b[metric]} -> {c[metric]}), limit {limit}%")
    drop_pp = 100.0 * (b["worst_quartile_retained"]
                       - c["worst_quartile_retained"])
    if drop_pp > max_worst_quartile_drop_pp:
        violations.append(
            f"worst_quartile_retained dropped {drop_pp:.2f}pp "
            f"({b['worst_quartile_retained']:.1%} -> "
            f"{c['worst_quartile_retained']:.1%}), "
            f"limit {max_worst_quartile_drop_pp}pp")
    wasted_pp = 100.0 * (c["wasted_item_share"] - b["wasted_item_share"])
    if wasted_pp > max_wasted_increase_pp:
        violations.append(
            f"wasted_item_share increased {wasted_pp:.2f}pp "
            f"({b['wasted_item_share']:.1%} -> "
            f"{c['wasted_item_share']:.1%}), "
            f"limit {max_wasted_increase_pp}pp")
    return {"passed": not violations, "violations": violations,
            "baseline": b, "candidate": c,
            "thresholds": {
                "max_retained_drop_pct": max_retained_drop_pct,
                "max_worst_quartile_drop_pp": max_worst_quartile_drop_pp,
                "max_mastered_drop_pct": max_mastered_drop_pct,
                "max_wasted_increase_pp": max_wasted_increase_pp}}
