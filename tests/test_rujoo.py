import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo import (BKT, LearnerState, RequestContractError, Rujoo, SkillState,
                   default_curriculum, load_curriculum)
from rujoo.cli import demo_learner
from rujoo.client import RujooClient
from rujoo.mastery import predict_correct
from rujoo.packs import export_pack, import_pack, verify_pack
from rujoo.report import class_summary, learner_sheet
from rujoo.server import learner_to_state, make_handler, state_to_learner
from rujoo.simulator import run_policy
from rujoo.store import Store
from rujoo.worker import run_once


class CurriculumTests(unittest.TestCase):
    def test_default_graph_is_acyclic_and_arabic(self):
        c = default_curriculum()
        self.assertEqual(len(c.skills), 36)
        self.assertTrue(all(s.name_ar for s in c.skills.values()))
        order = c.topological_order()
        pos = {sid: i for i, sid in enumerate(order)}
        for skill in c.skills.values():
            for pre in skill.prerequisites:
                self.assertLess(pos[pre], pos[skill.id])

    def test_cycle_rejected(self):
        with self.assertRaises(ValueError):
            load_curriculum({"skills": [
                {"id": "a", "prerequisites": ["b"]},
                {"id": "b", "prerequisites": ["a"]}]})

    def test_unknown_prerequisite_rejected(self):
        with self.assertRaises(ValueError):
            load_curriculum({"skills": [{"id": "a", "prerequisites": ["ghost"]}]})

    def test_downstream_weight(self):
        c = default_curriculum()
        self.assertGreater(c.downstream_weight("multiplication"),
                           c.downstream_weight("volume"))


class MasteryTests(unittest.TestCase):
    def test_record_updates_mastery_and_stability(self):
        learner = LearnerState("l1")
        learner.record("fractions-intro", True)
        st = learner.skills["fractions-intro"]
        self.assertGreater(st.mastery, 0.15)
        self.assertGreater(st.stability_days, 3.0)
        learner.record("fractions-intro", False)
        self.assertLess(learner.skills["fractions-intro"].stability_days, 10)

    def test_hinted_success_is_weaker_evidence(self):
        a, b = LearnerState("a"), LearnerState("b")
        a.record("integers", True, hint_count=0)
        b.record("integers", True, hint_count=3)
        self.assertGreater(a.skills["integers"].mastery,
                           b.skills["integers"].mastery)

    def test_retrievability_decays(self):
        st = SkillState(mastery=0.9, stability_days=10, attempts=5,
                        last_seen_days_ago=0)
        self.assertAlmostEqual(st.retrievability(10), 0.9, places=2)
        self.assertLess(st.retrievability(90), st.retrievability(10))

    def test_predict_correct_in_range_and_monotone(self):
        weak, strong = LearnerState("w"), LearnerState("s")
        for _ in range(8):
            weak.record("integers", False)
            strong.record("integers", True)
        pw, ps = predict_correct(weak, "integers"), predict_correct(strong, "integers")
        self.assertTrue(0 < pw < ps < 1)

    def test_bkt_learns(self):
        bkt = BKT()
        before = bkt.predict()
        for _ in range(5):
            bkt.update(True)
        self.assertGreater(bkt.predict(), before)


