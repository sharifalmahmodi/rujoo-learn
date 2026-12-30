"""Teacher sheets: printable Arabic plan + class summary (plain text)."""
from __future__ import annotations

from .request import MAX_CLASS_SUMMARY_LEARNERS, RequestContractError


def learner_sheet(curriculum, learner, plan, learner_name=""):
    lines = []
    title = learner_name or learner.learner_id
    lines.append(f"خطة جلسة الاستدراك — {title}")
    lines.append(f"الوقت المتاح: {plan.budget_minutes:.0f} دقيقة | "
                 f"المخطط: {plan.total_minutes:.0f} دقيقة | "
                 f"عدد المهارات: {len(plan.items)}")
    lines.append("-" * 56)
    for i, item in enumerate(plan.items, 1):
        skill = curriculum.skills[item.skill_id]
        tag = " [فحص]" if item.is_diagnostic else (" [جديدة]" if item.is_new else "")
        lines.append(f"{i}. {skill.name_ar}{tag} — {item.minutes:.0f} دقائق")
        lines.append(f"   احتمال النجاح المتوقع: {item.predicted_success:.0%} | {item.reason_ar}")
    lines.append("-" * 56)
    lines.append("إذا غاب المتعلم أسابيع، أعد توليد الخطة عند عودته: "
                 "رجوع يعيد حساب ما نُسي وما يجب فحصه أولًا.")
    return "\n".join(lines)


def class_summary(curriculum, learners):
    """Where the class stands, skill by skill (teacher/coordinator view)."""
    bounded = []
    for learner in learners:
        if len(bounded) >= MAX_CLASS_SUMMARY_LEARNERS:
            raise RequestContractError(
                f"learners has more than {MAX_CLASS_SUMMARY_LEARNERS} "
                f"entries, exceeding the {MAX_CLASS_SUMMARY_LEARNERS} "
                f"resource envelope")
        bounded.append(learner)
    learners = bounded
    rows = []
    for sid, skill in curriculum.skills.items():
        vals = [l.skills[sid].mastery for l in learners if sid in l.skills]
        if not vals:
            continue
        rows.append((sid, skill.name_ar, sum(vals) / len(vals),
                     sum(1 for v in vals if v >= 0.75), len(vals)))
    rows.sort(key=lambda r: r[2])
    lines = ["ملخص الصف — أضعف المهارات أولًا", "-" * 56]
    for sid, name, mean, mastered, n in rows:
        lines.append(f"{name}: متوسط الإتقان {mean:.0%} | أتقنها {mastered}/{n}")
    return "\n".join(lines)
