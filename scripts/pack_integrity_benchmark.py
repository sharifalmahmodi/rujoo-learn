"""Pack-integrity benchmark (0.5.0): complete, atomic, idempotent packs.

Legacy column: measured LIVE on unmodified 0.4.0 on 2026-12-26 with this
exact scenario (1,500-event learner, double import, invalid second
learner) and embedded below, labelled. Fixed column: run live here.
Writes docs/pack-integrity.json. Headline model/simulator metrics are
unchanged and not re-run.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from rujoo.curriculum import default_curriculum
from rujoo.packs import _canonical, export_pack, import_pack
from rujoo.store import Store

LEGACY_0_4_0 = {  # measured live on unmodified 0.4.0, same scenario
    "exported_events_for_1500": 1000,
    "events_after_double_import": 2000,
    "plans_after_double_import": 2,
    "timestamp_preserved": False,
    "partial_learners_left": ["L1", "L2"],
    "partial_events_left": 1000,
}


def scenario():
    cur = default_curriculum()
    sid = next(iter(cur.skills))
    tmp = tempfile.mkdtemp()
    src = Store(os.path.join(tmp, "src.db"))
    src.add_learner("L1", "A", "c1")
    for i in range(1500):
        src.record_event("L1", sid, i % 2 == 0, 0, 1)
    src.save_plan("L1", {"items": [sid], "minutes": 24})
    pack = export_pack(src, cur)
    out = {"exported_events_for_1500": len(pack["learners"][0]["events"])}
    dst = Store(os.path.join(tmp, "dst.db"))
    import_pack(dst, pack)
    import_pack(dst, pack)  # USB retry
    out["events_after_double_import"] = dst.stats()["events"]
    out["plans_after_double_import"] = dst.stats()["plans"]
    exp_ts = pack["learners"][0]["events"][0]["created_at"]
    got_ts = dst.events("L1", limit=1)[0]["created_at"]
    out["timestamp_preserved"] = abs(exp_ts - got_ts) < 1e-9
    pack2 = export_pack(src, cur, ["L1"])
    pack2["learners"].append({
        "id": "L2", "name": "B", "class_name": "c1", "state": {},
        "events": [{"skill_id": sid, "correct": True,
                    "hint_count": "many", "attempt_count": 1,
                    "created_at": 123.0}],
        "latest_plan": None})
    pack2.pop("checksum")
    pack2["checksum"] = hashlib.sha256(_canonical(pack2)).hexdigest()
    dst2 = Store(os.path.join(tmp, "dst2.db"))
    try:
        import_pack(dst2, pack2)
        out["partial_error"] = None
    except Exception as exc:  # named refusal expected
        out["partial_error"] = f"{type(exc).__name__}: {exc}"
    out["partial_learners_left"] = [l["id"] for l in dst2.list_learners()]
    out["partial_events_left"] = dst2.stats()["events"]
    return out


def main():
    fixed = scenario()
    result = {
        "scenario": "1,500-event learner export; same pack imported twice; "
                    "pack with invalid 2nd learner (hint_count='many')",
        "legacy_0_4_0_measured_live": LEGACY_0_4_0,
        "fixed_0_5_0": fixed,
        "headline_metrics": "unchanged, not re-run",
    }
    docs = os.path.join(os.path.dirname(__file__), "..", "docs",
                        "pack-integrity.json")
    with open(docs, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, ensure_ascii=False)
    print("pack integrity: legacy 0.4.0 (measured live) -> fixed 0.5.0")
    print(f"  exported events of 1500 : {LEGACY_0_4_0['exported_events_for_1500']}"
          f" -> {fixed['exported_events_for_1500']}")
    print(f"  events after 2x import  : {LEGACY_0_4_0['events_after_double_import']}"
          f" -> {fixed['events_after_double_import']}")
    print(f"  plans after 2x import   : {LEGACY_0_4_0['plans_after_double_import']}"
          f" -> {fixed['plans_after_double_import']}")
    print(f"  timestamp preserved     : {LEGACY_0_4_0['timestamp_preserved']}"
          f" -> {fixed['timestamp_preserved']}")
    print(f"  invalid pack left       : learners "
          f"{LEGACY_0_4_0['partial_learners_left']} events "
          f"{LEGACY_0_4_0['partial_events_left']} -> learners "
          f"{fixed['partial_learners_left']} events {fixed['partial_events_left']}")
    print(f"  refusal                 : {fixed['partial_error']}")


if __name__ == "__main__":
    main()
