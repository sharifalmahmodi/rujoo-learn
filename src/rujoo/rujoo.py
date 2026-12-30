"""RUJOO — Return-Uncertainty Joint Opportunity Optimizer.

Sharif Ahmed Mohammed Musaed AL-MAHMODI's algorithm for the session nobody
schedules for: a learner returns after an unknown absence, gets one short
session on a shared device, and nobody knows whether the next session is
tomorrow or in three months.

Spaced-repetition schedulers (SM-2, FSRS) assume you can choose the review
date. Knowledge tracing predicts but does not allocate. Curriculum order
ignores forgetting. RUJOO instead chooses *what fits in this session* to
maximise expected retained, prerequisite-unlocking mastery integrated over
a distribution of possible return horizons:

    value(skill) = E_H[ retained_mastery_after(H) - retained_mastery_now(H) ]
                   * importance
                   + unlock_weight   * downstream_value * readiness_gain
                   + diagnostic_weight * uncertainty * downstream_value
                   - frustration_penalty(predicted_success)

subject to: session minutes, a cap on brand-new skills, and prerequisite
closure (a skill is only scheduled when its prerequisites are already
solid or scheduled earlier in the same plan). Selection is greedy by
value-per-minute followed by a local-swap improvement pass, so a plan is
never worse than the greedy plan it started from.

Complexity: O(S log S + S * |H|) for S skills and horizon points |H|;
the swap pass is O(S * P) for plan size P. Memory O(S).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .request import (MAX_BUDGET_MINUTES, MAX_HORIZON_DAYS,
                      MAX_HORIZON_POINTS, MAX_HORIZON_PROBABILITY,
                      MAX_ID_CHARS, MAX_LEARNERS_PER_ALLOCATION,
                      MAX_PLAN_ITEMS, MAX_PLANNER_WEIGHT, MAX_SKILLS,
                      MAX_TOTAL_MINUTES,
                      RequestContractError, check_count, check_int,
                      check_number, check_str, short_repr)

# Default return-horizon distribution for interrupted schooling: the next
# session might be tomorrow, next week, next month, or after a term break.
DEFAULT_HORIZONS = [(1, 0.20), (7, 0.35), (30, 0.30), (90, 0.15)]


@dataclass
class PlanItem:
    skill_id: str
    minutes: float
    value: float
    predicted_success: float
    reason_ar: str
    reason_en: str
    is_new: bool = False
    is_diagnostic: bool = False


@dataclass
class SessionPlan:
    learner_id: str
    items: list = field(default_factory=list)
    budget_minutes: float = 0.0

    @property
    def total_minutes(self):
        return sum(i.minutes for i in self.items)

    @property
    def total_value(self):
        return sum(i.value for i in self.items)

    def to_dict(self):
        return {"learner_id": self.learner_id,
                "budget_minutes": self.budget_minutes,
                "total_minutes": self.total_minutes,
                "total_value": round(self.total_value, 4),
                "items": [dict(vars(i)) for i in self.items]}


def _zone(p, target=0.72, width=0.30):
    """Desirable-difficulty zone: learning gain peaks near p=0.72."""
    return math.exp(-((p - target) / width) ** 2)


def _retained(mastery, stability_days, horizon_days):
    return mastery * (1.0 + horizon_days / (9.0 * max(stability_days, 0.1))) ** -1.0


class Rujoo:
    def __init__(self, curriculum, horizons=None, unlock_weight=0.50,
                 diagnostic_weight=0.05, frustration_weight=0.25,
                 prereq_threshold=0.55, max_new=3, eta=0.30):
        self.curriculum = curriculum
        # Strict contract (0.4.0): a NaN budget/eta or negative horizon
        # weight used to flow through every comparison as False and
        # produce a plausible-looking plan that honoured nothing.
        raw_horizons = DEFAULT_HORIZONS if horizons is None else horizons
        # Resource envelope (0.9.0): score_skill loops the horizon
        # distribution for every skill on every greedy/swap pass, so
        # 20,000 horizon points made one 24-minute plan take ~12 s.
        # Count is refused by name as soon as it passes the cap,
        # before the pairs are validated or stored.
        pairs = []
        try:
            for d, p in raw_horizons:
                if len(pairs) >= MAX_HORIZON_POINTS:
                    raise RequestContractError(
                        f"horizons has more than {MAX_HORIZON_POINTS} "
                        f"points, exceeding the {MAX_HORIZON_POINTS}-point "
                        f"resource envelope")
                pairs.append((
                    check_number("horizon days", d, 0, MAX_HORIZON_DAYS,
                                 exclusive_minimum=True),
                    check_number("horizon probability", p, 0,
                                 MAX_HORIZON_PROBABILITY)))
        except (TypeError, ValueError) as exc:
            if isinstance(exc, RequestContractError):
                raise
            raise RequestContractError(
                "horizons must be (days, probability) pairs") from None
        total = sum(p for _, p in pairs)
        if not pairs or total <= 0:
            raise RequestContractError(
                "horizons need at least one pair with probability > 0")
        self.horizons = [(d, p / total) for d, p in pairs]
        self.unlock_weight = check_number("unlock_weight", unlock_weight, 0,
                                          MAX_PLANNER_WEIGHT)
        self.diagnostic_weight = check_number("diagnostic_weight",
                                              diagnostic_weight, 0,
                                              MAX_PLANNER_WEIGHT)
        self.frustration_weight = check_number("frustration_weight",
                                               frustration_weight, 0,
                                               MAX_PLANNER_WEIGHT)
        self.prereq_threshold = check_number("prereq_threshold",
                                             prereq_threshold, 0, 1)
        self.max_new = check_int("max_new", max_new, 0, MAX_SKILLS)
        self.eta = check_number("eta", eta, 0, 1)

    # -- scoring ---------------------------------------------------------
    def score_skill(self, learner, skill_id, planned=(), _cache=None):
        """Marginal value of practising skill_id in this session."""
        check_str("skill_id", skill_id, max_length=MAX_ID_CHARS)
        if skill_id not in self.curriculum.skills:
            raise RequestContractError(
                f"skill_id {short_repr(skill_id)} is not in the curriculum")
        skill = self.curriculum.skills[skill_id]
        # Exact memoisation within one plan() call (0.9.0): a score
        # depends on `planned` only through which of this skill's
        # prerequisites are planned, so that subset is the cache key.
        # Cached dicts are treated as read-only by the planner.
        cache_key = None
        if _cache is not None:
            cache_key = (skill_id, frozenset(
                pre for pre in skill.prerequisites if pre in planned))
            if cache_key in _cache:
                return _cache[cache_key]
        st = learner.skills.get(skill_id)
        from .mastery import SkillState
        st = st or SkillState()
        # Prerequisite readiness: how solid is the ground under this skill?
        readiness = 1.0
        for pre in skill.prerequisites:
            pst = learner.skills.get(pre)
            pm = pst.mastery if pst else 0.0
            if pre in planned:
                pm = max(pm, 0.65)  # scheduled earlier in this session
            readiness = min(readiness, pm)
        blocked = bool(skill.prerequisites) and readiness < self.prereq_threshold

        r_now = st.retrievability() if st.attempts else 0.0
        p_success = min(0.98, max(0.03,
                                  st.mastery * (0.35 + 0.65 * r_now)
                                  + 0.25 * (1 - skill.difficulty)
                                  + (0.10 if st.attempts == 0 else 0.0)))
        if st.attempts == 0:
            p_success = min(0.85, max(0.15, 0.55 * readiness + 0.25 * (1 - skill.difficulty)))

        gain = self.eta * _zone(p_success) * (1.0 - st.mastery) * (0.4 + 0.6 * readiness)
        mastery_after = min(0.99, st.mastery + gain)
        stability_after = min(365.0, max(st.stability_days, 1.0) * (1.8 + 2.2 * _zone(p_success)))
        expected = 0.0
        for days, prob in self.horizons:
            expected += prob * (_retained(mastery_after, stability_after, days)
                                - _retained(st.mastery, max(st.stability_days, 1.0), days))
        downstream = self.curriculum.downstream_weight(skill_id)
        unlock = self.unlock_weight * downstream * gain
        long_absence = st.last_seen_days_ago >= 21 or st.attempts == 0
        diagnostic = (self.diagnostic_weight * st.uncertainty
                      * (0.4 + downstream) if long_absence else 0.0)
        frustration = 0.0
        if p_success < 0.35:
            frustration = self.frustration_weight * (0.35 - p_success)
        elif p_success > 0.97:
            frustration = self.frustration_weight * (p_success - 0.97) * 2
        value = skill.importance * expected + unlock + diagnostic - frustration
        scored = {
            "skill_id": skill_id, "value": value, "blocked": blocked,
            "readiness": readiness, "p_success": p_success, "gain": gain,
            "expected_retained_gain": expected, "unlock": unlock,
            "diagnostic": diagnostic, "frustration": frustration,
            "is_new": st.attempts == 0,
            "is_diagnostic": bool(long_absence and diagnostic > 0.02),
            "minutes": skill.minutes,
        }
        if _cache is not None:
            _cache[cache_key] = scored
        return scored

    def _reason(self, scored):
        skill = self.curriculum.skills[scored["skill_id"]]
        if scored["is_diagnostic"] and scored["is_new"]:
            return ("مهارة جديدة: قياس نقطة البداية بعد الانقطاع",
                    "new skill: diagnostic probe after the interruption")
        if scored["is_diagnostic"]:
            return ("غاب عنها طويلًا: فحص ما بقي قبل البناء عليه",
                    "long absence: probe what remains before building on it")
        if scored["unlock"] > 0.05:
            return ("تفتح مهارات لاحقة كثيرة في المنهج",
                    "unlocks several downstream skills")
        if scored["p_success"] < 0.5:
            return ("أساس ضعيف يحتاج تثبيتًا الآن",
                    "weak foundation that needs repair now")
        return ("أعلى مكسب متوقع يبقى حتى الجلسة القادمة مهما تأخرت",
                "highest expected retained gain whenever the next session comes")

    # -- planning --------------------------------------------------------
    def plan(self, learner, budget_minutes=24.0, max_new=None):
        budget_minutes = check_number("budget_minutes", budget_minutes, 0,
                                      MAX_BUDGET_MINUTES)
        max_new = self.max_new if max_new is None else check_int(
            "max_new", max_new, 0, MAX_SKILLS)
        planned, chosen, used, new_count = [], [], 0.0, 0
        cache = {}
        # Greedy by value per minute, rescored as the plan grows so
        # prerequisite closure and diminishing returns are honoured.
        # Resource envelope (0.9.0): a session plan holds at most
        # MAX_PLAN_ITEMS items; before, a huge budget on a large
        # curriculum built plans of hundreds of items and the swap
        # pass cost grew with plan x curriculum x plan.
        while len(planned) < MAX_PLAN_ITEMS:
            best = None
            for sid in self.curriculum.skills:
                if sid in planned:
                    continue
                scored = self.score_skill(learner, sid,
                                          planned=set(planned),
                                          _cache=cache)
                if scored["blocked"] or scored["value"] <= 0:
                    continue
                if used + scored["minutes"] > budget_minutes:
                    continue
                if scored["is_new"] and new_count >= max_new:
                    continue
                density = scored["value"] / scored["minutes"]
                if best is None or density > best[0]:
                    best = (density, scored)
            if best is None:
                break
            scored = best[1]
            planned.append(scored["skill_id"])
            chosen.append(scored)
            used += scored["minutes"]
            new_count += 1 if scored["is_new"] else 0
        chosen = self._swap_improve(learner, chosen, budget_minutes,
                                    max_new, cache)
        # Order: prerequisites first, diagnostics early (they inform the
        # teacher), then by value density.
        order_index = self.curriculum.order_index()
        chosen.sort(key=lambda s: (order_index[s["skill_id"]], -s["value"]))
        # Rescore in plan order (0.7.0): the dicts above were scored
        # against whatever partial plan existed when each skill was
        # picked or swapped in, so their value/p_success could describe
        # a different plan than the one returned. Rescoring against the
        # actual earlier items also enforces closure at the output door:
        # a blocked item is dropped (and so are its dependents, which
        # then score blocked too) instead of being handed to a teacher.
        rescored, planned_ids = [], set()
        for scored in chosen:
            fresh = self.score_skill(learner, scored["skill_id"],
                                     planned=planned_ids, _cache=cache)
            if fresh["blocked"]:
                continue
            rescored.append(fresh)
            planned_ids.add(scored["skill_id"])
        chosen = rescored
        items = []
        for scored in chosen:
            reason_ar, reason_en = self._reason(scored)
            items.append(PlanItem(
                skill_id=scored["skill_id"], minutes=scored["minutes"],
                value=round(scored["value"], 4),
                predicted_success=round(scored["p_success"], 3),
                reason_ar=reason_ar, reason_en=reason_en,
                is_new=scored["is_new"], is_diagnostic=scored["is_diagnostic"]))
        return SessionPlan(learner.learner_id, items, budget_minutes)

    def _plan_value(self, learner, chosen, _cache=None):
        """Total value in plan order; -inf if closure is broken.

        Before 0.7.0 a blocked skill still counted at full value here,
        so the swap pass could remove a foundation skill, keep its
        dependents, and call the result an improvement (25 closure
        violations in 22 of 450 grid plans; docs/prerequisite-
        closure.json). A plan that schedules a skill whose prerequisite
        is neither solid nor earlier in the plan is not a worse plan --
        it is not a valid plan at all.
        """
        planned, total = set(), 0.0
        # Same scoring sequence as scanning the full topological
        # order (0.9.0), without the O(curriculum) scan per trial.
        order_index = self.curriculum.order_index()
        for sid in sorted({c["skill_id"] for c in chosen},
                          key=order_index.__getitem__):
            scored = self.score_skill(learner, sid, planned=planned,
                                      _cache=_cache)
            if scored["blocked"]:
                return float("-inf")
            total += scored["value"]
            planned.add(sid)
        return total

    def _swap_improve(self, learner, chosen, budget_minutes, max_new,
                      _cache=None):
        """Local search: replace one planned skill with one unplanned skill
        whenever total plan value rises. Never returns a worse plan."""
        if not chosen:
            return chosen
        current = self._plan_value(learner, chosen, _cache)
        improved = True
        rounds = 0
        while improved and rounds < 3:
            improved, rounds = False, rounds + 1
            chosen_ids = {c["skill_id"] for c in chosen}
            for out in list(chosen):
                for sid in self.curriculum.skills:
                    if sid in chosen_ids:
                        continue
                    trial = [c for c in chosen if c["skill_id"] != out["skill_id"]]
                    scored = self.score_skill(
                        learner, sid,
                        planned={c["skill_id"] for c in trial},
                        _cache=_cache)
                    if scored["blocked"] or scored["value"] <= 0:
                        continue
                    if sum(c["minutes"] for c in trial) + scored["minutes"] > budget_minutes:
                        continue
                    if sum(1 for c in trial if c["is_new"]) + (1 if scored["is_new"] else 0) > max_new:
                        continue
                    trial.append(scored)
                    value = self._plan_value(learner, trial, _cache)
                    if value > current + 1e-9:
                        chosen, current, improved = trial, value, True
                        break
                if improved:
                    break
        return chosen

    # -- shared-device class allocation ----------------------------------
    def allocate_class(self, learners, total_minutes, per_learner_cap=36.0):
        """Split one shared device's minutes across learners.

        Equity-weighted: the learner furthest behind gets the highest
        weight, so the device does not only serve the already-ahead.
        Returns {learner_id: SessionPlan} within total_minutes overall.

        "Behind" is 1 minus the importance-weighted retained mastery
        (mastery x retrievability) over ALL curriculum skills, with a
        missing skill counting as 0 retained. Averaging raw mastery over
        only the touched skills (the 0.1.0 rule) made a learner who had
        mastered a few early skills, or returned after a long absence
        with decayed retrievability, look ahead -- exactly the learners
        this weight exists to protect. Measured before/after in
        docs/benchmarks.md (scripts/equity_benchmark.py).
        """
        def behind(learner):
            total = weight = 0.0
            for sid, skill in self.curriculum.skills.items():
                st = learner.skills.get(sid)
                retained = (st.mastery * st.retrievability()
                            if st is not None and st.attempts else 0.0)
                total += skill.importance * retained
                weight += skill.importance
            return 1.0 - (total / weight if weight else 0.0)

        total_minutes = check_number("total_minutes", total_minutes, 0,
                                     MAX_TOTAL_MINUTES)
        per_learner_cap = check_number("per_learner_cap", per_learner_cap, 0,
                                       MAX_BUDGET_MINUTES)
        # Resource envelope (0.9.0): each learner costs a full plan;
        # count is refused as soon as it passes the cap, before any
        # planning (a generator is not drained unboundedly either).
        bounded = []
        for learner in learners:
            if len(bounded) >= MAX_LEARNERS_PER_ALLOCATION:
                raise RequestContractError(
                    f"learners has more than "
                    f"{MAX_LEARNERS_PER_ALLOCATION} entries, exceeding "
                    f"the {MAX_LEARNERS_PER_ALLOCATION}-learner resource "
                    f"envelope")
            bounded.append(learner)
        learners = bounded
        ids = [check_str("learner_id", l.learner_id,
                         max_length=MAX_ID_CHARS) for l in learners]
        seen, dup_set = set(), set()
        for i in ids:
            (dup_set if i in seen else seen).add(i)
        duplicates = sorted(dup_set)
        if duplicates:
            # Before 0.4.0 duplicates collapsed in the weights/plans
            # dicts: one entry silently overwrote the other and device
            # minutes vanished from the returned total.
            raise RequestContractError(
                f"duplicate learner_id(s) in allocation: "
                f"{', '.join(duplicates[:8])}")
        weights = {l.learner_id: 0.5 + behind(l) for l in learners}
        total_weight = sum(weights.values()) or 1.0
        plans, spent = {}, 0.0
        for learner in sorted(learners, key=lambda l: -weights[l.learner_id]):
            share = min(per_learner_cap,
                        total_minutes * weights[learner.learner_id] / total_weight)
            share = min(share, total_minutes - spent)
            if share < 3.0:
                plans[learner.learner_id] = SessionPlan(learner.learner_id, [], share)
                continue
            plan = self.plan(learner, budget_minutes=share,
                             max_new=max(self.max_new, int(share // 6)))
            plans[learner.learner_id] = plan
            spent += plan.total_minutes
        return plans
