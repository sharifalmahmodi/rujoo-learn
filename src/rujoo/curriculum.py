"""Curriculum graph: skills, prerequisites, and validation.

A curriculum is a DAG of skills. Each skill carries an Arabic and English
name, an estimated practice cost in minutes, a difficulty in [0, 1] and an
importance weight (how much downstream learning depends on it). The bundled
graph is a grades 4-9 mathematics spine written for Arabic classrooms; a
deployment replaces it with its own JSON through ``load_curriculum``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .request import (MAX_CURRICULUM_TEXT_CHARS, MAX_ID_CHARS,
                      MAX_NAME_CHARS, MAX_PREREQUISITES_PER_SKILL,
                      MAX_SKILL_IMPORTANCE, MAX_SKILL_MINUTES, MAX_SKILLS,
                      MIN_SKILL_MINUTES, RequestContractError, check_count,
                      check_number, check_str, loads_json_strict,
                      short_repr)


@dataclass(frozen=True)
class Skill:
    id: str
    name_ar: str
    name_en: str
    prerequisites: tuple = ()
    minutes: float = 3.0
    difficulty: float = 0.5
    importance: float = 1.0


@dataclass
class Curriculum:
    skills: dict = field(default_factory=dict)  # id -> Skill, insertion ordered

    def __post_init__(self):
        # Strict contract (0.4.0): NaN minutes used to pass `<= 0` and
        # negative/NaN importance was unchecked, so a typo'd curriculum
        # JSON produced plans honouring nothing.
        if type(self.skills) is not dict or not self.skills:
            raise RequestContractError("curriculum needs at least one skill")
        # Resource envelope (0.9.0): plan cost grows superlinearly in
        # skill count (greedy rescan + swap pass), so size is refused
        # by name before validation/planning work begins.
        check_count("curriculum skills", len(self.skills), MAX_SKILLS)
        for key, skill in self.skills.items():
            check_str("skill id", skill.id, max_length=MAX_ID_CHARS)
            if key != skill.id:
                raise RequestContractError(
                    f"skill key {short_repr(key)} does not match skill id "
                    f"{short_repr(skill.id)}")
            check_str(f"{skill.id} name_ar", skill.name_ar, allow_empty=True,
                      max_length=MAX_NAME_CHARS)
            check_str(f"{skill.id} name_en", skill.name_en, allow_empty=True,
                      max_length=MAX_NAME_CHARS)
            if type(skill.prerequisites) not in (tuple, list):
                raise RequestContractError(
                    f"{skill.id}: prerequisites must be a list of skill ids, "
                    f"got {short_repr(skill.prerequisites)}")
            check_count(f"{skill.id} prerequisites",
                        len(skill.prerequisites),
                        MAX_PREREQUISITES_PER_SKILL)
            prereqs = tuple(check_str(f"{skill.id} prerequisite", pre,
                                      max_length=MAX_ID_CHARS)
                            for pre in skill.prerequisites)
            if len(set(prereqs)) != len(prereqs):
                raise RequestContractError(
                    f"{skill.id}: duplicate prerequisites")
            object.__setattr__(skill, "prerequisites", prereqs)
            for pre in prereqs:
                if pre not in self.skills:
                    raise ValueError(f"{skill.id}: unknown prerequisite {pre}")
            check_number(f"{skill.id} minutes", skill.minutes,
                         MIN_SKILL_MINUTES, MAX_SKILL_MINUTES)
            check_number(f"{skill.id} difficulty", skill.difficulty, 0, 1)
            check_number(f"{skill.id} importance", skill.importance, 0,
                         MAX_SKILL_IMPORTANCE)
        self._check_acyclic()
        self._dependents = {sid: [] for sid in self.skills}
        for skill in self.skills.values():
            for pre in skill.prerequisites:
                self._dependents[pre].append(skill.id)
        # 0.9.0: downstream weights / topo order are pure functions of
        # the graph snapshot above; caching them (identical values)
        # stops every score_skill call re-walking the graph.
        self._downstream_cache = {}
        self._topo_cache = None
        self._order_index_cache = None

    def _check_acyclic(self):
        # Iterative DFS (0.9.0): a reversed 5,000-skill chain recursed
        # past the interpreter limit and crashed unnamed before; the
        # explicit stack keeps the same visit order at any depth the
        # MAX_SKILLS envelope allows.
        visiting, done = set(), set()
        for root in self.skills:
            if root in done:
                continue
            stack = [(root, iter(self.skills[root].prerequisites))]
            visiting.add(root)
            while stack:
                sid, prereqs = stack[-1]
                advanced = False
                for pre in prereqs:
                    if pre in done:
                        continue
                    if pre in visiting:
                        raise ValueError(f"prerequisite cycle at {pre}")
                    visiting.add(pre)
                    stack.append(
                        (pre, iter(self.skills[pre].prerequisites)))
                    advanced = True
                    break
                if not advanced:
                    stack.pop()
                    visiting.discard(sid)
                    done.add(sid)

    def dependents(self, skill_id):
        return list(self._dependents.get(skill_id, []))

    def downstream_weight(self, skill_id, depth=3):
        """Importance of everything this skill unlocks, discounted by depth."""
        if depth == 3 and skill_id in self._downstream_cache:
            return self._downstream_cache[skill_id]
        total, frontier, seen = 0.0, [(skill_id, 0)], set()
        while frontier:
            sid, d = frontier.pop()
            if sid in seen or d > depth:
                continue
            seen.add(sid)
            if d > 0:
                total += self.skills[sid].importance * (0.6 ** d)
            for dep in self._dependents.get(sid, []):
                frontier.append((dep, d + 1))
        if depth == 3:
            self._downstream_cache[skill_id] = total
        return total

    def topological_order(self):
        # Iterative (0.9.0, see _check_acyclic); order is identical to
        # the recursive post-order it replaces, and cached.
        if self._topo_cache is not None:
            return list(self._topo_cache)
        order, seen = [], set()
        for root in self.skills:
            if root in seen:
                continue
            stack = [(root, iter(self.skills[root].prerequisites))]
            seen.add(root)
            while stack:
                sid, prereqs = stack[-1]
                advanced = False
                for pre in prereqs:
                    if pre in seen:
                        continue
                    seen.add(pre)
                    stack.append(
                        (pre, iter(self.skills[pre].prerequisites)))
                    advanced = True
                    break
                if not advanced:
                    stack.pop()
                    order.append(sid)
        self._topo_cache = order
        return list(order)

    def order_index(self):
        """{skill_id: topological position}, cached (0.9.0)."""
        if self._order_index_cache is None:
            self._order_index_cache = {
                sid: i for i, sid in enumerate(self.topological_order())}
        return self._order_index_cache

    def to_dict(self):
        return {"skills": [
            {"id": s.id, "name_ar": s.name_ar, "name_en": s.name_en,
             "prerequisites": list(s.prerequisites), "minutes": s.minutes,
             "difficulty": s.difficulty, "importance": s.importance}
            for s in self.skills.values()]}


def load_curriculum(data):
    """Build a Curriculum from a dict or a JSON string.

    Strict (0.4.0): duplicate skill ids are refused instead of silently
    overwriting (last wins), numbers must be numbers (not "3"), unknown
    keys are refused, and prerequisites must be a list of ids -- a bare
    string used to iterate as single characters.
    """
    if isinstance(data, str):
        if len(data) > MAX_CURRICULUM_TEXT_CHARS:
            raise RequestContractError(
                f"curriculum text is {len(data)} chars, exceeding the "
                f"{MAX_CURRICULUM_TEXT_CHARS}-char resource envelope")
        data = loads_json_strict(data)  # dup keys refused (0.8.0)
    if type(data) is not dict:
        raise RequestContractError(
            f"curriculum must be a JSON object, got {short_repr(data)}")
    unknown = sorted(set(data) - {"skills"})
    if unknown:
        raise RequestContractError(
            f"unknown curriculum field(s): {', '.join(unknown)}")
    rows = data.get("skills")
    if type(rows) is not list or not rows:
        raise RequestContractError("curriculum skills must be a non-empty list")
    check_count("curriculum skills", len(rows), MAX_SKILLS)
    allowed = {"id", "name_ar", "name_en", "prerequisites", "minutes",
               "difficulty", "importance"}
    skills = {}
    for row in rows:
        if type(row) is not dict:
            raise RequestContractError(
                f"skill row must be an object, got {short_repr(row)}")
        unknown = sorted(set(row) - allowed)
        if unknown:
            raise RequestContractError(
                f"unknown skill field(s): {', '.join(unknown)}")
        if "id" not in row:
            raise RequestContractError("skill id is required")
        sid = check_str("skill id", row["id"], max_length=MAX_ID_CHARS)
        if sid in skills:
            raise RequestContractError(f"duplicate skill id {short_repr(sid)}")
        prereqs = row.get("prerequisites", [])
        if type(prereqs) is not list:
            raise RequestContractError(
                f"{sid}: prerequisites must be a list of skill ids, "
                f"got {short_repr(prereqs)}")
        check_count(f"{sid} prerequisites", len(prereqs),
                    MAX_PREREQUISITES_PER_SKILL)
        skills[sid] = Skill(
            id=sid,
            name_ar=check_str(f"{sid} name_ar", row.get("name_ar", sid),
                              allow_empty=True, max_length=MAX_NAME_CHARS),
            name_en=check_str(f"{sid} name_en", row.get("name_en", sid),
                              allow_empty=True, max_length=MAX_NAME_CHARS),
            prerequisites=tuple(prereqs),
            minutes=float(check_number(f"{sid} minutes", row.get("minutes", 3.0),
                                       MIN_SKILL_MINUTES, MAX_SKILL_MINUTES)),
            difficulty=float(check_number(f"{sid} difficulty",
                                    row.get("difficulty", 0.5), 0, 1)),
            importance=float(check_number(f"{sid} importance",
                                    row.get("importance", 1.0), 0,
                                    MAX_SKILL_IMPORTANCE)))
    return Curriculum(skills)


# Grades 4-9 mathematics spine (Arabic-first). Importance reflects how much
# later material depends on the skill in this graph, not exam weight.
_ROWS = [
    ("whole-numbers", "الأعداد الكلية", "Whole numbers", (), 0.20, 1.4),
    ("addition-subtraction", "الجمع والطرح", "Addition and subtraction", ("whole-numbers",), 0.25, 1.4),
    ("multiplication", "الضرب", "Multiplication", ("addition-subtraction",), 0.35, 1.5),
    ("division", "القسمة", "Division", ("multiplication",), 0.40, 1.4),
    ("ordering-decimals", "ترتيب الأعداد العشرية", "Ordering decimals", ("whole-numbers",), 0.35, 1.0),
    ("decimal-operations", "العمليات على العشريات", "Decimal operations", ("ordering-decimals", "multiplication"), 0.45, 1.1),
    ("fractions-intro", "مفهوم الكسور", "Fraction concept", ("division",), 0.45, 1.5),
    ("ordering-fractions", "ترتيب الكسور", "Ordering fractions", ("fractions-intro",), 0.50, 1.0),
    ("fraction-add-sub", "جمع الكسور وطرحها", "Adding and subtracting fractions", ("ordering-fractions",), 0.55, 1.2),
    ("fraction-mult-div", "ضرب الكسور وقسمتها", "Multiplying and dividing fractions", ("fractions-intro", "multiplication"), 0.55, 1.1),
    ("integers", "الأعداد الصحيحة", "Integers", ("addition-subtraction",), 0.45, 1.2),
    ("integer-operations", "عمليات الأعداد الصحيحة", "Integer operations", ("integers", "multiplication"), 0.50, 1.2),
    ("ratio-proportion", "النسبة والتناسب", "Ratio and proportion", ("fractions-intro", "division"), 0.55, 1.3),
    ("percents", "النسب المئوية", "Percents", ("ratio-proportion", "decimal-operations"), 0.55, 1.2),
    ("exponents", "الأسس", "Exponents", ("multiplication",), 0.50, 1.0),
    ("square-roots", "الجذور التربيعية", "Square roots", ("exponents",), 0.55, 0.9),
    ("algebra-expressions", "العبارات الجبرية", "Algebraic expressions", ("integer-operations",), 0.55, 1.4),
    ("equations-one-step", "معادلات بخطوة واحدة", "One-step equations", ("algebra-expressions",), 0.55, 1.3),
    ("equations-two-step", "معادلات بخطوتين", "Two-step equations", ("equations-one-step",), 0.60, 1.3),
    ("equations-multi-step", "معادلات متعددة الخطوات", "Multi-step equations", ("equations-two-step", "fraction-add-sub"), 0.65, 1.2),
    ("inequalities", "المتباينات", "Inequalities", ("equations-two-step",), 0.60, 0.9),
    ("coordinate-plane", "المستوى الإحداثي", "Coordinate plane", ("integers",), 0.40, 1.1),
    ("linear-graphs", "التمثيل البياني الخطي", "Linear graphs", ("coordinate-plane", "ratio-proportion"), 0.60, 1.2),
    ("slope", "الميل", "Slope", ("linear-graphs",), 0.65, 1.1),
    ("systems-equations", "أنظمة المعادلات", "Systems of equations", ("equations-multi-step", "linear-graphs"), 0.70, 1.0),
    ("angles", "الزوايا", "Angles", ("whole-numbers",), 0.35, 0.9),
    ("triangles", "المثلثات", "Triangles", ("angles",), 0.45, 1.0),
    ("pythagoras", "نظرية فيثاغورس", "Pythagorean theorem", ("triangles", "square-roots"), 0.60, 1.0),
    ("area-perimeter", "المساحة والمحيط", "Area and perimeter", ("multiplication", "angles"), 0.45, 1.0),
    ("circles", "الدائرة", "Circles", ("area-perimeter", "decimal-operations"), 0.55, 0.9),
    ("volume", "الحجم", "Volume", ("area-perimeter",), 0.55, 0.8),
    ("data-tables", "الجداول والبيانات", "Data tables", ("whole-numbers",), 0.30, 0.9),
    ("graphs-charts", "الرسوم البيانية", "Charts and graphs", ("data-tables", "percents"), 0.45, 0.9),
    ("probability", "الاحتمالات", "Probability", ("fractions-intro", "data-tables"), 0.55, 0.9),
    ("mean-median", "المتوسط والوسيط", "Mean and median", ("data-tables", "division"), 0.50, 0.9),
    ("word-problems", "مسائل لفظية", "Word problems", ("equations-two-step", "ratio-proportion"), 0.65, 1.2),
]


def default_curriculum():
    skills = {}
    for sid, ar, en, pre, diff, imp in _ROWS:
        skills[sid] = Skill(sid, ar, en, tuple(pre), 3.0, diff, imp)
    return Curriculum(skills)
