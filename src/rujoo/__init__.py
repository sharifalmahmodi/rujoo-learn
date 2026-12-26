"""Rujoo Learn — catch-up learning after interrupted schooling.

RUJOO (Return-Uncertainty Joint Opportunity Optimizer) by
Sharif Ahmed Mohammed Musaed AL-MAHMODI. MIT licensed.
AI assistance was used in building this project; the algorithm design,
evaluation protocol and claims are documented in docs/algorithms.md.
"""
from .curriculum import Curriculum, Skill, default_curriculum, load_curriculum
from .mastery import BKT, LearnerState, SkillState, predict_correct
from .request import RequestContractError
from .rujoo import Rujoo, SessionPlan

__version__ = "0.5.0"
__all__ = ["Curriculum", "Skill", "default_curriculum", "load_curriculum",
           "BKT", "LearnerState", "SkillState", "predict_correct",
           "Rujoo", "SessionPlan", "RequestContractError", "__version__"]
