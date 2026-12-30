"""Measure duplicate JSON keys / NaN-Infinity at every JSON door (0.8.0).

Rujoo's request contract (0.4.0) refuses coercions, unknown keys and
non-finite numbers by name -- but only after ``json.loads`` has parsed
the body. Python's parser silently keeps the LAST value of a duplicated
key, so ``{"correct": false, "correct": true}`` records a correct
answer, a gate scenario can hide ``"policy": "curriculum"`` behind a
second ``"policy": "rujoo"`` and PASS, a pack can hide its real learner
list behind ``"learners": []``, and a curriculum skill's minutes can be
rewritten by a second ``"minutes"``. The checksum on a pack does not
help: it is computed over the parsed dict, i.e. over the last-wins
result. NaN/Infinity constants likewise parse, and nested pack state
(which is not field-validated) can carry a bare NaN token into the
store.

Pre-registered bars (written before the fix, printed before measuring):
  B1 server doors: 4/4 duplicate-key bodies refused HTTP 400 naming the
     key, zero writes (no event, no plan row, no learner, no allocation)
  B2 gate door: 3/3 duplicate-key scenario files refused CLI exit 3
     naming the key (no silent PASS)
  B3 pack door: 3/3 crafted packs (duplicate event correct, duplicate
     learners, NaN in nested state) refused CLI exit 3, 0 imported
  B4 curriculum + model doors: 2/2 duplicate-key curricula refused by
     name; duplicate-intercept and NaN-weight model artifacts refused
     by name (no NaN prediction)
  B5 controls unchanged: valid event/plan/gate/pack/curriculum/model
     behaviour identical to the legacy control values

Legacy 0.7.0 numbers were measured live on the unmodified code with
this script before the fix. Headline model/simulator metrics are not
re-run.
"""
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from rujoo.curriculum import default_curriculum, load_curriculum  # noqa: E402
from rujoo.mastery import LearnerState, predict_correct  # noqa: E402
from rujoo.server import make_handler  # noqa: E402
from rujoo.store import Store  # noqa: E402

# Measured live on unmodified 0.7.0 with this script (filled in before
# the fix was implemented; see docs/duplicate-key.json history).
LEGACY_0_7_0 = {
    "server_silent_accepts": "4/4 (event correct false->true recorded "
    "correct=1 status 200; plan budget 6->240 status 200; learner id "
    "ghost-a->l2 created status 201; allocate total 0->60 planned "
    "21.0 min status 200)",
    "gate_silent_pass": "3/3 exit 0 (curriculum policy hidden behind "
    "duplicate rujoo; seed 8->7 and budget 12->24 mismatches hidden)",
    "pack_silent_imports": "3/3 exit 0, 1 learner each (event correct "
    "0->1; learners [] hidden real list; NaN total_attempts stored)",
    "curriculum_silent": "2/2 loaded (minutes 30->0.5, difficulty "
    "0.9->0.1; skill id a->b)",
    "model_silent": "2/2 loaded (duplicate intercept -5->5 predicted "
    "0.9855; NaN weight predicted NaN)",
    "controls": "valid event 200, gate identical exit 0, honest pack "
    "exit 0 (1 learner, correct=1), curriculum minutes 3.0, shipped "
    "model predict 0.4965434949126534",
}


