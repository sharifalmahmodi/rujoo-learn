"""Rujoo Learn — catch-up learning after interrupted schooling.

RUJOO (Return-Uncertainty Joint Opportunity Optimizer) by
Sharif Ahmed Mohammed Musaed AL-MAHMODI. MIT licensed.
AI assistance was used in building this project; the algorithm design,
evaluation protocol and claims are documented in docs/algorithms.md.
"""
from .curriculum import Curriculum, Skill, default_curriculum, load_curriculum
from .mastery import BKT, LearnerState, SkillState, predict_correct
from .request import (MAX_BUDGET_MINUTES, MAX_HORIZON_POINTS,
                      MAX_LEARNERS_PER_ALLOCATION, MAX_PACK_LEARNERS,
                      MAX_PLAN_ITEMS,
                      MAX_SKILLS, MAX_TOTAL_MINUTES, MAX_WORKER_LEARNERS,
                      RequestContractError)
from .rujoo import Rujoo, SessionPlan

__version__ = "0.9.0"
__all__ = ["Curriculum", "Skill", "default_curriculum", "load_curriculum",
           "BKT", "LearnerState", "SkillState", "predict_correct",
           "Rujoo", "SessionPlan", "RequestContractError", "__version__",
           "MAX_BUDGET_MINUTES", "MAX_TOTAL_MINUTES", "MAX_HORIZON_POINTS",
           "MAX_LEARNERS_PER_ALLOCATION", "MAX_SKILLS", "MAX_PACK_LEARNERS",
           "MAX_PLAN_ITEMS",
           "MAX_WORKER_LEARNERS"]
