"""Background worker: nightly replan + stale-learner sweep.

Run from cron/systemd-timer or `rujoo worker --once`. For every learner it
ages skill states by the days since the last run, regenerates the session
plan so the morning sheet is ready, and reports learners whose diagnostic
probe is overdue (long absence + high uncertainty). Idempotent: running it
twice in a day only ages by the elapsed fraction.
"""
from __future__ import annotations

import json
import math
import os
import time

from .curriculum import default_curriculum
from .request import (MAX_BUDGET_MINUTES, MAX_GAP_DAYS,
                      MAX_WORKER_LEARNERS, RequestContractError,
                      check_number)
from .rujoo import Rujoo
from .server import learner_to_state, state_to_learner
from .store import Store


def run_once(db_path="rujoo.db", budget_minutes=24.0, state_file=None):
    budget_minutes = check_number("budget_minutes", budget_minutes, 0,
                                  MAX_BUDGET_MINUTES)
    store = Store(db_path)
    # Resource envelope (0.9.0): the sweep replans every learner
    # (500 learners took ~2 s; unbounded stores ran unboundedly).
    # Refuse by name before any ageing/plan write past the cap --
    # a named job failure, not a silent partial sweep.
    if store.learner_count() > MAX_WORKER_LEARNERS:
        raise RequestContractError(
            f"worker learners has {store.learner_count()} entries, "
            f"exceeding the {MAX_WORKER_LEARNERS}-learner resource "
            f"envelope; split the store or raise the cap deliberately")
    curriculum = default_curriculum()
    planner = Rujoo(curriculum)
    state_file = state_file or (db_path + ".worker.json")
    now = time.time()
    last = now
    if os.path.exists(state_file):
        try:
            if os.path.getsize(state_file) > 65_536:
                raise ValueError("worker state file too large")
            last = json.load(open(state_file, encoding="utf-8"))["last_run"]
            if type(last) not in (int, float) or not math.isfinite(last):
                last = now
        except (ValueError, KeyError, OSError):
            last = now
    # Clamp ageing to the envelope: a tampered/ancient last_run aged
    # every skill by an unbounded (even infinite) absence before.
    elapsed_days = min(MAX_GAP_DAYS,
                       max(0.0, (now - last) / 86400.0))
    replanned, overdue = 0, []
    for row in store.list_learners():
        learner = state_to_learner(row["id"], store.load_state(row["id"]))
        for st in learner.skills.values():
            st.last_seen_days_ago += elapsed_days
            if st.last_seen_days_ago >= 30 and st.uncertainty >= 0.3:
                overdue.append({"learner_id": row["id"],
                                "days_absent": round(st.last_seen_days_ago, 1)})
                break
        plan = planner.plan(learner, budget_minutes=budget_minutes)
        store.save_plan(row["id"], plan.to_dict())
        store.save_state(row["id"], learner_to_state(learner))
        replanned += 1
    with open(state_file, "w", encoding="utf-8") as fh:
        json.dump({"last_run": now}, fh)
    store.audit("worker", "replan", f"{replanned} learners, {len(overdue)} overdue")
    return {"replanned": replanned, "overdue": overdue,
            "elapsed_days": round(elapsed_days, 3)}
