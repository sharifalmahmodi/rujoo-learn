"""Mastery estimation: adapted Performance Factors Analysis + BKT reference.

The shipped estimator is PFA (Pavlik et al.) adapted for interrupted
schooling: the original model uses only prior successes/failures on the
skill. The adaptation adds the learner's overall history, skill difficulty,
hint dependence, attempt burden, streak, and -- the interruption term --
how many interactions have passed since the skill was last touched. It is
fitted on ASSISTments 2009-2010 (see docs/benchmarks.md) and shipped as
weights in model.json; inference is pure Python, no dependencies.

Plain Bayesian Knowledge Tracing (Corbett & Anderson, 1995) is kept as the
reference implementation the adaptation is measured against.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field

_MODEL_PATH = os.path.join(os.path.dirname(__file__), "model.json")


def _load_model():
    try:
        with open(_MODEL_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


MODEL = _load_model()

FEATURES = ["logatt", "rate", "streak_cap", "loggap", "gap_big", "loguatt",
            "urate", "skillrate", "hintrate", "attcnt", "rate_logatt",
            "urate_skill", "failrate"]


@dataclass
class SkillState:
    """Everything the system believes about one learner on one skill."""
    mastery: float = 0.15          # estimated probability of knowing it
    stability_days: float = 3.0    # days for retrievability to fall to 0.9
    attempts: int = 0
    correct: int = 0
    streak: int = 0
    hints: int = 0
    attempt_burden: float = 0.0    # sum of attempt_count over responses
    last_seen_days_ago: float = 0.0
    uncertainty: float = 0.9       # 1 = we know nothing (new / long absence)

    @property
    def rate(self):
        return self.correct / self.attempts if self.attempts else 0.5

    def retrievability(self, days_ago=None):
        """Power-law forgetting (FSRS family): R = (1 + t/(9S))^-1."""
        t = self.last_seen_days_ago if days_ago is None else days_ago
        if self.attempts == 0:
            return 0.0
        return (1.0 + max(t, 0.0) / (9.0 * max(self.stability_days, 0.1))) ** -1.0

    def to_dict(self):
        return dict(vars(self))

    @classmethod
    def from_dict(cls, data):
        return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})


@dataclass
class LearnerState:
    learner_id: str
    skills: dict = field(default_factory=dict)   # skill_id -> SkillState
    total_attempts: int = 0
    total_correct: int = 0
    interactions_since: dict = field(default_factory=dict)  # skill -> gap count

    @property
    def overall_rate(self):
        return self.total_correct / self.total_attempts if self.total_attempts else 0.5

    def skill(self, skill_id):
        if skill_id not in self.skills:
            self.skills[skill_id] = SkillState()
        return self.skills[skill_id]

    def record(self, skill_id, correct, hint_count=0, attempt_count=1,
               days_since_last_session=0.0):
        """Fold one observed response into the state; returns new mastery."""
        for sid, st in self.skills.items():
            if sid != skill_id:
                self.interactions_since[sid] = self.interactions_since.get(sid, 0) + 1
                st.last_seen_days_ago += days_since_last_session
        st = self.skill(skill_id)
        st.attempts += 1
        st.correct += 1 if correct else 0
        st.streak = st.streak + 1 if correct else 0
        st.hints += hint_count
        st.attempt_burden += attempt_count
        gap_days = st.last_seen_days_ago
        st.last_seen_days_ago = 0.0
        self.interactions_since[skill_id] = 0
        self.total_attempts += 1
        self.total_correct += 1 if correct else 0
        # Stability grows when recall succeeds after a real gap (spacing
        # effect), shrinks on failure; mastery moves toward the evidence,
        # discounted when hints carried the answer.
        evidence = 1.0 if correct else 0.0
        if correct and hint_count:
            evidence = max(0.55, 1.0 - 0.15 * hint_count)
        step = 0.35 if st.attempts <= 3 else 0.22
        st.mastery = min(0.99, max(0.01, st.mastery + step * (evidence - st.mastery)))
        if correct:
            bonus = 1.6 + min(gap_days, 60.0) / 30.0
            st.stability_days = min(365.0, st.stability_days * bonus)
        else:
            st.stability_days = max(0.5, st.stability_days * 0.45)
        st.uncertainty = max(0.08, 0.9 / (1.0 + 0.55 * st.attempts))
        return st.mastery


def feature_vector(learner, skill_id, skill_rate=0.65):
    st = learner.skills.get(skill_id, SkillState())
    gap = learner.interactions_since.get(skill_id, 0)
    logatt = math.log1p(st.attempts)
    return {
        "logatt": logatt,
        "rate": st.rate,
        "streak_cap": min(st.streak, 5),
        "loggap": math.log1p(gap),
        "gap_big": 1.0 if gap >= 20 else 0.0,
        "loguatt": math.log1p(learner.total_attempts),
        "urate": learner.overall_rate,
        "skillrate": skill_rate,
        "hintrate": st.hints / st.attempts if st.attempts else 0.0,
        "attcnt": st.attempt_burden / st.attempts if st.attempts else 1.0,
        "rate_logatt": st.rate * logatt,
        "urate_skill": learner.overall_rate * skill_rate,
        "failrate": (st.attempts - st.correct) / st.attempts if st.attempts else 0.0,
    }


def predict_correct(learner, skill_id, skill_rate=None, model=None):
    """P(next response correct) from the adapted PFA weights."""
    model = model or MODEL
    if skill_rate is None and model:
        skill_rate = model.get("skill_rates", {}).get(skill_id,
                                                       model.get("global_rate", 0.65))
    if skill_rate is None:
        skill_rate = 0.65
    feats = feature_vector(learner, skill_id, skill_rate)
    if not model:
        st = learner.skills.get(skill_id, SkillState())
        return min(0.98, max(0.02, 0.5 * st.mastery + 0.5 * skill_rate))
    z = model["intercept"]
    for name in FEATURES:
        z += model["weights"][name] * (feats[name] - model["means"][name]) / model["sds"][name]
    return 1.0 / (1.0 + math.exp(-z))


class BKT:
    """Plain Bayesian Knowledge Tracing (reference / baseline)."""

    def __init__(self, p_l0=0.15, p_t=0.10, p_g=0.30, p_s=0.05, forget_tau=None):
        self.p_l0, self.p_t, self.p_g, self.p_s = p_l0, p_t, p_g, p_s
        self.forget_tau = forget_tau
        self.p_l = p_l0

    def predict(self, gap_interactions=0):
        p_l = self.p_l
        if self.forget_tau and gap_interactions:
            p_l = self.p_l0 + (p_l - self.p_l0) * math.exp(-gap_interactions / self.forget_tau)
        return p_l * (1 - self.p_s) + (1 - p_l) * self.p_g

    def update(self, correct, gap_interactions=0):
        if self.forget_tau and gap_interactions:
            self.p_l = self.p_l0 + (self.p_l - self.p_l0) * math.exp(
                -gap_interactions / self.forget_tau)
        if correct:
            post = self.p_l * (1 - self.p_s) / (
                self.p_l * (1 - self.p_s) + (1 - self.p_l) * self.p_g)
        else:
            post = self.p_l * self.p_s / (
                self.p_l * self.p_s + (1 - self.p_l) * (1 - self.p_g))
        self.p_l = post + (1 - post) * self.p_t
        return self.p_l
