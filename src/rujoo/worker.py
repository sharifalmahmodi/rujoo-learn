"""Background worker: nightly replan + stale-learner sweep.

Run from cron/systemd-timer or `rujoo worker --once`. For every learner it
ages skill states by the days since the last run, regenerates the session
plan so the morning sheet is ready, and reports learners whose diagnostic
probe is overdue (long absence + high uncertainty). Idempotent: running it
twice in a day only ages by the elapsed fraction.
"""
from __future__ import annotations

import json
import os
import time

from .curriculum import default_curriculum
from .request import check_number
from .rujoo import Rujoo
from .server import learner_to_state, state_to_learner
from .store import Store


def run_once(db_path="rujoo.db", budget_minutes=24.0, state_file=None):
    budget_minutes = check_number("budget_minutes", budget_minutes, 0)
    store = Store(db_path)
    curriculum = default_curriculum()
    planner = Rujoo(curriculum)
    state_file = state_file or (db_path + ".worker.json")
    now = time.time()
    last = now
    if os.path.exists(state_file):
        try:
            last = json.load(open(state_file, encoding="utf-8"))["last_run"]
        except (ValueError, KeyError, OSError):
            last = now
    elapsed_days = max(0.0, (now - last) / 86400.0)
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
