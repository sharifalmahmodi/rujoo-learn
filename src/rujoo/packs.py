"""Offline packs: carry a class between disconnected sites on USB/SD.

A pack is one JSON file: curriculum, learner states, events and plans,
sealed with a SHA-256 checksum over the canonical payload. Import verifies
the checksum before touching the store and refuses a tampered pack. No
child data leaves the building unless a coordinator physically carries it.

0.5.0 pack integrity (measured in docs/pack-integrity.json): export
carries ALL events (before, the store's default 1,000-row page silently
truncated a busy learner), import validates the whole pack by field name
before any mutation and then writes atomically in one transaction
(before, an invalid second learner left the first imported), and
re-importing the same pack — the normal USB retry after an uncertain
copy — is idempotent: events already present (count-aware identity
including their original created_at, which is now preserved) and an
identical latest plan are not duplicated.
"""
from __future__ import annotations

import hashlib
import json
import time

from .request import (RequestContractError, check_int, check_number,
                      check_str)

PACK_VERSION = 1

_TOP_KEYS = {"pack_version", "exported_at", "curriculum", "learners",
             "checksum"}
_LEARNER_KEYS = {"id", "name", "class_name", "state", "events",
                 "latest_plan"}
_EVENT_KEYS = {"skill_id", "correct", "hint_count", "attempt_count",
               "created_at"}


def _canonical(payload):
    return json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")


def export_pack(store, curriculum, learner_ids=None):
    learners = store.list_learners()
    if learner_ids is not None:
        wanted = [check_str("learner_id", lid) for lid in learner_ids]
        known = {l["id"] for l in learners}
        unknown = [lid for lid in wanted if lid not in known]
        if unknown:
            raise RequestContractError(
                f"unknown learner_id {unknown[0]!r} in pack export")
        learners = [l for l in learners if l["id"] in set(wanted)]
    payload = {
        "pack_version": PACK_VERSION,
        "exported_at": time.time(),
        "curriculum": curriculum.to_dict(),
        "learners": [
            {**learner, "state": store.load_state(learner["id"]),
             "events": store.events(learner["id"], limit=None),
             "latest_plan": store.latest_plan(learner["id"])}
            for learner in learners],
    }
    payload["checksum"] = hashlib.sha256(_canonical(payload)).hexdigest()
    return payload


def verify_pack(pack):
    if type(pack) is not dict:
        return False, "pack must be a JSON object"
    if type(pack.get("pack_version")) is not int \
            or pack.get("pack_version") != PACK_VERSION:
        return False, f"unsupported pack_version {pack.get('pack_version')}"
    checksum = pack.get("checksum")
    if type(checksum) is not str:
        return False, "pack checksum must be a string"
    payload = {k: v for k, v in pack.items() if k != "checksum"}
    if hashlib.sha256(_canonical(payload)).hexdigest() != checksum:
        return False, "checksum mismatch: pack was modified or corrupted"
    return True, "ok"


def _validate_pack(pack):
    """Whole-pack validation by field name; returns normalized learners.
    Nothing is written until this returns (0.5.0)."""
    unknown = sorted(set(pack) - _TOP_KEYS)
    if unknown:
        raise RequestContractError(
            f"unknown pack field(s): {', '.join(unknown)}")
    if "exported_at" in pack:
        check_number("pack exported_at", pack["exported_at"], 0)
    if "curriculum" in pack and type(pack["curriculum"]) is not dict:
        raise RequestContractError("pack curriculum must be a JSON object")
    learners = pack.get("learners")
    if type(learners) is not list:
        raise RequestContractError("pack learners must be a list")
    normalized, ids = [], []
    for learner in learners:
        if type(learner) is not dict or "id" not in learner:
            raise RequestContractError("pack learner entry needs an id")
        unknown = sorted(set(learner) - _LEARNER_KEYS)
        if unknown:
            raise RequestContractError(
                f"unknown pack learner field(s): {', '.join(unknown)}")
        lid = check_str("pack learner id", learner["id"])
        ids.append(lid)
        state = learner.get("state")
        if state is not None and type(state) is not dict:
            raise RequestContractError(
                f"pack learner {lid!r} state must be a JSON object")
        plan = learner.get("latest_plan")
        if plan is not None and type(plan) is not dict:
            raise RequestContractError(
                f"pack learner {lid!r} latest_plan must be a JSON object")
        raw_events = learner.get("events", [])
        if type(raw_events) is not list:
            raise RequestContractError(
                f"pack learner {lid!r} events must be a list")
        events = []
        for event in raw_events:
            if type(event) is not dict:
                raise RequestContractError(
                    f"pack learner {lid!r} event must be a JSON object")
            unknown = sorted(set(event) - _EVENT_KEYS)
            if unknown:
                raise RequestContractError(
                    f"unknown pack event field(s): {', '.join(unknown)}")
            if "skill_id" not in event or "correct" not in event:
                raise RequestContractError(
                    f"pack learner {lid!r} event needs skill_id and correct")
            correct = event["correct"]
            if type(correct) is bool:
                correct = 1 if correct else 0
            elif type(correct) is not int or correct not in (0, 1):
                raise RequestContractError(
                    f"pack event correct must be true/false or 0/1, "
                    f"got {correct!r}")
            created_at = event.get("created_at")
            if created_at is not None:
                created_at = check_number("pack event created_at",
                                          created_at, 0)
            events.append({
                "skill_id": check_str("pack event skill_id",
                                      event["skill_id"]),
                "correct": correct,
                "hint_count": check_int("hint_count",
                                        event.get("hint_count", 0), 0),
                "attempt_count": check_int("attempt_count",
                                           event.get("attempt_count", 1), 1),
                "created_at": created_at,
            })
        normalized.append({
            "id": lid,
            "name": check_str("pack learner name",
                              learner.get("name", ""), allow_empty=True),
            "class_name": check_str("pack learner class_name",
                                    learner.get("class_name", ""),
                                    allow_empty=True),
            "state": state, "events": events, "latest_plan": plan,
        })
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise RequestContractError(
            f"pack contains duplicate learner id(s): {', '.join(duplicates)}")
    return normalized


def import_pack(store, pack, actor="coordinator"):
    ok, message = verify_pack(pack)
    if not ok:
        raise ValueError(message)
    learners = _validate_pack(pack)  # refuse by name before any write
    with store.transaction():        # all learners or none
        for learner in learners:
            store.add_learner(learner["id"], learner["name"],
                              learner["class_name"])
            if learner["state"]:
                store.save_state(learner["id"], learner["state"])
            present = store.event_keys(learner["id"])
            for event in learner["events"]:
                key = (event["skill_id"], event["correct"],
                       event["hint_count"], event["attempt_count"],
                       event["created_at"])
                if event["created_at"] is not None and present[key] > 0:
                    present[key] -= 1  # already imported; skip duplicate
                    continue
                store.record_event(
                    learner["id"], event["skill_id"],
                    bool(event["correct"]), event["hint_count"],
                    event["attempt_count"], created_at=event["created_at"])
            plan = learner["latest_plan"]
            if plan and not store.plan_exists(learner["id"], plan):
                store.save_plan(learner["id"], plan)
        store.audit(actor, "pack.import", f"{len(learners)} learners")
    return len(learners)