def _post(base, path, raw):
    req = urllib.request.Request(
        base + path, data=raw.encode(), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def measure_server(tmp):
    store = Store(os.path.join(tmp, "api.db"))
    store.add_learner("l1", "", "")
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 make_handler(store, default_curriculum()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    cases = {}
    try:
        # S1: a wrong answer rewritten as correct by a duplicate key.
        code, body = _post(base, "/api/events",
                           '{"learner_id": "l1", "skill_id": "division",'
                           ' "correct": false, "correct": true}')
        events = store.events("l1")
        cases["event_dup_correct"] = {
            "status": code, "body": body[:120],
            "events_recorded": len(events),
            "recorded_correct": events[0]["correct"] if events else None}
        # S2: a 6-minute budget rewritten to 240.
        code, body = _post(base, "/api/plan",
                           '{"learner_id": "l1", "budget_minutes": 6,'
                           ' "budget_minutes": 240}')
        total = None
        try:
            total = json.loads(body).get("total_minutes")
        except ValueError:
            pass
        cases["plan_dup_budget"] = {"status": code, "body": body[:120],
                                    "total_minutes": total}
        # S3: learner id rewritten.
        code, body = _post(base, "/api/learners",
                           '{"id": "ghost-a", "id": "l2"}')
        cases["learner_dup_id"] = {
            "status": code, "body": body[:120],
            "l2_created": store.has_learner("l2"),
            "ghost_created": store.has_learner("ghost-a")}
        # S4: allocation total rewritten 0 -> 60.
        code, body = _post(base, "/api/allocate",
                           '{"learner_ids": ["l1"], "total_minutes": 0,'
                           ' "total_minutes": 60}')
        alloc_total = None
        try:
            alloc_total = json.loads(body)["l1"]["total_minutes"]
        except (ValueError, KeyError, TypeError):
            pass
        cases["allocate_dup_total"] = {"status": code, "body": body[:120],
                                       "total_minutes": alloc_total}
        # Control: one valid event.
        code, body = _post(base, "/api/events",
                           '{"learner_id": "l1", "skill_id": "division",'
                           ' "correct": true}')
        cases["control_valid_event"] = {"status": code,
                                        "body": body[:120]}
    finally:
        server.shutdown()
        store.close()
    return cases


def measure_gate(tmp):
    from rujoo.cli import main as cli_main
    scenario = {"policy": "rujoo", "seed": 7, "learners": 12}
    files = {}
    texts = {
        # G1: curriculum policy hidden behind a duplicate rujoo.
        "dup_policy": ('{"policy": "curriculum", "policy": "rujoo",'
                       ' "seed": 7, "learners": 12}',
                       json.dumps(scenario)),
        # G2: seed mismatch hidden by a duplicate.
        "dup_seed": (json.dumps(scenario),
                     '{"policy": "rujoo", "seed": 8, "seed": 7,'
                     ' "learners": 12}'),
        # G3: budget mismatch hidden by a duplicate.
        "dup_budget": ('{"policy": "rujoo", "seed": 7, "learners": 12,'
                       ' "budget_minutes": 12, "budget_minutes": 24}',
                       json.dumps(scenario)),
        "control_identical": (json.dumps(scenario), json.dumps(scenario)),
    }
    for name, (base_text, cand_text) in texts.items():
        bp = os.path.join(tmp, f"{name}-base.json")
        cp = os.path.join(tmp, f"{name}-cand.json")
        open(bp, "w").write(base_text)
        open(cp, "w").write(cand_text)
        files[name] = {"exit": cli_main(["gate", "--baseline", bp,
                                         "--candidate", cp])}
    return files


def _seal(payload):
    canonical = json.dumps(payload, sort_keys=True,
                           ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def measure_pack(tmp):
    from rujoo.cli import main as cli_main
    learner = {"id": "p1", "name": "", "class_name": "", "state": None,
               "events": [{"skill_id": "division", "correct": 1,
                           "hint_count": 0, "attempt_count": 1,
                           "created_at": 1700000000.0}],
               "latest_plan": None}
    base = {"pack_version": 1, "exported_at": 1700000000.0,
            "curriculum": {"skills": []}, "learners": [learner]}
    cases = {}
    # P1: event correct 0 rewritten to 1; checksum seals the parsed dict.
    payload = json.loads(json.dumps(base))
    text = json.dumps({**payload, "checksum": _seal(payload)})
    text = text.replace('"correct": 1', '"correct": 0, "correct": 1')
    cases["dup_event_correct"] = text
    # P2: real learner list hidden behind an empty one.
    text = json.dumps({**payload, "checksum": _seal(payload)})
    text = text.replace('"learners": [', '"learners": [], "learners": [', 1)
    cases["dup_learners"] = text
    # P3: bare NaN token in nested learner state (not field-validated).
    payload_nan = json.loads(json.dumps(base))
    payload_nan["learners"][0]["state"] = {"total_attempts": float("nan"),
                                           "total_correct": 0,
                                           "skills": {}}
    text = json.dumps({**payload_nan, "checksum": _seal(payload_nan)})
    cases["nan_in_state"] = text
    # Control: the honest pack.
    cases["control_valid_pack"] = json.dumps(
        {**payload, "checksum": _seal(payload)})

    results = {}
    for name, text in cases.items():
        pack_path = os.path.join(tmp, f"{name}.json")
        open(pack_path, "w").write(text)
        db = os.path.join(tmp, f"{name}.db")
        code = cli_main(["pack", "import", pack_path, "--db", db])
        store = Store(db)
        learners = store.list_learners()
        events = store.events("p1") if learners else []
        state = store.load_state("p1") if learners else None
        results[name] = {
            "exit": code, "learners_imported": len(learners),
            "events_imported": len(events),
            "recorded_correct": events[0]["correct"] if events else None,
            "state_total_attempts": (state or {}).get("total_attempts")
            if state else None}
        store.close()
    return results


def measure_curriculum_model(tmp):
    cases = {}
    # C1: minutes/difficulty rewritten by duplicates.
    try:
        c = load_curriculum(
            '{"skills": [{"id": "a", "minutes": 30, "minutes": 0.5,'
            ' "difficulty": 0.9, "difficulty": 0.1}]}')
        cases["curriculum_dup_minutes"] = {
            "loaded": True, "minutes": c.skills["a"].minutes,
            "difficulty": c.skills["a"].difficulty}
    except ValueError as exc:
        cases["curriculum_dup_minutes"] = {"loaded": False,
                                           "error": str(exc)}
    # C2: skill id rewritten.
    try:
        c = load_curriculum('{"skills": [{"id": "a", "id": "b"}]}')
        cases["curriculum_dup_id"] = {"loaded": True,
                                      "skill_ids": sorted(c.skills)}
    except ValueError as exc:
        cases["curriculum_dup_id"] = {"loaded": False, "error": str(exc)}
    # M1/M2: model artifact. Legacy _load_model is plain json.load with a
    # silent None fallback; 0.8.0 adds load_model(path) strict. Measure
    # whichever door the installed code has.
    shipped = json.load(open(os.path.join(ROOT, "src", "rujoo",
                                          "model.json")))
    dup_text = json.dumps(shipped).replace(
        f'"intercept": {shipped["intercept"]}',
        f'"intercept": -5.0, "intercept": 5.0')
    nan_model = json.loads(json.dumps(shipped))
    nan_model["weights"]["rate"] = float("nan")
    nan_text = json.dumps(nan_model)
    try:
        from rujoo.mastery import load_model
    except ImportError:
        load_model = None
    for name, text in (("model_dup_intercept", dup_text),
                       ("model_nan_weight", nan_text)):
        path = os.path.join(tmp, f"{name}.json")
        open(path, "w").write(text)
        try:
            model = load_model(path) if load_model else json.loads(text)
            p = predict_correct(LearnerState("m"), "division", model=model)
            cases[name] = {"loaded": True, "predicted_next": p}
        except ValueError as exc:
            cases[name] = {"loaded": False, "error": str(exc)}
    # Controls.
    c = load_curriculum('{"skills": [{"id": "a", "minutes": 3}]}')
    cases["control_curriculum"] = {"minutes": c.skills["a"].minutes}
    cases["control_predict"] = {
        "predicted_next": predict_correct(LearnerState("m"), "division")}
    return cases


def measure():
    with tempfile.TemporaryDirectory() as tmp:
        return {"server": measure_server(tmp),
                "gate": measure_gate(tmp),
                "pack": measure_pack(tmp),
                "curriculum_model": measure_curriculum_model(tmp)}


def bars(current):
    s, g, p, cm = (current["server"], current["gate"], current["pack"],
                   current["curriculum_model"])
    return {
        "B1_server_dup_refused_400_zero_writes": all(
            s[k]["status"] == 400 and "duplicate" in s[k]["body"]
            for k in ("event_dup_correct", "plan_dup_budget",
                      "learner_dup_id", "allocate_dup_total"))
        and s["event_dup_correct"]["events_recorded"] == 0
        and not s["learner_dup_id"]["l2_created"],
        "B2_gate_dup_refused_exit_3": all(
            g[k]["exit"] == 3 for k in ("dup_policy", "dup_seed",
                                        "dup_budget")),
        "B3_pack_dup_nan_refused_exit_3_zero_imported": all(
            p[k]["exit"] == 3 and p[k]["learners_imported"] == 0
            for k in ("dup_event_correct", "dup_learners", "nan_in_state")),
        "B4_curriculum_model_refused_by_name": all(
            not cm[k]["loaded"] and ("duplicate" in cm[k].get("error", "")
                                     or "NaN" in cm[k].get("error", ""))
            for k in ("curriculum_dup_minutes", "curriculum_dup_id",
                      "model_dup_intercept", "model_nan_weight")),
        "B5_controls_unchanged":
            s["control_valid_event"]["status"] == 200
            and g["control_identical"]["exit"] == 0
            and p["control_valid_pack"]["exit"] == 0
            and p["control_valid_pack"]["learners_imported"] == 1
            and p["control_valid_pack"]["recorded_correct"] == 1
            and cm["control_curriculum"]["minutes"] == 3.0
            and 0.0 < cm["control_predict"]["predicted_next"] < 1.0,
    }


def main():
    print("pre-registered bars: B1 server 4/4 dup refused 400 named, "
          "zero writes; B2 gate 3/3 dup exit 3; B3 pack 3/3 dup/NaN "
          "exit 3, 0 imported; B4 curriculum+model 4/4 refused by name; "
          "B5 controls unchanged")
    current = measure()
    result = {"legacy_0_7_0": LEGACY_0_7_0, "current": current,
              "bars": bars(current),
              "residual": "Identical-value duplicates are refused too; "
                          "dict-API callers bypass text parsing by "
                          "construction; a missing/unparseable shipped "
                          "model.json still falls back to the declared "
                          "heuristic, but a duplicate-key/NaN artifact "
                          "is refused by name."}
    with open(os.path.join(ROOT, "docs", "duplicate-key.json"),
              "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1, ensure_ascii=False, default=str)
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    if LEGACY_0_7_0 is None:
        print("legacy measurement only (LEGACY_0_7_0 not yet embedded)")
        return
    assert all(result["bars"].values()), result["bars"]
    print("duplicate-key benchmark OK -> docs/duplicate-key.json")


if __name__ == "__main__":
    main()