class RujooTests(unittest.TestCase):
    def setUp(self):
        self.curriculum = default_curriculum()
        self.planner = Rujoo(self.curriculum)
        self.learner = demo_learner()

    def test_plan_respects_budget(self):
        plan = self.planner.plan(self.learner, budget_minutes=24)
        self.assertLessEqual(plan.total_minutes, 24)
        self.assertGreater(len(plan.items), 3)

    def test_plan_respects_prerequisites(self):
        plan = self.planner.plan(self.learner, budget_minutes=36)
        planned = [i.skill_id for i in plan.items]
        for item in plan.items:
            for pre in self.curriculum.skills[item.skill_id].prerequisites:
                pst = self.learner.skills.get(pre)
                solid = pst is not None and pst.mastery >= 0.55
                self.assertTrue(solid or pre in planned,
                                f"{item.skill_id} scheduled over weak {pre}")

    def test_new_skill_cap(self):
        plan = self.planner.plan(self.learner, budget_minutes=60, max_new=2)
        self.assertLessEqual(sum(1 for i in plan.items if i.is_new), 2)

    def test_long_absence_triggers_diagnostic(self):
        plan = self.planner.plan(self.learner, budget_minutes=24)
        self.assertTrue(any(i.is_diagnostic for i in plan.items))

    def test_horizon_distribution_normalised(self):
        planner = Rujoo(self.curriculum, horizons=[(1, 2), (30, 2)])
        self.assertAlmostEqual(sum(p for _, p in planner.horizons), 1.0)

    def test_allocate_class_within_total_and_equity(self):
        ahead = LearnerState("ahead")
        for sid in self.curriculum.skills:
            ahead.skills[sid] = SkillState(mastery=0.9, attempts=10, correct=9)
        behind = LearnerState("behind")
        plans = self.planner.allocate_class([ahead, behind], total_minutes=48)
        total = sum(p.total_minutes for p in plans.values())
        self.assertLessEqual(total, 48)
        self.assertGreaterEqual(plans["behind"].total_minutes,
                                plans["ahead"].total_minutes)

    def test_allocate_class_counts_untouched_skills_as_behind(self):
        # Mastered 3 early skills, never touched the other 33: the 0.1.0
        # touched-only average called this learner "ahead".
        narrow = LearnerState("narrow")
        for sid in list(self.curriculum.skills)[:3]:
            narrow.skills[sid] = SkillState(mastery=0.95, attempts=10, correct=10)
        broad = LearnerState("broad")
        for sid in self.curriculum.skills:
            broad.skills[sid] = SkillState(mastery=0.6, attempts=10, correct=6)
        plans = self.planner.allocate_class([narrow, broad], total_minutes=48)
        self.assertGreater(plans["narrow"].total_minutes,
                           plans["broad"].total_minutes)

    def test_allocate_class_counts_forgetting_as_behind(self):
        # Same raw mastery everywhere; the long-absent learner's retained
        # mastery has decayed, so the device owes them more minutes.
        present = LearnerState("present")
        absent = LearnerState("absent")
        for sid in self.curriculum.skills:
            present.skills[sid] = SkillState(
                mastery=0.8, attempts=10, correct=8, last_seen_days_ago=0.0)
            absent.skills[sid] = SkillState(
                mastery=0.8, attempts=10, correct=8, last_seen_days_ago=90.0)
        plans = self.planner.allocate_class([present, absent], total_minutes=48)
        self.assertGreater(plans["absent"].total_minutes,
                           plans["present"].total_minutes)

    def test_sheet_is_arabic_and_lists_plan(self):
        plan = self.planner.plan(self.learner, budget_minutes=24)
        sheet = learner_sheet(self.curriculum, self.learner, plan)
        self.assertIn("خطة جلسة الاستدراك", sheet)
        self.assertIn(self.curriculum.skills[plan.items[0].skill_id].name_ar, sheet)


class StorePackWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")
        self.store = Store(self.db)
        self.curriculum = default_curriculum()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_token_roles_and_hashing(self):
        token = self.store.create_token("teacher", "class-5")
        self.assertEqual(self.store.role_for_token(token), "teacher")
        self.assertIsNone(self.store.role_for_token("wrong"))
        rows = self.store.conn.execute("SELECT token_hash FROM tokens").fetchall()
        self.assertNotIn(token, [r["token_hash"] for r in rows])

    def test_learner_event_plan_roundtrip(self):
        self.store.add_learner("l1", "ليلى", "الصف الخامس")
        learner = demo_learner()
        learner.learner_id = "l1"
        self.store.save_state("l1", learner_to_state(learner))
        loaded = state_to_learner("l1", self.store.load_state("l1"))
        self.assertAlmostEqual(loaded.skills["multiplication"].mastery, 0.74)
        plan = Rujoo(self.curriculum).plan(learner, 24)
        self.store.save_plan("l1", plan.to_dict())
        self.assertEqual(self.store.latest_plan("l1")["learner_id"], "l1")

    def test_pack_export_import_and_tamper_refusal(self):
        self.store.add_learner("l1", "ليلى", "أ")
        self.store.record_event("l1", "integers", True)
        pack = export_pack(self.store, self.curriculum)
        ok, _ = verify_pack(pack)
        self.assertTrue(ok)
        other = Store(os.path.join(self.tmp.name, "other.db"))
        self.assertEqual(import_pack(other, pack), 1)
        self.assertEqual(len(other.events("l1")), 1)
        pack["learners"][0]["name"] = "tampered"
        ok, _ = verify_pack(pack)
        self.assertFalse(ok)
        with self.assertRaises(ValueError):
            import_pack(other, pack)
        other.close()

    def test_pack_export_complete_over_1000_events(self):
        self.store.add_learner("l1", "ليلى", "أ")
        for i in range(1005):
            self.store.record_event("l1", "integers", i % 2 == 0)
        pack = export_pack(self.store, self.curriculum)
        self.assertEqual(len(pack["learners"][0]["events"]), 1005)
        with self.assertRaises(RequestContractError):
            export_pack(self.store, self.curriculum, ["ghost"])

    def test_pack_reimport_idempotent_and_timestamps_kept(self):
        self.store.add_learner("l1", "ليلى", "أ")
        self.store.record_event("l1", "integers", True, created_at=1000.5)
        self.store.record_event("l1", "integers", True, created_at=1000.5)
        self.store.save_plan("l1", {"items": ["integers"], "minutes": 24})
        pack = export_pack(self.store, self.curriculum)
        other = Store(os.path.join(self.tmp.name, "other2.db"))
        import_pack(other, pack)
        import_pack(other, pack)  # USB retry must not duplicate
        self.assertEqual(other.stats()["events"], 2)
        self.assertEqual(other.stats()["plans"], 1)
        self.assertEqual(other.events("l1")[0]["created_at"], 1000.5)
        other.close()

    def test_pack_invalid_second_learner_imports_nothing(self):
        import hashlib
        from rujoo.packs import _canonical
        self.store.add_learner("l1", "ليلى", "أ")
        self.store.record_event("l1", "integers", True)
        pack = export_pack(self.store, self.curriculum)
        pack["learners"].append({
            "id": "l2", "name": "B", "class_name": "أ", "state": {},
            "events": [{"skill_id": "integers", "correct": "yes",
                        "hint_count": 0, "attempt_count": 1,
                        "created_at": 5.0}],
            "latest_plan": None})
        pack.pop("checksum")
        pack["checksum"] = hashlib.sha256(_canonical(pack)).hexdigest()
        other = Store(os.path.join(self.tmp.name, "other3.db"))
        with self.assertRaises(RequestContractError):
            import_pack(other, pack)
        self.assertEqual(other.list_learners(), [])
        self.assertEqual(other.stats()["events"], 0)
        other.close()

    def test_worker_replans(self):
        self.store.add_learner("l1", "ليلى", "أ")
        result = run_once(self.db)
        self.assertEqual(result["replanned"], 1)
        self.assertIsNotNone(self.store.latest_plan("l1"))


