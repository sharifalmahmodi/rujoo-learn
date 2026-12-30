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

from .request import (MAX_ATTEMPT_COUNT, MAX_GAP_DAYS, MAX_HINT_COUNT,
                      MAX_ID_CHARS, MAX_LEARNER_SKILLS, MAX_MODEL_BYTES,
                      MAX_MODEL_ENTRIES, MAX_SESSION_ID_CHARS,
                      RequestContractError, check_bool, check_int,
                      check_number, check_str, loads_json_strict,
                      short_repr)

_MODEL_PATH = os.path.join(os.path.dirname(__file__), "model.json")


FEATURES = ["logatt", "rate", "streak_cap", "loggap", "gap_big", "loguatt",
            "urate", "skillrate", "hintrate", "attcnt", "rate_logatt",
            "urate_skill", "failrate"]


class ModelContractError(ValueError):
    """The model artifact violated its contract; the message names it."""


def load_model(path=None):
    """Load and validate a model artifact (0.8.0).

    Before, plain ``json.load`` silently kept the last value of a
    duplicated key (a duplicate intercept -5 -> 5 predicted 0.986) and
    a NaN weight predicted NaN (docs/duplicate-key.json). Duplicate
    keys and NaN/Infinity constants are now refused by name, and the
    intercept plus every feature weight/mean/sd must be a finite
    number (sds positive) before the artifact is trusted.
    """
    model_path = path or _MODEL_PATH
    # Resource envelope (0.9.0): refuse an oversized artifact by name
    # before reading it whole into memory.
    if os.path.getsize(model_path) > MAX_MODEL_BYTES:
        raise ModelContractError(
            f"model artifact exceeds the {MAX_MODEL_BYTES}-byte "
            f"resource envelope")
    with open(model_path, encoding="utf-8") as fh:
        try:
            model = loads_json_strict(fh.read())
        except RequestContractError as exc:
            raise ModelContractError(f"model artifact: {exc}") from exc
    if type(model) is not dict:
        raise ModelContractError("model artifact must be a JSON object")
    for section in ("weights", "means", "sds", "skill_rates"):
        value = model.get(section)
        if section != "skill_rates" and type(value) is not dict:
            raise ModelContractError(
                f"model artifact {section} must be an object")
        if type(value) is dict and len(value) > MAX_MODEL_ENTRIES:
            raise ModelContractError(
                f"model artifact {section} has {len(value)} entries, "
                f"exceeding the {MAX_MODEL_ENTRIES} resource envelope")
    fields = [("intercept", model.get("intercept"))]
    for name in FEATURES:
        for section in ("weights", "means", "sds"):
            fields.append((f"{section}.{name}",
                           model[section].get(name)))
    for name, value in fields:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ModelContractError(
                f"model artifact {name} must be a finite number, "
                f"got {short_repr(value)}")
        if name.startswith("sds.") and value <= 0:
            raise ModelContractError(
                f"model artifact {name} must be > 0, got {value}")
    return model


def _load_model():
    # A missing or unparseable shipped artifact still falls back to the
    # declared heuristic in predict_correct; a duplicate-key / NaN /
    # contract-violating artifact is refused by name instead of being
    # silently trusted or silently dropped.
    try:
        return load_model()
    except (OSError, json.JSONDecodeError):
        return None


MODEL = _load_model()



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
    last_session_id: str = None     # session whose gap was already applied
    last_gap_days: float = None     # gap value already applied (no-id path)

    @property
    def overall_rate(self):
        return self.total_correct / self.total_attempts if self.total_attempts else 0.5

    def skill(self, skill_id):
        if skill_id not in self.skills:
            self.skills[skill_id] = SkillState()
        return self.skills[skill_id]

    def age(self, days):
        """Age every skill by `days` (the absence before a return session).

        Applies to ALL skills, including the one about to be practised, so
        its spacing gap is the true absence. Negative or non-finite gaps
        are refused rather than silently rewinding or poisoning the state.
        """
        days = check_number("days_since_last_session", days, 0,
                            MAX_GAP_DAYS)
        for st in self.skills.values():
            st.last_seen_days_ago += days
        return days

    def begin_session(self, days_since_last_session=0.0, session_id=None):
        """Apply the return-session absence once; returns True if applied.

        The absence is a property of the session, not of each response.
        Before 0.3.0 record() added it to every other skill on every
        response, so a client reporting "back after G days" on each of n
        responses aged untouched skills n*G days and never aged the
        practised skill (measured in docs/session-gap.json). With a
        session_id, repeat calls for the same session are no-ops; without
        one, an explicit begin_session() call always ages.
        """
        if session_id is not None:
            check_str("session_id", session_id,
                      max_length=MAX_SESSION_ID_CHARS)
        if session_id is not None and session_id == self.last_session_id:
            return False
        self.age(days_since_last_session)
        if session_id is not None:
            self.last_session_id = session_id
        self.last_gap_days = float(days_since_last_session)
        return True

    def record(self, skill_id, correct, hint_count=0, attempt_count=1,
               days_since_last_session=0.0, session_id=None):
        """Fold one observed response into the state; returns new mastery.

        days_since_last_session is applied once per session (see
        begin_session): pass session_id to identify the session exactly.
        Without one, a repeated identical consecutive gap is treated as
        the same session and applied once; a gap of 0 re-arms it, so the
        send-gap-once-then-0 pattern also works. Two distinct sessions
        with the identical gap and no session_id are indistinguishable
        from one session -- that is what session_id is for.
        """
        # Strict contract (0.4.0): no coercions. Before, a negative
        # hint_count made evidence > 1 and inflated mastery, and
        # attempt_count <= 0 poisoned the burden feature silently.
        check_str("skill_id", skill_id, max_length=MAX_ID_CHARS)
        check_bool("correct", correct)
        check_int("hint_count", hint_count, 0, MAX_HINT_COUNT)
        check_int("attempt_count", attempt_count, 1, MAX_ATTEMPT_COUNT)
        if session_id is not None:
            check_str("session_id", session_id,
                      max_length=MAX_SESSION_ID_CHARS)
        gap = check_number("days_since_last_session",
                           days_since_last_session, 0, MAX_GAP_DAYS)
        # Resource envelope (0.9.0): record() touches every known
        # skill (interactions_since), so unbounded distinct skill_ids
        # made recording quadratic and the state unbounded. Refuse a
        # new skill past the cap before any ageing/mutation.
        if skill_id not in self.skills \
                and len(self.skills) >= MAX_LEARNER_SKILLS:
            raise RequestContractError(
                f"learner skills has {len(self.skills)} entries; a new "
                f"skill_id exceeds the {MAX_LEARNER_SKILLS} resource "
                f"envelope")
        if session_id is not None:
            self.begin_session(gap, session_id=session_id)
        elif gap > 0:
            if gap != self.last_gap_days:
                self.begin_session(gap)
        else:
            self.last_gap_days = None
        for sid in self.skills:
            if sid != skill_id:
                self.interactions_since[sid] = self.interactions_since.get(sid, 0) + 1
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
