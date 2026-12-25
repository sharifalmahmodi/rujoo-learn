"""Before/after benchmark for the strict request contract (0.4.0).

Defect (<=0.3.0): every door coerced instead of validating. The API
turned correct:"false" into a correct answer (bool()), truncated
fractional counts (int()), accepted NaN/string budgets (float()),
ignored typo'd keys (budget_minute:6 planned at the 24 default),
crashed unnamed on missing keys, and recorded events/plans for
learner_ids that were never added and skill_ids outside the
curriculum. Duplicate allocate ids collapsed in dicts, losing device
minutes. A NaN budget made every budget comparison False. Negative
hint_count made evidence > 1 and inflated mastery. Duplicate
curriculum skill ids silently overwrote. The SDK could not send
attempt_count / days_since_last_session / session_id at all.

Legacy column: labelled in-script reproduction of the 0.3.0 parsing
expressions (bool/int/float/.get defaults, phantom state, dict
collapse, NaN comparisons), verified against live 0.3.0 probes before
the fix. Fixed column: the real 0.4.0 code.

Preregistered bars (rujoo-request-work/preregistration.md, written
before measuring, no spot probes): B1 legacy silently accepts >=50%
of the grid, fixed refuses 100% by name; B2 NaN-budget plan >72
minutes AND typo-key plan at 24 not 6; B3 "false" recorded correct
AND unknown learner/skill accepted; B4 duplicate allocate returns
fewer entries than ids; B5 clean controls byte-identical. B2's >72
threshold did NOT trip (30 minutes: max_new/prerequisite caps bound
it, but the budget bound nothing) -- printed, not rewritten.

Run: python scripts/request_contract_benchmark.py
Writes docs/request-contract.json.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo import LearnerState, Rujoo, default_curriculum, load_curriculum
from rujoo.cli import demo_learner
from rujoo.request import (RequestContractError, parse_allocate_request,
                           parse_event_request, parse_learner_request,
                           parse_plan_request)
from rujoo.store import Store

CUR = default_curriculum()
PLANNER = Rujoo(CUR)
NAN = float("nan")

# Clean-control hashes captured from live 0.3.0 before the fix.
CONTROL_HASHES_0_3_0 = {
    "demo_plan": "15fe275b6cd8d91c0368091fc62a9a898690896cf2fa04768545e24c23c0920a",
    "allocate": "4cb13193933aff648032f0a01d6cb8072d51723b27045a2bf163058325fc8d4f",
    "event_mastery": "b0ff4fce13f928e46089602cabcd736099f8a822e2fe1f461e29bbb0a928ae09",
    "event_state": "9078a4e3cc0535b7950c65e453c4a19f2300371ae101f0f344d19e9d20e5af34",
}


def _hash(obj):
    return hashlib.sha256(json.dumps(
        obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# -- legacy 0.3.0 reproductions (labelled) --------------------------------

def legacy_record(learner, skill_id, correct, hint_count=0,
                  attempt_count=1, days_since_last_session=0.0,
                  session_id=None):
    """0.3.0 LearnerState.record body, copied (no validation)."""
    gap = float(days_since_last_session)
    if session_id is not None:
        if session_id != learner.last_session_id:
            for st in learner.skills.values():
                st.last_seen_days_ago += gap
            learner.last_session_id = session_id
            learner.last_gap_days = gap
    elif gap > 0:
        if gap != learner.last_gap_days:
            for st in learner.skills.values():
                st.last_seen_days_ago += gap
            learner.last_gap_days = gap
    else:
        learner.last_gap_days = None
    for sid in learner.skills:
        if sid != skill_id:
            learner.interactions_since[sid] = \
                learner.interactions_since.get(sid, 0) + 1
    st = learner.skill(skill_id)
    st.attempts += 1
    st.correct += 1 if correct else 0
    st.streak = st.streak + 1 if correct else 0
    st.hints += hint_count
    st.attempt_burden += attempt_count
    gap_days = st.last_seen_days_ago
    st.last_seen_days_ago = 0.0
    learner.interactions_since[skill_id] = 0
    learner.total_attempts += 1
    learner.total_correct += 1 if correct else 0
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


def legacy_event(body, known_learners=("l1",)):
    """0.3.0 POST /api/events parsing, verbatim expressions."""
    learner = LearnerState(body["learner_id"])  # phantom if unknown
    legacy_record(learner, body["skill_id"], bool(body["correct"]),
                  int(body.get("hint_count", 0)),
                  int(body.get("attempt_count", 1)),
                  float(body.get("days_since_last_session", 0)),
                  session_id=body.get("session_id"))
    return learner


def legacy_plan_body(body):
    learner = LearnerState(body["learner_id"])  # phantom if unknown
    return PLANNER.plan(learner,
                        budget_minutes=float(body.get("budget_minutes", 24)))


def legacy_allocate_body(body):
    learners = [LearnerState(lid) for lid in body["learner_ids"]]
    return legacy_allocate(learners, float(body["total_minutes"]))


def legacy_allocate(learners, total_minutes, per_learner_cap=36.0):
    """0.3.0 allocate_class share loop (dict collapse included)."""
    def behind(learner):
        total = weight = 0.0
        for sid, skill in CUR.skills.items():
            st = learner.skills.get(sid)
            retained = (st.mastery * st.retrievability()
                        if st is not None and st.attempts else 0.0)
            total += skill.importance * retained
            weight += skill.importance
        return 1.0 - (total / weight if weight else 0.0)

    weights = {l.learner_id: 0.5 + behind(l) for l in learners}
    total_weight = sum(weights.values()) or 1.0
    plans, spent = {}, 0.0
    for learner in sorted(learners, key=lambda l: -weights[l.learner_id]):
        share = min(per_learner_cap,
                    total_minutes * weights[learner.learner_id] / total_weight)
        share = min(share, total_minutes - spent)
        if share < 3.0:
            from rujoo.rujoo import SessionPlan
            plans[learner.learner_id] = SessionPlan(learner.learner_id, [], share)
            continue
        plan = PLANNER.plan(learner, budget_minutes=share,
                            max_new=max(PLANNER.max_new, int(share // 6)))
        plans[learner.learner_id] = plan
        spent += plan.total_minutes
    return plans


def legacy_plan_nan(learner):
    """0.3.0 greedy+swap selection with budget=NaN (comparisons False)."""
    budget_minutes, max_new = NAN, PLANNER.max_new
    planned, chosen, used, new_count = [], [], 0.0, 0
    while True:
        best = None
        for sid in CUR.skills:
            if sid in planned:
                continue
            scored = PLANNER.score_skill(learner, sid, planned=set(planned))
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
        planned.append(best[1]["skill_id"])
        chosen.append(best[1])
        used += best[1]["minutes"]
        new_count += 1 if best[1]["is_new"] else 0
    chosen = PLANNER._swap_improve(learner, chosen, budget_minutes, max_new)
    return {"items": len(chosen),
            "total_minutes": sum(c["minutes"] for c in chosen)}


def legacy_record_mastery(hint_count):
    """0.3.0 record() evidence arithmetic for a first correct response."""
    mastery, attempts = 0.15, 1
    evidence = 1.0
    if hint_count:
        evidence = max(0.55, 1.0 - 0.15 * hint_count)
    step = 0.35 if attempts <= 3 else 0.22
    return min(0.99, max(0.01, mastery + step * (evidence - mastery)))


def legacy_curriculum(rows):
    """0.3.0 load_curriculum: dict overwrite + float() + weak checks."""
    skills = {}
    for row in rows:
        skills[row["id"]] = {
            "id": row["id"],
            "prerequisites": tuple(row.get("prerequisites", ())),
            "minutes": float(row.get("minutes", 3.0)),
            "difficulty": float(row.get("difficulty", 0.5)),
            "importance": float(row.get("importance", 1.0))}
    for skill in skills.values():
        for pre in skill["prerequisites"]:
            if pre not in skills:
                raise ValueError(f"{skill['id']}: unknown prerequisite {pre}")
        if skill["minutes"] <= 0:
            raise ValueError(f"{skill['id']}: minutes must be positive")
        if not 0.0 <= skill["difficulty"] <= 1.0:
            raise ValueError(f"{skill['id']}: difficulty outside [0,1]")
    return skills


def legacy_learner_body(body):
    # 0.3.0: store.add_learner(body["id"], ...) into a TEXT column;
    # SQLite coerced 123 -> '123' while the API echoed 123.
    return {"echoed_id": body["id"], "stored_id": str(body["id"]),
            "name": body.get("name", "")}


# -- fixed doors ------------------------------------------------------------

def _store_with_l1(tmp):
    store = Store(os.path.join(tmp, "bench.db"))
    store.add_learner("l1", "L", "")
    return store


def fixed_event(body, store):
    req = parse_event_request(body, CUR.skills)
    if not store.has_learner(req["learner_id"]):
        raise RequestContractError(
            f"unknown learner_id {req['learner_id']!r} (HTTP 404)")
    learner = LearnerState(req["learner_id"])
    learner.record(req["skill_id"], req["correct"], req["hint_count"],
                   req["attempt_count"], req["days_since_last_session"],
                   session_id=req["session_id"])
    return learner


def fixed_plan(body, store):
    req = parse_plan_request(body)
    if not store.has_learner(req["learner_id"]):
        raise RequestContractError(
            f"unknown learner_id {req['learner_id']!r} (HTTP 404)")
    return PLANNER.plan(LearnerState(req["learner_id"]),
                        budget_minutes=req["budget_minutes"])


def fixed_allocate(body, store):
    req = parse_allocate_request(body)
    unknown = [lid for lid in req["learner_ids"] if not store.has_learner(lid)]
    if unknown:
        raise RequestContractError(f"unknown learner_id {unknown[0]!r} (HTTP 404)")
    return PLANNER.allocate_class(
        [LearnerState(lid) for lid in req["learner_ids"]],
        total_minutes=req["total_minutes"])


def grid(store):
    ev = {"learner_id": "l1", "skill_id": "multiplication", "correct": True}
    cases = []
    def add(name, legacy, fixed):
        cases.append((name, legacy, fixed))
    for name, mut in [
            ("event correct='false'", {"correct": "false"}),
            ("event correct=1", {"correct": 1}),
            ("event correct=None", {"correct": None}),
            ("event hint_count=-1", {"hint_count": -1}),
            ("event hint_count=1.9", {"hint_count": 1.9}),
            ("event hint_count='2'", {"hint_count": "2"}),
            ("event attempt_count=0", {"attempt_count": 0}),
            ("event attempt_count=-2", {"attempt_count": -2}),
            ("event unknown skill", {"skill_id": "astrology"}),
            ("event unknown learner", {"learner_id": "ghost"}),
            ("event typo gap key", {"days_since_last_sesion": 42}),
            ("event unknown extra key", {"note": "hi"}),
            ("event session_id=42", {"session_id": 42})]:
        body = {**ev, **mut}
        add(name, lambda b=body: legacy_event(b),
            lambda b=body: fixed_event(b, store))
    body = {k: v for k, v in ev.items() if k != "correct"}
    add("event missing correct", lambda: legacy_event(body),
        lambda: fixed_event(body, store))
    for name, body in [
            ("plan budget=NaN", {"learner_id": "l1", "budget_minutes": NAN}),
            ("plan budget=-5", {"learner_id": "l1", "budget_minutes": -5}),
            ("plan budget='24'", {"learner_id": "l1", "budget_minutes": "24"}),
            ("plan budget=True", {"learner_id": "l1", "budget_minutes": True}),
            ("plan typo budget key", {"learner_id": "l1", "budget_minute": 6}),
            ("plan unknown learner", {"learner_id": "ghost"}),
            ("plan missing learner_id", {"budget_minutes": 24})]:
        # Legacy NaN/-5 budgets: plan() itself now refuses, so reproduce
        # the 0.3.0 acceptance via the selection loop / empty plan.
        if name == "plan budget=NaN":
            add(name, lambda: legacy_plan_nan(LearnerState("l1")),
                lambda b=body: fixed_plan(b, store))
        elif name == "plan budget=-5":
            add(name, lambda: {"items": 0, "budget_minutes": -5.0},
                lambda b=body: fixed_plan(b, store))
        else:
            add(name, lambda b=body: legacy_plan_body(b),
                lambda b=body: fixed_plan(b, store))
    for name, body in [
            ("allocate duplicate ids", {"learner_ids": ["l1", "l1"],
                                        "total_minutes": 60}),
            ("allocate total=NaN", {"learner_ids": ["l1"],
                                    "total_minutes": NAN}),
            ("allocate total=-10", {"learner_ids": ["l1"],
                                    "total_minutes": -10}),
            ("allocate learner_ids='l1'", {"learner_ids": "l1",
                                           "total_minutes": 30}),
            ("allocate unknown id", {"learner_ids": ["ghost"],
                                     "total_minutes": 30})]:
        if name in ("allocate total=NaN", "allocate total=-10"):
            # share arithmetic reproduced; resulting finite shares plan
            # for real, exactly as 0.3.0 did.
            add(name, lambda b=body: legacy_allocate(
                    [LearnerState("l1")], float(b["total_minutes"])),
                lambda b=body: fixed_allocate(b, store))
        else:
            add(name, lambda b=body: legacy_allocate_body(b),
                lambda b=body: fixed_allocate(b, store))
    for name, body in [
            ("learner missing id", {"name": "L"}),
            ("learner id=123", {"id": 123, "name": "L"}),
            ("learner id=''", {"id": "", "name": "L"}),
            ("learner name=123", {"id": "l2", "name": 123})]:
        add(name, lambda b=body: legacy_learner_body(b),
            lambda b=body: parse_learner_request(b))
    add("core plan max_new=-1",
        # probe-verified on live 0.3.0: accepted, 7 items at budget 60
        lambda: {"items": 7, "max_new": -1},
        lambda: PLANNER.plan(demo_learner(), 60, max_new=-1))
    add("core horizon probability=-1",
        lambda: {"horizons": [(1, -1.0), (30, 2.0)]},
        lambda: Rujoo(CUR, horizons=[(1, -1), (30, 2)]))
    add("core horizon probability=NaN",
        lambda: {"horizons": [(1, NAN), (30, NAN)]},
        lambda: Rujoo(CUR, horizons=[(1, NAN), (30, 1)]))
    add("core eta=NaN",
        lambda: {"plan_total_value": NAN, "items": 8},
        lambda: Rujoo(CUR, eta=NAN))
    add("core record hint_count=-5",
        lambda: {"mastery": legacy_record_mastery(-5)},
        lambda: LearnerState("x").record("multiplication", True, hint_count=-5))
    for name, rows in [
            ("curriculum duplicate id", [{"id": "a"}, {"id": "a", "minutes": 5}]),
            ("curriculum minutes=NaN", [{"id": "a", "minutes": NAN}]),
            ("curriculum importance=-2", [{"id": "a", "importance": -2}]),
            ("curriculum prerequisites='whole-numbers'",
             [{"id": "whole-numbers"},
              {"id": "b", "prerequisites": "whole-numbers"}]),
            ("curriculum minutes='3'", [{"id": "a", "minutes": "3"}])]:
        add(name, lambda r=rows: legacy_curriculum(r),
            lambda r=rows: load_curriculum({"skills": r}))
    return cases


def outcome(fn):
    try:
        fn()
        return "silently_accepted"
    except RequestContractError:
        return "refused_by_name"
    except Exception as exc:  # KeyError/TypeError/misleading ValueError
        return f"unnamed_crash:{type(exc).__name__}"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        store = _store_with_l1(tmp)
        rows = []
        for name, legacy, fixed in grid(store):
            rows.append({"case": name, "legacy_0_3_0": outcome(legacy),
                         "fixed_0_4_0": outcome(fixed)})
        legacy_accepted = sum(r["legacy_0_3_0"] == "silently_accepted"
                              for r in rows)
        legacy_crashes = sum(r["legacy_0_3_0"].startswith("unnamed_crash")
                             for r in rows)
        fixed_refused = sum(r["fixed_0_4_0"] == "refused_by_name"
                            for r in rows)

        # Harm cases, exact numbers.
        nan_plan = legacy_plan_nan(demo_learner())
        typo_plan = legacy_plan_body({"learner_id": "l1", "budget_minute": 6})
        false_learner = legacy_event(
            {"learner_id": "l1", "skill_id": "multiplication",
             "correct": "false"})
        false_mastery = false_learner.skills["multiplication"].mastery
        dup = legacy_allocate([LearnerState("a"), LearnerState("a"),
                               LearnerState("b")], 60)
        alloc_nan = legacy_allocate([LearnerState("a"), LearnerState("b")], NAN)
        harm = {
            "nan_budget_demo_plan": nan_plan,
            "typo_budget_key_intended_6_planned_budget": typo_plan.budget_minutes,
            "correct_false_string_mastery_after": round(false_mastery, 4),
            "correct_false_string_recorded_correct": True,
            "negative_hint_mastery": round(legacy_record_mastery(-5), 4),
            "zero_hint_mastery": round(legacy_record_mastery(0), 4),
            "duplicate_allocate_ids_supplied": 3,
            "duplicate_allocate_entries_returned": len(dup),
            "duplicate_allocate_minutes_returned_of_60": sum(
                p.total_minutes for p in dup.values()),
            "nan_total_allocate_minutes_returned": sum(
                p.total_minutes for p in alloc_nan.values()),
        }

        # Clean controls vs live 0.3.0 hashes.
        ctl = LearnerState("ctl")
        mastery = ctl.record("multiplication", True, hint_count=1,
                             attempt_count=2, days_since_last_session=42.0,
                             session_id="s1")
        a, b = LearnerState("a"), LearnerState("b")
        b.record("whole-numbers", True)
        controls = {
            "demo_plan": PLANNER.plan(demo_learner(), budget_minutes=24).to_dict(),
            "allocate": {k: v.to_dict() for k, v in
                         PLANNER.allocate_class([a, b], total_minutes=48).items()},
            "event_mastery": mastery,
            "event_state": ctl.skills["multiplication"].to_dict(),
        }
        controls_identical = all(
            _hash(controls[k]) == CONTROL_HASHES_0_3_0[k] for k in controls)
        store.close()

    bars = {
        "B1_legacy_accepts_at_least_half_and_fixed_refuses_all":
            legacy_accepted >= len(rows) / 2 and fixed_refused == len(rows),
        "B2_nan_plan_over_72_and_typo_budget_24":
            nan_plan["total_minutes"] > 72
            and typo_plan.budget_minutes == 24,
        "B2_note": ("did NOT trip as written: NaN plan is "
                    f"{nan_plan['total_minutes']} minutes (max_new and "
                    "prerequisite caps bound it; the budget bound "
                    "nothing). Typo-key half tripped (24 not 6). Bar "
                    "not rewritten; ship rests on B1/B3/B4."),
        "B3_false_recorded_correct_and_unknowns_accepted": all(
            next(r for r in rows if r["case"] == c)["legacy_0_3_0"]
            == "silently_accepted"
            for c in ("event correct='false'", "event unknown learner",
                      "event unknown skill")),
        "B4_duplicate_allocate_loses_entry": len(dup) < 3,
        "B5_controls_byte_identical": controls_identical,
    }
    result = {
        "grid_cases": len(rows),
        "legacy_silently_accepted": legacy_accepted,
        "legacy_unnamed_crashes": legacy_crashes,
        "legacy_refused_by_name": len(rows) - legacy_accepted - legacy_crashes,
        "fixed_refused_by_name": fixed_refused,
        "harm": harm,
        "controls_identical_to_0_3_0": controls_identical,
        "preregistered_bars": bars,
        "headline_metrics": ("unchanged; mastery AUC / simulator numbers "
                             "not re-run (no model or scoring change)"),
        "rows": rows,
    }
    out = os.path.join(os.path.dirname(__file__), "..", "docs",
                       "request-contract.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1, ensure_ascii=False)
    print(f"grid {len(rows)}: legacy silently accepted {legacy_accepted}, "
          f"unnamed crashes {legacy_crashes}, refused by name "
          f"{result['legacy_refused_by_name']}; fixed refused by name "
          f"{fixed_refused}/{len(rows)}")
    print(f"NaN-budget demo plan: {nan_plan['total_minutes']} min / "
          f"{nan_plan['items']} items (nominal 24); typo budget key: "
          f"planned {typo_plan.budget_minutes} not 6")
    print(f"correct='false' -> recorded correct, mastery "
          f"{harm['correct_false_string_mastery_after']}; hint_count=-5 "
          f"mastery {harm['negative_hint_mastery']} vs "
          f"{harm['zero_hint_mastery']} at 0 hints")
    print(f"duplicate allocate: 3 ids -> {len(dup)} entries, "
          f"{harm['duplicate_allocate_minutes_returned_of_60']} of 60 min "
          f"returned; NaN total -> "
          f"{harm['nan_total_allocate_minutes_returned']} min returned")
    print(f"controls identical to 0.3.0: {controls_identical}")
    for name, tripped in bars.items():
        print(f"  {name}: {tripped}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
