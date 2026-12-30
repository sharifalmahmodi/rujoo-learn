"""Disclosed simulator for scheduling policies.

There is no public dataset of children returning from interrupted schooling
to a shared device, so scheduling is measured here and labelled as
simulation everywhere it is reported. The ground truth deliberately
differs from the planner's model (different learning rate, decay exponent
and noise) so a policy cannot win by matching its own assumptions.
Parameters are anchored to ASSISTments 2009-2010: first-opportunity
correct rate 0.604 rising to ~0.70 by the fourth opportunity.

Policies compared: curriculum order, weakest-first, due-first (lowest
retrievability, FSRS-style), random, and RUJOO (plus ablations).
"""
from __future__ import annotations

import math
import random

from .curriculum import default_curriculum
from .mastery import LearnerState, SkillState
from .request import (MAX_BUDGET_MINUTES, MAX_SIM_DAYS, MAX_SIM_LEARNERS,
                      MAX_SIM_SEEDS, RequestContractError, check_int,
                      check_number)
from .rujoo import Rujoo


class TrueLearner:
    """Hidden ground truth the policies never see directly."""

    def __init__(self, curriculum, rng):
        self.mastery, self.stability, self.last_day = {}, {}, {}
        order = curriculum.topological_order()
        frontier = rng.randint(4, 16)  # how far schooling had reached
        for i, sid in enumerate(order):
            if i < frontier:
                self.mastery[sid] = min(0.97, max(0.15, rng.gauss(0.72, 0.18)))
                self.stability[sid] = rng.uniform(6, 40)
            else:
                self.mastery[sid] = rng.uniform(0.02, 0.18)
                self.stability[sid] = rng.uniform(1, 4)
            self.last_day[sid] = -rng.uniform(0, 20)

    def retrievability(self, sid, day):
        gap = max(day - self.last_day[sid], 0.0)
        return (1.0 + gap / (7.0 * max(self.stability[sid], 0.2))) ** -0.85

    def practice(self, curriculum, sid, day, rng):
        skill = curriculum.skills[sid]
        readiness = min([self.mastery[p] * self.retrievability(p, day)
                         for p in skill.prerequisites] or [1.0])
        p = min(0.97, max(0.03,
                          self.mastery[sid] * (0.30 + 0.70 * self.retrievability(sid, day))
                          + 0.22 * (1 - skill.difficulty)))
        correct = rng.random() < p
        zone = math.exp(-((p - 0.70) / 0.32) ** 2)
        gain = 0.34 * zone * (1 - self.mastery[sid]) * (0.30 + 0.70 * readiness)
        if not correct:
            gain *= 0.55  # feedback still teaches, less than success
        self.mastery[sid] = min(0.99, self.mastery[sid] + gain)
        if correct:
            self.stability[sid] = min(365.0, self.stability[sid] * (1.7 + 1.8 * zone))
        else:
            self.stability[sid] = max(0.6, self.stability[sid] * 0.55)
        self.last_day[sid] = day
        return correct, p

    def retained(self, curriculum, day):
        total = weight = 0.0
        for sid, skill in curriculum.skills.items():
            total += skill.importance * self.mastery[sid] * self.retrievability(sid, day)
            weight += skill.importance
        return total / weight

    def mastered(self, day):
        return sum(1 for sid in self.mastery
                   if self.mastery[sid] * self.retrievability(sid, day) >= 0.75)


def _observed(curriculum, learner_id, true, rng, noise=0.12):
    """Noisy teacher view: estimates, not truth."""
    obs = LearnerState(learner_id)
    for sid in curriculum.skills:
        est = min(0.98, max(0.02, true.mastery[sid] + rng.gauss(0, noise)))
        obs.skills[sid] = SkillState(
            mastery=est, stability_days=max(1.0, true.stability[sid] * rng.uniform(0.6, 1.5)),
            attempts=3 if true.mastery[sid] > 0.3 else 0,
            correct=int(3 * est), last_seen_days_ago=max(0.0, -true.last_day[sid]),
            uncertainty=0.35 if true.mastery[sid] > 0.3 else 0.9)
    obs.total_attempts = sum(s.attempts for s in obs.skills.values())
    obs.total_correct = sum(s.correct for s in obs.skills.values())
    return obs


