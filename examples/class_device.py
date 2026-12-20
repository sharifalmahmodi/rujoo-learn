from rujoo import LearnerState, Rujoo, SkillState, default_curriculum

curriculum = default_curriculum()
learners = []
for name, level in [("ahead", 0.85), ("middle", 0.5), ("behind", 0.2)]:
    learner = LearnerState(name)
    for sid in list(curriculum.skills)[:12]:
        learner.skills[sid] = SkillState(mastery=level, attempts=10,
                                         correct=int(10 * level),
                                         last_seen_days_ago=30)
    learners.append(learner)
plans = Rujoo(curriculum).allocate_class(learners, total_minutes=60)
for learner_id, plan in plans.items():
    print(learner_id, plan.total_minutes, "min",
          [i.skill_id for i in plan.items])
