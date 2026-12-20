from rujoo import Rujoo, default_curriculum
from rujoo.cli import demo_learner
from rujoo.report import learner_sheet

curriculum = default_curriculum()
learner = demo_learner()
plan = Rujoo(curriculum).plan(learner, budget_minutes=24)
print(learner_sheet(curriculum, learner, plan, "متعلم عائد بعد انقطاع"))