def _policy_items(policy, curriculum, obs, budget, rng, planner):
    minutes = 3.0
    count = int(budget // minutes)
    order = curriculum.topological_order()
    if policy == "rujoo" or policy.startswith("rujoo-"):
        return [i.skill_id for i in planner.plan(obs, budget_minutes=budget).items]
    if policy == "curriculum":
        ranked = [s for s in order if obs.skills[s].mastery < 0.85] or order
    elif policy == "weakest":
        ranked = sorted(order, key=lambda s: obs.skills[s].mastery)
    elif policy == "due":
        ranked = sorted(order, key=lambda s: obs.skills[s].retrievability()
                        if obs.skills[s].attempts else 0.5)
    elif policy == "random":
        ranked = order[:]
        rng.shuffle(ranked)
    else:
        raise ValueError(policy)
    return ranked[:count]


def run_policy(policy, seed, learners=120, days=180, budget=24.0, curriculum=None):
    # Resource envelope (0.9.0): learners x days sessions were
    # unbounded (5 learners x 100,000 days = 201,432 items; the CLI
    # benchmark door multiplied that by 27 policy/seed runs).
    learners = check_int("learners", learners, 1, MAX_SIM_LEARNERS)
    days = check_number("days", days, 0, MAX_SIM_DAYS)
    budget = check_number("budget", budget, 0, MAX_BUDGET_MINUTES)
    curriculum = curriculum or default_curriculum()
    rng = random.Random(seed)
    planner_kwargs = {}
    if policy == "rujoo-no-unlock":
        planner_kwargs["unlock_weight"] = 0.0
    elif policy == "rujoo-no-diagnostic":
        planner_kwargs["diagnostic_weight"] = 0.0
    elif policy == "rujoo-point-horizon":
        planner_kwargs["horizons"] = [(7, 1.0)]
    elif policy == "rujoo-no-frustration":
        planner_kwargs["frustration_weight"] = 0.0
    planner = Rujoo(curriculum, **planner_kwargs)
    retained, mastered, wasted, items_total = [], [], 0, 0
    for n in range(learners):
        lrng = random.Random(rng.random())
        true = TrueLearner(curriculum, lrng)
        obs = _observed(curriculum, f"learner-{n}", true, lrng)
        day = 0.0
        while day < days:
            # Irregular attendance: short gaps, weekly gaps, interruptions.
            roll = lrng.random()
            if roll < 0.55:
                gap = lrng.uniform(2, 5)
            elif roll < 0.85:
                gap = lrng.uniform(7, 21)
            else:
                gap = lrng.uniform(30, 75)  # displacement / closure / illness
            day += gap
            if day >= days:
                break
            for st in obs.skills.values():
                st.last_seen_days_ago += gap
            items = _policy_items(policy, curriculum, obs, budget, lrng, planner)
            for sid in items:
                correct, p_true = true.practice(curriculum, sid, day, lrng)
                items_total += 1
                if p_true > 0.95 or p_true < 0.25:
                    wasted += 1
                obs.record(sid, correct, days_since_last_session=0.0)
        retained.append(true.retained(curriculum, days + 30))
        mastered.append(true.mastered(days + 30))
    retained_sorted = sorted(retained)
    worst_quartile = retained_sorted[: max(1, len(retained) // 4)]
    return {
        "policy": policy,
        "retained_mastery": round(sum(retained) / len(retained), 4),
        "worst_quartile_retained": round(sum(worst_quartile) / len(worst_quartile), 4),
        "mastered_skills": round(sum(mastered) / len(mastered), 2),
        "wasted_item_share": round(wasted / items_total, 4) if items_total else 0.0,
        "items": items_total,
    }


POLICIES = ["curriculum", "weakest", "due", "random", "rujoo",
            "rujoo-no-unlock", "rujoo-no-diagnostic",
            "rujoo-point-horizon", "rujoo-no-frustration"]


def run_benchmark(seeds=(11, 22, 33), learners=120):
    bounded_seeds = []
    for seed in seeds:
        if len(bounded_seeds) >= MAX_SIM_SEEDS:
            raise RequestContractError(
                f"seeds has more than {MAX_SIM_SEEDS} entries, "
                f"exceeding the {MAX_SIM_SEEDS} resource envelope")
        bounded_seeds.append(seed)
    seeds = bounded_seeds
    check_int("learners", learners, 1, MAX_SIM_LEARNERS)
    results = {}
    for policy in POLICIES:
        runs = [run_policy(policy, seed, learners=learners) for seed in seeds]
        results[policy] = {
            key: round(sum(r[key] for r in runs) / len(runs), 4)
            for key in ("retained_mastery", "worst_quartile_retained",
                        "mastered_skills", "wasted_item_share")}
    return results
