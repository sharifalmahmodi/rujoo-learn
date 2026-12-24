import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo import BKT, LearnerState, Rujoo, SkillState, default_curriculum, load_curriculum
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


class SimulatorTests(unittest.TestCase):
    def test_rujoo_beats_curriculum_in_simulator(self):
        rujoo = run_policy("rujoo", seed=7, learners=25)
        curriculum = run_policy("curriculum", seed=7, learners=25)
        self.assertGreater(rujoo["retained_mastery"],
                           curriculum["retained_mastery"])


if __name__ == "__main__":
    unittest.main()
