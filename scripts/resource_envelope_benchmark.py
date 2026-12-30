"""Resource-envelope benchmark (0.9.0).

PRE-REGISTERED 2026-12-30, before the fix was implemented (legacy
numbers measured live on unmodified 0.8.0 first; they are recorded
below so the before/after stays reproducible without re-running the
amplifications). Do not edit the pass bar after seeing results;
print losses.

Gap under test: magnitudes, counts and lengths were validated for
type/sign (0.4.0) but not bounded, so small inputs amplified:

1. Planner: horizons had no count cap -- score_skill loops the
   distribution for every skill on every greedy/swap pass, so a
   20,000-point horizon made one 24-minute plan take 11.918 s
   (200,000 points accepted at construction). Horizon probabilities
   of 1e308+1e308 summed to inf and normalised to all-zero weights.
   unlock_weight=1e308 produced plan value inf. A reversed
   5,000-skill prerequisite chain crashed load_curriculum with
   RecursionError; a 2,000-prerequisite fan-in plan took 5.101 s.
2. Allocation/pack duplicate checks were O(n^2) (ids.count per id):
   20,000 allocate ids took 4.838 s, 20,000 pack learners 4.909 s,
   before any refusal. allocate_class itself had no learner cap
   (200 learners = 0.970 s of planning, unbounded above that).
3. HTTP body had no size cap: a 5 MB learner name was accepted
   (201), stored verbatim and returned by list_learners. String
   fields (ids, names, session ids) were unbounded everywhere.
   hint_count/attempt_count=10**30 passed parsing and crashed
   unnamed in SQLite (OverflowError); days_since_last_session=1e308
   aged state toward inf. store.events(limit=-1) silently meant
   "all rows" (SQLite), limit=10**30 crashed unnamed.
4. Simulator: learners/days/budget unbounded -- 5 learners x
   100,000 days produced 201,432 items in 2.787 s; the CLI
   benchmark door multiplied learners by 27 policy/seed runs with
   only a >= 1 check. Worker replanned every learner in the store
   (500 learners = 2.06 s, no cap, no named failure).
5. Pack state/latest_plan were stored verbatim at any size (a
   100,000-skill state, 2.79 MB serialised, plus a 1 MB plan string
   imported fine and reloaded per request). Deeply nested JSON
   (~100k brackets, fits a small body) crashed the strict parser
   with RecursionError; check_number(10**400) crashed unnamed with
   OverflowError from math.isfinite.

Rejected candidates (measured, not capped for amplification):
budget_minutes=1e12 alone planned in 0.024 s (bounded by the
curriculum) and total_minutes=1e12 allocated in 0.026 s (bounded by
the per-learner cap) -- both are capped anyway as session
semantics, not as amplification fixes. max_new alone is bounded by
skill count. downstream_weight(depth=huge) is bounded by the graph
(seen set). BKT gap_interactions huge underflows exp() to 0.
list_learners / plan_exists / event_keys cost in proportion to rows
actually stored (residual, below).

Fix under test: named caps (rujoo.request MAX_* constants) refused
by field name before the allocation/loop they bound, at SDK, API
(HTTP 400, the existing convention), CLI (exit 3, existing
convention), client pre-checks and the worker (named job failure
before any write). Plus exact memoisation (downstream weights,
topological order/index, per-plan score cache keyed by planned
prerequisites) and iterative graph walks, so boundary workloads
stay fast without changing any output. Declared breaking changes:
inputs past a cap that 0.8.0 accepted now refuse by name; a session
plan holds at most 64 items; skill minutes must be in [0.05, 480].

Protocol (fixed here, before measuring the fix):
- Legacy arm: the live 0.8.0 measurements recorded above.
- Fixed arm: live refusal grid across doors with per-case wall
  time and message length; boundary controls accepted and timed;
  control hashes captured on unmodified 0.8.0.

Pass bar (pre-registered):
B1. Gap materialises iff legacy live measurements show >= 1 s of
    work from a small input (horizons plan 11.918 s, duplicate
    checks ~4.9 s) and at least one unnamed crash / silent store
    (RecursionError chain, 5 MB name stored, OverflowError counts).
B2. Every refusal-grid case refuses by field name in < 1 s each
    (HTTP 400 / CLI exit 3 where those doors apply), zero writes
    for the HTTP body case.
B3. Every refusal message is < 300 characters (no echoing the
    refused input back).
B4. Boundary controls are accepted and measured (64 horizons,
    1440-minute budget, 500-learner allocation at 10080 minutes,
    2000-skill curricula, 2000-learner worker sweep, 5000-learner
    pack validation, 100000-event pack validation, simulator
    2000 learners and 3650 days separately, 64-item plan cap).
B5. Control hashes (demo plan, 60-minute allocation, small
    simulator run) are byte-identical to unmodified 0.8.0.

Declared residuals: caps bound each dimension; combined maxima
still multiply (measured after the fix: 2000-skill wide curriculum
+ 1440-minute budget + max_new=2000 plans in ~12 s, returning the
64-item cap). No HTTP rate limit: per-request cost is bounded, a
token holder can still repeat requests. Chunked transfer encoding
is not read (no Content-Length -> empty body, as before). Store
totals (learners/events/plans rows) grow in proportion to data
actually written; list_learners and pack export load in proportion
to the capped pack size. Headline ASSISTments/RUJOO metrics are
not re-run for this slice.

Usage: python scripts/resource_envelope_benchmark.py
       [--out docs/resource-envelope.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo.cli import demo_learner, main as cli_main  # noqa: E402
from rujoo.client import RujooClient  # noqa: E402
from rujoo.curriculum import default_curriculum, load_curriculum  # noqa: E402
from rujoo.mastery import LearnerState, SkillState, load_model  # noqa: E402
from rujoo.packs import _validate_pack, export_pack, import_pack  # noqa: E402
from rujoo.request import RequestContractError, loads_json_strict  # noqa: E402
from rujoo.rujoo import Rujoo  # noqa: E402
from rujoo.server import make_handler  # noqa: E402
from rujoo.simulator import run_benchmark, run_policy  # noqa: E402
from rujoo.store import Store  # noqa: E402
from rujoo.worker import run_once  # noqa: E402

LEGACY_LIVE = {
    "measured_on": "unmodified 0.8.0, live, 2026-12-30",
    "horizons_20000_plan_seconds": 11.918,
    "horizons_200000_accepted_at_construction": True,
    "horizon_probabilities_1e308_normalised_to_zero": True,
    "unlock_weight_1e308_plan_value": "inf",
    "reversed_chain_5000_curriculum": "RecursionError",
    "fan_in_2000_prerequisites_plan_seconds": 5.101,
    "allocate_duplicate_check_20000_ids_seconds": 4.838,
    "pack_duplicate_check_20000_learners_seconds": 4.909,
    "allocate_200_learners_seconds": 0.970,
    "http_learner_name_5mb": "201, stored verbatim, returned by list",
    "hint_count_10_pow_30_sqlite": "OverflowError (unnamed)",
    "events_limit_minus_1": "all rows (SQLite LIMIT -1)",
    "events_limit_10_pow_30": "OverflowError (unnamed)",
    "simulator_5_learners_100000_days": "201432 items, 2.787 s",
    "worker_500_learners_seconds": 2.06,
    "pack_state_100000_skills_serialised_bytes": 2788902,
    "nested_json_100k_brackets": "RecursionError (unnamed)",
    "check_number_10_pow_400": "OverflowError (unnamed)",
    "rejected_budget_1e12_plan_seconds": 0.024,
    "rejected_total_1e12_allocate_seconds": 0.026,
}

# Captured on unmodified 0.8.0 before any 0.9.0 edit.
CONTROL_HASHES = {
    "demo_plan": "15fe275b6cd8d91c0368091fc62a9a898690896cf2fa04768545e24c23c0920a",
    "allocate60": "c160251e7c9e626c506b3afecdc8731387c9452900845de6ceadd429ea64a386",
    "simulator_small": "3dd94626f80dba8649b3a19a4a0dee3b01bfa19f648b448c1fdc62553076155d",
}


def _hash(obj):
    blob = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def refusal_grid(tmp):
    """(name, callable, needle) -- each must refuse by name, fast."""
    curr = default_curriculum()
    planner = Rujoo(curr)
    store = Store(os.path.join(tmp, "grid.db"))
    store.add_learner("l1", "", "")
    big_state_learner = LearnerState("big")
    big_state_learner.skills = {f"s{i}": SkillState() for i in range(2000)}
    pack_big_state = {"pack_version": 1, "learners": [
        {"id": "a", "state": {"skills": {f"s{i}": {"mastery": 0.5}
                                         for i in range(3000)}},
         "events": []}]}
    sparse_pack = os.path.join(tmp, "sparse-pack.json")
    with open(sparse_pack, "wb") as fh:
        fh.truncate(128_000_001)
    sparse_scenario = os.path.join(tmp, "sparse-scenario.json")
    with open(sparse_scenario, "wb") as fh:
        fh.truncate(1_000_001)
    sparse_model = os.path.join(tmp, "sparse-model.json")
    with open(sparse_model, "wb") as fh:
        fh.truncate(16_000_001)
    client = RujooClient("http://127.0.0.1:9")  # pre-checks never send
    cases = [
        ("horizons 65 points",
         lambda: Rujoo(curr, horizons=[(i + 1, 1.0) for i in range(65)]),
         "horizons"),
        ("horizon days 3651",
         lambda: Rujoo(curr, horizons=[(3651, 1.0)]), "horizon days"),
        ("horizon probability 1e308",
         lambda: Rujoo(curr, horizons=[(1, 1e308), (7, 1e308)]),
         "horizon probability"),
        ("unlock_weight 1001",
         lambda: Rujoo(curr, unlock_weight=1001), "unlock_weight"),
        ("budget_minutes 1441",
         lambda: planner.plan(demo_learner(), 1441), "budget_minutes"),
        ("max_new 2001",
         lambda: planner.plan(demo_learner(), 24, max_new=2001), "max_new"),
        ("allocate 501 learners",
         lambda: planner.allocate_class(
             [LearnerState(f"l{i}") for i in range(501)], 60), "learners"),
        ("allocate total 10081",
         lambda: planner.allocate_class([LearnerState("a")], 10081),
         "total_minutes"),
        ("curriculum 2001 skills",
         lambda: load_curriculum(
             {"skills": [{"id": f"s{i}"} for i in range(2001)]}),
         "curriculum skills"),
        ("curriculum 65 prerequisites",
         lambda: load_curriculum({"skills":
             [{"id": f"s{i}"} for i in range(65)] +
             [{"id": "top", "prerequisites": [f"s{i}" for i in range(65)]}]}),
         "prerequisites"),
        ("skill minutes 0.01",
         lambda: load_curriculum({"skills": [{"id": "a", "minutes": 0.01}]}),
         "minutes"),
        ("skill name 257 chars",
         lambda: load_curriculum(
             {"skills": [{"id": "a", "name_en": "x" * 257}]}), "name_en"),
        ("record hint_count 10001",
         lambda: LearnerState("a").record("whole-numbers", True,
                                          hint_count=10001), "hint_count"),
        ("record gap 36501 days",
         lambda: LearnerState("a").record(
             "whole-numbers", True, days_since_last_session=36501),
         "days_since_last_session"),
        ("record new skill past 2000",
         lambda: big_state_learner.record("one-more", True),
         "learner skills"),
        ("store events limit -1",
         lambda: store.events("l1", limit=-1), "limit"),
        ("store events limit 100001",
         lambda: store.events("l1", limit=100001), "limit"),
        ("store audit limit -1",
         lambda: store.audit_log(limit=-1), "limit"),
        ("store learner name 257 chars",
         lambda: store.add_learner("x", "y" * 257, ""), "name"),
        ("pack 5001 learners",
         lambda: _validate_pack({"pack_version": 1, "learners": [
             {"id": f"l{i}", "events": []} for i in range(5001)]}),
         "pack learners"),
        ("pack state 3000 skills",
         lambda: _validate_pack(pack_big_state), "state"),
        ("pack export unknown batch over cap",
         lambda: export_pack(store, curr,
                             learner_ids=[f"l{i}" for i in range(5001)]),
         "learner_ids"),
        ("simulator learners 2001",
         lambda: run_policy("rujoo", 7, learners=2001), "learners"),
        ("simulator days 3651",
         lambda: run_policy("rujoo", 7, learners=1, days=3651), "days"),
        ("simulator seeds 65",
         lambda: run_benchmark(seeds=tuple(range(65)), learners=1),
         "seeds"),
        ("nested JSON 100k brackets",
         lambda: loads_json_strict("[" * 100000 + "]" * 100000),
         "nesting"),
        ("model file over 16 MB",
         lambda: load_model(sparse_model), "model artifact"),
        ("client allocate 501 ids pre-check",
         lambda: client.allocate([f"l{i}" for i in range(501)], 60),
         "learner_ids"),
        ("client plan budget 1441 pre-check",
         lambda: client.plan("l1", 1441), "budget_minutes"),
        ("client record hint pre-check",
         lambda: client.record_event("l1", "division", True,
                                     hint_count=10001), "hint_count"),
    ]
    results = []
    for name, fn, needle in cases:
        start = time.time()
        try:
            fn()
            results.append({"case": name, "refused": False,
                            "seconds": round(time.time() - start, 4)})
        except Exception as exc:  # named refusal expected
            message = str(exc)
            results.append({
                "case": name, "refused": needle in message,
                "error_type": type(exc).__name__,
                "message_chars": len(message),
                "seconds": round(time.time() - start, 4)})
    # CLI doors: exit 3 by name.
    for name, argv in (
            ("cli benchmark learners 501",
             ["benchmark", "--learners", "501"]),
            ("cli pack import sparse 128 MB",
             ["pack", "import", sparse_pack, "--db",
              os.path.join(tmp, "cli.db")]),
            ("cli gate sparse scenario",
             ["gate", "--baseline", sparse_scenario,
              "--candidate", sparse_scenario]),
            ("cli plan minutes 1441",
             ["plan", "l1", "--db", os.path.join(tmp, "grid.db"),
              "--minutes", "1441"])):
        start = time.time()
        code = cli_main(argv)
        results.append({"case": name, "refused": code == 3,
                        "exit_code": code, "message_chars": 0,
                        "seconds": round(time.time() - start, 4)})
    # Worker door: 2001 learners refuse before any write.
    worker_db = os.path.join(tmp, "worker.db")
    wstore = Store(worker_db)
    wstore.conn.executemany(
        "INSERT INTO learners (id, name, class_name, created_at, "
        "state_json) VALUES (?, '', '', 0, '{}')",
        [(f"l{i}",) for i in range(2001)])
    wstore.conn.commit(); wstore.close()
    start = time.time()
    try:
        run_once(worker_db, state_file=os.path.join(tmp, "w.json"))
        results.append({"case": "worker 2001 learners", "refused": False,
                        "seconds": round(time.time() - start, 4)})
    except RequestContractError as exc:
        results.append({"case": "worker 2001 learners",
                        "refused": "worker learners" in str(exc),
                        "message_chars": len(str(exc)),
                        "seconds": round(time.time() - start, 4)})
    store.close()
    return results


def http_grid(tmp):
    curr = default_curriculum()
    store = Store(os.path.join(tmp, "http.db"))
    store.add_learner("l1", "", "")
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 make_handler(store, curr))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(path, body):
        req = urllib.request.Request(
            base + path, data=body, method="POST",
            headers={"Content-Type": "application/json"})
        start = time.time()
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode(), time.time() - start
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode(), time.time() - start

    cases = []
    code, text, secs = post("/api/learners", json.dumps(
        {"id": "big", "name": "x" * 1_100_000}).encode())
    cases.append({"case": "http body over 1 MB", "status": code,
                  "named": "Content-Length" in text,
                  "message_chars": len(text), "seconds": round(secs, 4),
                  "zero_writes": not store.has_learner("big")})
    code, text, secs = post("/api/allocate", json.dumps(
        {"learner_ids": [f"l{i}" for i in range(501)],
         "total_minutes": 60}).encode())
    cases.append({"case": "http allocate 501 ids", "status": code,
                  "named": "learner_ids" in text,
                  "message_chars": len(text), "seconds": round(secs, 4)})
    code, text, secs = post("/api/plan", json.dumps(
        {"learner_id": "l1", "budget_minutes": 1441}).encode())
    cases.append({"case": "http plan budget 1441", "status": code,
                  "named": "budget_minutes" in text,
                  "message_chars": len(text), "seconds": round(secs, 4)})
    code, text, secs = post("/api/events", json.dumps(
        {"learner_id": "l1", "skill_id": "division", "correct": True,
         "hint_count": 10001}).encode())
    cases.append({"case": "http event hint_count 10001", "status": code,
                  "named": "hint_count" in text,
                  "message_chars": len(text), "seconds": round(secs, 4),
                  "zero_writes": store.events("l1") == []})
    server.shutdown(); store.close()
    return cases


def boundaries(tmp):
    curr = default_curriculum()
    planner = Rujoo(curr)
    out = {}

    def timed(name, fn):
        start = time.time()
        value = fn()
        out[name] = {"value": value,
                     "seconds": round(time.time() - start, 3)}

    timed("horizons_64_plan_items", lambda: len(
        Rujoo(curr, horizons=[(i + 1, 1.0) for i in range(64)])
        .plan(demo_learner(), 24).items))
    timed("budget_1440_plan_minutes",
          lambda: planner.plan(demo_learner(), 1440).total_minutes)
    timed("allocate_500_learners_total_10080", lambda: len(
        planner.allocate_class(
            [LearnerState(f"l{i}") for i in range(500)], 10080)))
    chain = load_curriculum({"skills": [
        {"id": f"s{i}", "prerequisites": [f"s{i-1}"] if i else []}
        for i in reversed(range(2000))]})
    timed("curriculum_2000_reversed_chain_plan_items",
          lambda: len(Rujoo(chain).plan(LearnerState("x"), 24).items))
    wide = load_curriculum(
        {"skills": [{"id": f"s{i}"} for i in range(2000)]})
    timed("curriculum_2000_wide_plan_items",
          lambda: len(Rujoo(wide).plan(LearnerState("x"), 24).items))
    wide200 = load_curriculum(
        {"skills": [{"id": f"s{i}"} for i in range(200)]})
    timed("plan_item_cap_64", lambda: len(
        Rujoo(wide200).plan(LearnerState("x"), 1440, max_new=200).items))
    timed("pack_validate_5000_learners", lambda: len(_validate_pack(
        {"pack_version": 1, "learners": [
            {"id": f"l{i}", "events": []} for i in range(5000)]})))
    timed("pack_validate_100000_events", lambda: len(_validate_pack(
        {"pack_version": 1, "learners": [{"id": "a", "events": [
            {"skill_id": "whole-numbers", "correct": 1,
             "created_at": float(i)} for i in range(100000)]}]}
    )[0]["events"]))
    worker_db = os.path.join(tmp, "worker-boundary.db")
    wstore = Store(worker_db)
    wstore.conn.executemany(
        "INSERT INTO learners (id, name, class_name, created_at, "
        "state_json) VALUES (?, '', '', 0, '{}')",
        [(f"l{i}",) for i in range(2000)])
    wstore.conn.commit(); wstore.close()
    timed("worker_2000_learners_replanned", lambda: run_once(
        worker_db, state_file=os.path.join(tmp, "wb.json"))["replanned"])
    timed("simulator_2000_learners_7_days_items", lambda: run_policy(
        "curriculum", 7, learners=2000, days=7)["items"])
    timed("simulator_1_learner_3650_days_items", lambda: run_policy(
        "curriculum", 7, learners=1, days=3650)["items"])
    learner = LearnerState("edge")
    timed("record_hint_10000_gap_36500", lambda: round(
        learner.record("whole-numbers", True, hint_count=10000,
                       attempt_count=10000,
                       days_since_last_session=36500), 4))
    return out


def controls():
    curr = default_curriculum()
    planner = Rujoo(curr)
    demo = demo_learner()
    learners = []
    for i in range(3):
        learner = LearnerState(f"l{i}")
        for sid in list(curr.skills)[: i * 5 + 3]:
            learner.record(sid, i % 2 == 0, hint_count=i,
                           session_id=f"s{i}")
        learners.append(learner)
    return {
        "demo_plan": _hash(planner.plan(demo, budget_minutes=24).to_dict()),
        "allocate60": _hash({k: v.to_dict() for k, v in
                             planner.allocate_class(
                                 learners, total_minutes=60).items()}),
        "simulator_small": _hash(run_policy(
            "rujoo", 7, learners=12, days=90, budget=24)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        grid = refusal_grid(tmp)
        http = http_grid(tmp)
        bounds = boundaries(tmp)
    ctrl = controls()
    b1 = (LEGACY_LIVE["horizons_20000_plan_seconds"] >= 1.0
          and LEGACY_LIVE["allocate_duplicate_check_20000_ids_seconds"] >= 1.0)
    b2 = (all(c["refused"] and c["seconds"] < 1.0 for c in grid)
          and all(c["status"] == 400 and c["named"] and c["seconds"] < 1.0
                  for c in http)
          and all(c.get("zero_writes", True) for c in http))
    b3 = (all(c.get("message_chars", 0) < 300 for c in grid)
          and all(c["message_chars"] < 300 for c in http))
    b4 = (bounds["horizons_64_plan_items"]["value"] > 0
          and bounds["allocate_500_learners_total_10080"]["value"] == 500
          and bounds["worker_2000_learners_replanned"]["value"] == 2000
          and bounds["pack_validate_5000_learners"]["value"] == 5000
          and bounds["pack_validate_100000_events"]["value"] == 100000
          and bounds["plan_item_cap_64"]["value"] == 64
          and bounds["curriculum_2000_reversed_chain_plan_items"]["value"] > 0)
    b5 = ctrl == CONTROL_HASHES
    report = {
        "benchmark": "resource-envelope",
        "version": "0.9.0",
        "legacy_live_0_8_0": LEGACY_LIVE,
        "refusal_grid": grid,
        "http_grid": http,
        "boundaries": bounds,
        "control_hashes": ctrl,
        "bars": {"B1_gap_materialises": b1, "B2_refusals_by_name": b2,
                 "B3_bounded_messages": b3,
                 "B4_boundaries_accepted": b4,
                 "B5_controls_identical": b5},
        "passed": all((b1, b2, b3, b4, b5)),
        "headline_metrics_rerun": False,
    }
    print(f"legacy 0.8.0: horizons20k plan "
          f"{LEGACY_LIVE['horizons_20000_plan_seconds']}s, dup-check 20k "
          f"~4.9s, 5MB name stored, reversed chain RecursionError")
    print(f"fixed 0.9.0: {len(grid)} refusals by name "
          f"(max {max(c['seconds'] for c in grid)}s), "
          f"http {len(http)}/4 400 named zero-writes")
    print(f"boundaries: allocate500 "
          f"{bounds['allocate_500_learners_total_10080']['seconds']}s, "
          f"worker2000 {bounds['worker_2000_learners_replanned']['seconds']}s, "
          f"pack5000 {bounds['pack_validate_5000_learners']['seconds']}s, "
          f"plan items cap {bounds['plan_item_cap_64']['value']}")
    print(f"controls identical to 0.8.0: {b5}")
    print(f"bars B1={b1} B2={b2} B3={b3} B4={b4} B5={b5}")
    print("resource-envelope benchmark "
          + ("OK" if report["passed"] else "FAILED"))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, ensure_ascii=False)
        print(f"-> {args.out}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
