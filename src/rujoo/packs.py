"""Offline packs: carry a class between disconnected sites on USB/SD.

A pack is one JSON file: curriculum, learner states, events and plans,
sealed with a SHA-256 checksum over the canonical payload. Import verifies
the checksum before touching the store and refuses a tampered pack. No
child data leaves the building unless a coordinator physically carries it.
"""
from __future__ import annotations

import hashlib
import json
import time

from .request import RequestContractError, check_str

PACK_VERSION = 1


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")


def export_pack(store, curriculum, learner_ids=None):
    learners = store.list_learners()
    if learner_ids is not None:
        learners = [l for l in learners if l["id"] in set(learner_ids)]
    payload = {
        "pack_version": PACK_VERSION,
        "exported_at": time.time(),
        "curriculum": curriculum.to_dict(),
        "learners": [
            {**learner, "state": store.load_state(learner["id"]),
             "events": store.events(learner["id"]),
             "latest_plan": store.latest_plan(learner["id"])}
            for learner in learners],
    }
    payload["checksum"] = hashlib.sha256(_canonical(payload)).hexdigest()
    return payload


def verify_pack(pack):
    if type(pack) is not dict:
        return False, "pack must be a JSON object"
    if pack.get("pack_version") != PACK_VERSION:
        return False, f"unsupported pack_version {pack.get('pack_version')}"
    checksum = pack.get("checksum")
    payload = {k: v for k, v in pack.items() if k != "checksum"}
    if hashlib.sha256(_canonical(payload)).hexdigest() != checksum:
        return False, "checksum mismatch: pack was modified or corrupted"
    return True, "ok"


def import_pack(store, pack, actor="coordinator"):
    ok, message = verify_pack(pack)
    if not ok:
        raise ValueError(message)
    learners = pack.get("learners")
    if type(learners) is not list:
        raise RequestContractError("pack learners must be a list")
    ids = []
    for learner in learners:
        if type(learner) is not dict or "id" not in learner:
            raise RequestContractError("pack learner entry needs an id")
        ids.append(check_str("pack learner id", learner["id"]))
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise RequestContractError(
            f"pack contains duplicate learner id(s): {', '.join(duplicates)}")
    imported = 0
    for learner in learners:
        store.add_learner(learner["id"], learner.get("name", ""),
                          learner.get("class_name", ""))
        if learner.get("state"):
            store.save_state(learner["id"], learner["state"])
        for event in learner.get("events", []):
            store.record_event(learner["id"], event["skill_id"], event["correct"],
                               event.get("hint_count", 0), event.get("attempt_count", 1))
        if learner.get("latest_plan"):
            store.save_plan(learner["id"], learner["latest_plan"])
        imported += 1
    store.audit(actor, "pack.import", f"{imported} learners")
    return imported