class SessionGapTests(unittest.TestCase):
    def _learner(self):
        learner = LearnerState("l")
        for sid in ("practised", "untouched"):
            learner.skills[sid] = SkillState(
                mastery=0.8, stability_days=10.0, attempts=10, correct=8)
        return learner

    def test_gap_applied_once_per_session_not_per_response(self):
        learner = self._learner()
        for _ in range(12):
            learner.record("practised", True, days_since_last_session=42.0,
                           session_id="return-1")
        self.assertEqual(learner.skills["untouched"].last_seen_days_ago, 42.0)

    def test_repeated_identical_gap_without_session_id_applied_once(self):
        learner = self._learner()
        for _ in range(12):
            learner.record("practised", True, days_since_last_session=42.0)
        self.assertEqual(learner.skills["untouched"].last_seen_days_ago, 42.0)
        # gap=0 re-arms: a later return with the same gap ages again
        learner.record("practised", True, days_since_last_session=0.0)
        learner.record("practised", True, days_since_last_session=42.0)
        self.assertEqual(learner.skills["untouched"].last_seen_days_ago, 84.0)

    def test_practised_skill_spacing_bonus_uses_true_absence(self):
        learner = self._learner()
        learner.record("practised", True, days_since_last_session=42.0,
                       session_id="return-1")
        self.assertAlmostEqual(learner.skills["practised"].stability_days, 30.0)

    def test_negative_or_nonfinite_gap_refused(self):
        learner = self._learner()
        for bad in (-1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                learner.record("practised", True, days_since_last_session=bad)
            with self.assertRaises(ValueError):
                learner.begin_session(bad)

    def test_session_id_survives_state_roundtrip(self):
        learner = self._learner()
        learner.record("practised", True, days_since_last_session=42.0,
                       session_id="return-1")
        restored = state_to_learner("l", learner_to_state(learner))
        restored.record("practised", True, days_since_last_session=42.0,
                        session_id="return-1")
        self.assertEqual(restored.skills["untouched"].last_seen_days_ago, 42.0)


class ServerTests(unittest.TestCase):
    def test_api_end_to_end(self):
        from http.server import ThreadingHTTPServer
        tmp = tempfile.TemporaryDirectory()
        store = Store(os.path.join(tmp.name, "api.db"))
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(store, default_curriculum()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = RujooClient(f"http://127.0.0.1:{server.server_address[1]}")
            self.assertEqual(client.health()["status"], "ok")
            client.add_learner("l1", "ليلى", "الصف الخامس")
            out = client.record_event("l1", "multiplication", True)
            self.assertIn("mastery", out)
            plan = client.plan("l1", budget_minutes=24)
            self.assertLessEqual(plan["total_minutes"], 24)
            self.assertGreater(len(plan["items"]), 0)
            alloc = client.allocate(["l1"], total_minutes=30)
            self.assertIn("l1", alloc)
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{server.server_address[1]}/api/sheet/l1") as resp:
                self.assertIn("خطة", resp.read().decode("utf-8"))
        finally:
            server.shutdown()
            store.close()
            tmp.cleanup()


class RequestContractTests(unittest.TestCase):
    """0.4.0: no coercions, no typo keys, no phantom identity."""

    def test_event_contract_refuses_coercions_and_typos(self):
        from rujoo.request import parse_event_request
        skills = default_curriculum().skills
        base = {"learner_id": "l1", "skill_id": "multiplication",
                "correct": True}
        for bad in ({"correct": "false"}, {"correct": 1},
                    {"hint_count": -1}, {"hint_count": 1.9},
                    {"attempt_count": 0}, {"skill_id": "astrology"},
                    {"days_since_last_sesion": 42}, {"session_id": 42}):
            with self.assertRaises(RequestContractError, msg=str(bad)):
                parse_event_request({**base, **bad}, skills)
        ok = parse_event_request({**base, "hint_count": 0,
                                  "days_since_last_session": 42,
                                  "session_id": "s1"}, skills)
        self.assertEqual(ok["days_since_last_session"], 42)

    def test_plan_and_allocate_contract(self):
        from rujoo.request import (parse_allocate_request,
                                   parse_plan_request)
        for bad in ({"learner_id": "l1", "budget_minutes": float("nan")},
                    {"learner_id": "l1", "budget_minutes": -5},
                    {"learner_id": "l1", "budget_minute": 6},
                    {"budget_minutes": 24}):
            with self.assertRaises(RequestContractError, msg=str(bad)):
                parse_plan_request(bad)
        self.assertEqual(parse_plan_request(
            {"learner_id": "l1", "budget_minutes": 0})["budget_minutes"], 0)
        with self.assertRaises(RequestContractError):
            parse_allocate_request({"learner_ids": ["l1", "l1"],
                                    "total_minutes": 60})
        with self.assertRaises(RequestContractError):
            parse_allocate_request({"learner_ids": "l1",
                                    "total_minutes": 30})

    def test_core_planner_and_record_validation(self):
        planner = Rujoo(default_curriculum())
        learner = LearnerState("l1")
        with self.assertRaises(RequestContractError):
            planner.plan(learner, budget_minutes=float("nan"))
        with self.assertRaises(RequestContractError):
            planner.plan(learner, 60, max_new=-1)
        with self.assertRaises(RequestContractError):
            Rujoo(default_curriculum(), horizons=[(1, -1), (30, 2)])
        with self.assertRaises(RequestContractError):
            Rujoo(default_curriculum(), eta=float("nan"))
        with self.assertRaises(RequestContractError):
            planner.allocate_class([learner, LearnerState("l1")],
                                   total_minutes=60)
        with self.assertRaises(RequestContractError):
            learner.record("multiplication", True, hint_count=-5)
        with self.assertRaises(RequestContractError):
            learner.record("multiplication", "false")
        # Legal edges stay legal.
        self.assertEqual(planner.plan(learner, budget_minutes=0).items, [])
        self.assertEqual(planner.allocate_class([], total_minutes=0), {})

    def test_curriculum_contract(self):
        for rows in ([{"id": "a"}, {"id": "a", "minutes": 5}],
                     [{"id": "a", "minutes": float("nan")}],
                     [{"id": "a", "importance": -2}],
                     [{"id": "a", "minutes": "3"}],
                     [{"id": "whole-numbers"},
                      {"id": "b", "prerequisites": "whole-numbers"}]):
            with self.assertRaises(RequestContractError, msg=str(rows)):
                load_curriculum({"skills": rows})

    def test_api_refuses_phantom_and_string_false(self):
        import urllib.error
        from http.server import ThreadingHTTPServer
        tmp = tempfile.TemporaryDirectory()
        store = Store(os.path.join(tmp.name, "api.db"))
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(store, default_curriculum()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(path, body):
            req = urllib.request.Request(
                base + path, data=json.dumps(body).encode(), method="POST",
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status
            except urllib.error.HTTPError as exc:
                return exc.code

        try:
            self.assertEqual(post("/api/learners", {"id": "l1"}), 201)
            self.assertEqual(post("/api/events", {
                "learner_id": "l1", "skill_id": "multiplication",
                "correct": "false"}), 400)
            self.assertEqual(post("/api/events", {
                "learner_id": "ghost", "skill_id": "multiplication",
                "correct": True}), 404)
            self.assertEqual(post("/api/plan", {
                "learner_id": "l1", "budget_minute": 6}), 400)
            self.assertEqual(post("/api/allocate", {
                "learner_ids": ["l1", "l1"], "total_minutes": 60}), 400)
            self.assertEqual(store.events("l1"), [])
            # SDK can now send the session fields.
            client = RujooClient(base)
            out = client.record_event(
                "l1", "multiplication", True, attempt_count=2,
                days_since_last_session=42.0, session_id="return-1")
            self.assertIn("mastery", out)
        finally:
            server.shutdown()
            store.close()
            tmp.cleanup()

    def test_cli_refusals_exit_3(self):
        from rujoo.cli import main
        tmp = tempfile.TemporaryDirectory()
        db = os.path.join(tmp.name, "cli.db")
        try:
            self.assertEqual(main(["plan", "ghost", "--db", db]), 3)
            self.assertEqual(
                main(["plan", "ghost", "--minutes", "nan", "--db", db]), 3)
            self.assertEqual(main(["benchmark", "--learners", "0"]), 3)
        finally:
            tmp.cleanup()


class PrerequisiteClosureTests(unittest.TestCase):
    """0.7.0: the swap pass must not orphan dependents (25 violations
    in 22 of 450 grid plans on 0.6.0; docs/prerequisite-closure.json)."""

    def _learner(self, curriculum, seed):
        import random
        rng = random.Random(seed)
        learner = LearnerState(f"learner-{seed}")
        for sid in curriculum.skills:
            if rng.random() < 0.6:
                mastery = rng.uniform(0, 0.95)
                learner.skills[sid] = SkillState(
                    mastery=mastery, stability_days=rng.uniform(1, 60),
                    attempts=rng.randint(1, 20),
                    correct=int(10 * mastery),
                    last_seen_days_ago=rng.uniform(0, 90),
                    uncertainty=rng.uniform(0.1, 0.9))
        return learner

    def _assert_closure(self, curriculum, planner, learner, plan):
        planned = set()
        for item in plan.items:
            for pre in curriculum.skills[item.skill_id].prerequisites:
                pm = (learner.skills[pre].mastery
                      if pre in learner.skills else 0.0)
                if pre in planned:
                    pm = max(pm, 0.65)
                self.assertGreaterEqual(
                    pm, planner.prereq_threshold,
                    f"{item.skill_id} scheduled without solid/earlier {pre}")
            planned.add(item.skill_id)

    def test_seed4_plan_no_longer_orphans_area_perimeter(self):
        # Legacy example: area-perimeter was planned while its
        # prerequisite angles had mastery 0.0 and was not in the plan.
        curriculum = default_curriculum()
        planner = Rujoo(curriculum)
        learner = self._learner(curriculum, 4)
        plan = planner.plan(learner, budget_minutes=36.0)
        self._assert_closure(curriculum, planner, learner, plan)
        ids = [i.skill_id for i in plan.items]
        if "area-perimeter" in ids:
            self.assertIn("angles", ids[:ids.index("area-perimeter")])

    def test_closure_holds_across_grid_and_allocation(self):
        curriculum = default_curriculum()
        planner = Rujoo(curriculum)
        for seed in range(30):
            learner = self._learner(curriculum, seed)
            for budget in (12.0, 24.0, 36.0):
                plan = planner.plan(learner, budget_minutes=budget)
                self._assert_closure(curriculum, planner, learner, plan)
                self.assertLessEqual(plan.total_minutes, budget)
        learners = [self._learner(curriculum, s) for s in range(12)]
        allocated = planner.allocate_class(learners, total_minutes=180.0)
        for learner in learners:
            self._assert_closure(curriculum, planner, learner,
                                 allocated[learner.learner_id])

    def test_blocked_plan_value_is_invalid_not_full_value(self):
        curriculum = default_curriculum()
        planner = Rujoo(curriculum)
        learner = LearnerState("fresh")
        blocked = [{"skill_id": "area-perimeter"}]
        self.assertEqual(planner._plan_value(learner, blocked),
                         float("-inf"))
        valid = [{"skill_id": "whole-numbers"},
                 {"skill_id": "angles"},
                 {"skill_id": "multiplication"},
                 {"skill_id": "area-perimeter"}]
        # multiplication needs addition-subtraction solid/earlier too.
        self.assertEqual(planner._plan_value(learner, valid),
                         float("-inf"))
        valid.insert(1, {"skill_id": "addition-subtraction"})
        self.assertGreater(planner._plan_value(learner, valid),
                           float("-inf"))


class SimulatorTests(unittest.TestCase):
    def test_rujoo_beats_curriculum_in_simulator(self):
        rujoo = run_policy("rujoo", seed=7, learners=25)
        curriculum = run_policy("curriculum", seed=7, learners=25)
        self.assertGreater(rujoo["retained_mastery"],
                           curriculum["retained_mastery"])


class GateTests(unittest.TestCase):
    def test_gate_passes_identical_and_fails_curriculum(self):
        from rujoo.gate import compare_scenarios
        base = {"policy": "rujoo", "seed": 7, "learners": 12}
        ok = compare_scenarios(base, dict(base))
        self.assertTrue(ok["passed"])
        bad = compare_scenarios(base, {**base, "policy": "curriculum"})
        self.assertFalse(bad["passed"])
        self.assertTrue(any("retained_mastery" in v
                            for v in bad["violations"]))

    def test_gate_refusals_by_name(self):
        from rujoo.gate import GateRefusal, compare_scenarios
        base = {"policy": "rujoo", "seed": 7, "learners": 12}
        for cand in ({**base, "policy": "magic"}, {**base, "seed": 8},
                     {**base, "learners": True}, {**base, "polciy": "x"}):
            with self.assertRaises(GateRefusal):
                compare_scenarios(base, cand)


class DuplicateKeyTests(unittest.TestCase):
    """0.8.0: duplicate JSON keys / NaN constants refused at every
    text door (silently last-wins on 0.7.0; docs/duplicate-key.json)."""

    def test_strict_parser_names_key_and_constant(self):
        from rujoo.request import loads_json_strict
        for text, needle in (
                ('{"correct": false, "correct": true}', "correct"),
                ('{"a": {"b": 1, "b": 2}}', "b"),
                ('{"x": NaN}', "NaN"),
                ('{"x": Infinity}', "Infinity")):
            with self.assertRaises(RequestContractError) as ctx:
                loads_json_strict(text)
            self.assertIn(needle, str(ctx.exception))
        self.assertEqual(loads_json_strict('{"x": 1}'), {"x": 1})

    def test_api_duplicate_correct_refused_zero_writes(self):
        import urllib.error
        from http.server import ThreadingHTTPServer
        tmp = tempfile.TemporaryDirectory()
        store = Store(os.path.join(tmp.name, "api.db"))
        store.add_learner("l1", "", "")
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(store,
                                                  default_curriculum()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        req = urllib.request.Request(
            base + "/api/events",
            data=b'{"learner_id": "l1", "skill_id": "division",'
                 b' "correct": false, "correct": true}',
            method="POST", headers={"Content-Type": "application/json"})
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            self.assertIn("duplicate", ctx.exception.read().decode())
            self.assertEqual(store.events("l1"), [])
        finally:
            server.shutdown()
            store.close()
            tmp.cleanup()

    def test_gate_and_pack_duplicate_files_exit_3(self):
        from rujoo.cli import main
        tmp = tempfile.TemporaryDirectory()
        try:
            base = os.path.join(tmp.name, "base.json")
            cand = os.path.join(tmp.name, "cand.json")
            open(base, "w").write(
                '{"policy": "curriculum", "policy": "rujoo",'
                ' "seed": 7, "learners": 12}')
            open(cand, "w").write(
                '{"policy": "rujoo", "seed": 7, "learners": 12}')
            self.assertEqual(
                main(["gate", "--baseline", base, "--candidate", cand]), 3)
            pack = os.path.join(tmp.name, "pack.json")
            open(pack, "w").write(
                '{"pack_version": 1, "learners": [], "learners": [],'
                ' "checksum": "x"}')
            self.assertEqual(
                main(["pack", "import", pack, "--db",
                      os.path.join(tmp.name, "p.db")]), 3)
        finally:
            tmp.cleanup()

    def test_curriculum_and_model_duplicates_refused(self):
        from rujoo.mastery import ModelContractError, load_model
        with self.assertRaises(RequestContractError):
            load_curriculum(
                '{"skills": [{"id": "a", "minutes": 30, "minutes": 0.5}]}')
        tmp = tempfile.TemporaryDirectory()
        try:
            shipped = open(os.path.join(
                os.path.dirname(__file__), "..", "src", "rujoo",
                "model.json")).read()
            dup = os.path.join(tmp.name, "dup.json")
            open(dup, "w").write(shipped.replace(
                '"intercept":', '"intercept": -5.0, "intercept":', 1))
            with self.assertRaises(ModelContractError):
                load_model(dup)
            nan = os.path.join(tmp.name, "nan.json")
            open(nan, "w").write('{"intercept": NaN, "weights": {},'
                                 ' "means": {}, "sds": {}}')
            with self.assertRaises(ModelContractError):
                load_model(nan)
            # The shipped artifact still loads and predicts in (0, 1).
            self.assertIn("intercept", load_model())
        finally:
            tmp.cleanup()


class ResourceEnvelopeTests(unittest.TestCase):
    """0.9.0: magnitudes/counts/lengths capped by name before the
    allocation they bound (docs/resource-envelope.json). Legacy
    0.8.0 measured live: 20,000 horizon points made one plan take
    11.918 s, 20,000-id duplicate checks took ~4.9 s, a 5 MB learner
    name was stored verbatim, a reversed 5,000-skill chain crashed
    with RecursionError."""

    def test_planner_and_curriculum_caps_by_name(self):
        curr = default_curriculum()
        planner = Rujoo(curr)
        for fn, needle in (
                (lambda: Rujoo(curr, horizons=[(i + 1, 1.0)
                                               for i in range(65)]),
                 "horizons"),
                (lambda: Rujoo(curr, horizons=[(1, 1e308), (7, 1e308)]),
                 "horizon probability"),
                (lambda: Rujoo(curr, unlock_weight=1001), "unlock_weight"),
                (lambda: planner.plan(demo_learner(), 1441),
                 "budget_minutes"),
                (lambda: planner.allocate_class(
                    [LearnerState(f"l{i}") for i in range(501)], 60),
                 "learners"),
                (lambda: planner.allocate_class([LearnerState("a")], 10081),
                 "total_minutes"),
                (lambda: load_curriculum(
                    {"skills": [{"id": f"s{i}"} for i in range(2001)]}),
                 "curriculum skills"),
                (lambda: load_curriculum(
                    {"skills": [{"id": "a", "minutes": 0.01}]}), "minutes")):
            with self.assertRaises(RequestContractError) as ctx:
                fn()
            self.assertIn(needle, str(ctx.exception))
            self.assertLess(len(str(ctx.exception)), 300)
        # Boundaries accepted: 64 horizons, 1440 budget, reversed
        # 2000-skill chain (RecursionError on 0.8.0 at 5000).
        self.assertTrue(Rujoo(
            curr, horizons=[(i + 1, 1.0) for i in range(64)])
            .plan(demo_learner(), 1440).items)
        chain = load_curriculum({"skills": [
            {"id": f"s{i}", "prerequisites": [f"s{i-1}"] if i else []}
            for i in reversed(range(2000))]})
        self.assertEqual(chain.topological_order()[0], "s0")
        # Session plan item cap: 64, declared.
        wide = load_curriculum(
            {"skills": [{"id": f"s{i}"} for i in range(100)]})
        self.assertEqual(
            len(Rujoo(wide).plan(LearnerState("x"), 1440,
                                 max_new=100).items), 64)

    def test_record_store_and_pack_caps(self):
        learner = LearnerState("a")
        with self.assertRaises(RequestContractError):
            learner.record("whole-numbers", True, hint_count=10001)
        with self.assertRaises(RequestContractError):
            learner.record("whole-numbers", True,
                           days_since_last_session=36501)
        # Boundary counts/gap accepted.
        learner.record("whole-numbers", True, hint_count=10000,
                       attempt_count=10000, days_since_last_session=36500)
        tmp = tempfile.TemporaryDirectory()
        try:
            store = Store(os.path.join(tmp.name, "t.db"))
            store.add_learner("l1", "x" * 256, "")
            with self.assertRaises(RequestContractError):
                store.add_learner("l2", "x" * 257, "")
            for bad_limit in (-1, 100001):
                with self.assertRaises(RequestContractError):
                    store.events("l1", limit=bad_limit)
            self.assertEqual(store.events("l1", limit=100000), [])
            with self.assertRaises(RequestContractError):
                store.save_state("l1", {"blob": "x" * 1_100_000})
            store.close()
        finally:
            tmp.cleanup()
        from rujoo.packs import _validate_pack
        with self.assertRaises(RequestContractError):
            _validate_pack({"pack_version": 1, "learners": [
                {"id": f"l{i}", "events": []} for i in range(5001)]})
        self.assertEqual(len(_validate_pack(
            {"pack_version": 1, "learners": [
                {"id": f"l{i}", "events": []} for i in range(5000)]})), 5000)

    def test_http_body_cap_and_client_prechecks(self):
        import urllib.error
        from http.server import ThreadingHTTPServer
        tmp = tempfile.TemporaryDirectory()
        store = Store(os.path.join(tmp.name, "api.db"))
        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     make_handler(store,
                                                  default_curriculum()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        req = urllib.request.Request(
            base + "/api/learners",
            data=json.dumps({"id": "big",
                             "name": "x" * 1_100_000}).encode(),
            method="POST", headers={"Content-Type": "application/json"})
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            self.assertIn("Content-Length",
                          ctx.exception.read().decode())
            self.assertFalse(store.has_learner("big"))
        finally:
            server.shutdown(); store.close(); tmp.cleanup()
        # Client refuses by name before sending anything.
        client = RujooClient("http://127.0.0.1:9")
        with self.assertRaises(RequestContractError):
            client.allocate([f"l{i}" for i in range(501)], 60)
        with self.assertRaises(RequestContractError):
            client.plan("l1", 1441)
        with self.assertRaises(RequestContractError):
            client.record_event("l1", "division", True, hint_count=10001)

    def test_simulator_worker_cli_caps_and_controls(self):
        from rujoo.cli import main
        from rujoo.simulator import run_benchmark
        with self.assertRaises(RequestContractError):
            run_policy("rujoo", 7, learners=2001)
        with self.assertRaises(RequestContractError):
            run_policy("rujoo", 7, learners=1, days=3651)
        with self.assertRaises(RequestContractError):
            run_benchmark(seeds=tuple(range(65)), learners=1)
        self.assertEqual(main(["benchmark", "--learners", "501"]), 3)
        tmp = tempfile.TemporaryDirectory()
        try:
            db = os.path.join(tmp.name, "w.db")
            store = Store(db)
            store.conn.executemany(
                "INSERT INTO learners (id, name, class_name, created_at, "
                "state_json) VALUES (?, '', '', 0, '{}')",
                [(f"l{i}",) for i in range(2001)])
            store.conn.commit(); store.close()
            with self.assertRaises(RequestContractError):
                run_once(db, state_file=os.path.join(tmp.name, "w.json"))
        finally:
            tmp.cleanup()
        # Control identity: demo plan hash captured on unmodified
        # 0.8.0 (scripts/resource_envelope_benchmark.py B5).
        import hashlib
        blob = json.dumps(
            Rujoo(default_curriculum()).plan(
                demo_learner(), budget_minutes=24).to_dict(),
            sort_keys=True, ensure_ascii=False)
        self.assertEqual(
            hashlib.sha256(blob.encode("utf-8")).hexdigest(),
            "15fe275b6cd8d91c0368091fc62a9a898690896cf2fa04768545e24c23c0920a")



if __name__ == "__main__":
    unittest.main()
