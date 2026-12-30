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

from .request import (MAX_ATTEMPT_COUNT, MAX_HINT_COUNT, MAX_ID_CHARS,
                      MAX_LEARNER_SKILLS, MAX_NAME_CHARS,
                      MAX_PACK_EVENTS_PER_LEARNER, MAX_PACK_EVENTS_TOTAL,
                      MAX_PACK_LEARNERS, MAX_PLAN_BYTES, MAX_STATE_BYTES,
                      MAX_TIMESTAMP, RequestContractError, check_count,
                      check_int, check_number, check_str, short_repr)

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
    # Resource envelope (0.9.0): counts are checked (COUNT queries)
    # before any learner/event rows are loaded into the payload, so
    # an oversized export refuses by name instead of allocating a
    # pack the import door would then refuse. Export in batches by
    # learner_ids past the cap; nothing is silently truncated.
    if learner_ids is not None:
        learner_ids = list(learner_ids)
        check_count("learner_ids", len(learner_ids), MAX_PACK_LEARNERS)
    elif store.learner_count() > MAX_PACK_LEARNERS:
        raise RequestContractError(
            f"pack learners has {store.learner_count()} entries, "
            f"exceeding the {MAX_PACK_LEARNERS} resource envelope; "
            f"export in batches by learner_ids")
    learners = store.list_learners()
    if learner_ids is not None:
        wanted = [check_str("learner_id", lid, max_length=MAX_ID_CHARS)
                  for lid in learner_ids]
        known = {l["id"] for l in learners}
        unknown = [lid for lid in wanted if lid not in known]
        if unknown:
            raise RequestContractError(
                f"unknown learner_id {short_repr(unknown[0])} in pack export")
        learners = [l for l in learners if l["id"] in set(wanted)]
    total_events = 0
    for learner in learners:
        count = store.event_count(learner["id"])
        check_count(f"pack learner {learner['id']!r} events", count,
                    MAX_PACK_EVENTS_PER_LEARNER)
        total_events += count
        check_count("pack events", total_events, MAX_PACK_EVENTS_TOTAL)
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
    if len(checksum) != 64:
        return False, "checksum mismatch: pack was modified or corrupted"
    payload = {k: v for k, v in pack.items() if k != "checksum"}
    try:
        digest = hashlib.sha256(_canonical(payload)).hexdigest()
    except (RecursionError, TypeError, ValueError):
        # Deeply nested / non-JSON payload (0.9.0): refuse, don't crash.
        return False, "pack payload nesting too deep (resource envelope)"
    if digest != checksum:
        return False, "checksum mismatch: pack was modified or corrupted"
    return True, "ok"


def _check_blob(name, value, maximum):
    """Serialised-size cap for nested pack state/plan (0.9.0): before,
    a 100,000-skill state and a 1 MB plan string were stored verbatim
    and reloaded on every request for that learner."""
    try:
        size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
    except (RecursionError, TypeError, ValueError):
        raise RequestContractError(
            f"{name} nesting too deep or not JSON (resource envelope)"
        ) from None
    if size > maximum:
        raise RequestContractError(
            f"{name} serialises to {size} bytes, exceeding the "
            f"{maximum}-byte resource envelope")


def _validate_pack(pack):
    """Whole-pack validation by field name; returns normalized learners.
    Nothing is written until this returns (0.5.0)."""
    unknown = sorted(set(pack) - _TOP_KEYS, key=str)
    if unknown:
        raise RequestContractError(
            f"unknown pack field(s): "
            f"{', '.join(short_repr(u, 40) for u in unknown[:8])}")
    if "exported_at" in pack:
        check_number("pack exported_at", pack["exported_at"], 0,
                     MAX_TIMESTAMP)
    if "curriculum" in pack and type(pack["curriculum"]) is not dict:
        raise RequestContractError("pack curriculum must be a JSON object")
    learners = pack.get("learners")
    if type(learners) is not list:
        raise RequestContractError("pack learners must be a list")
    # Count first (0.9.0): the duplicate check below was O(n^2)
    # (ids.count per id; 20,000 learners took ~5 s before refusing
    # or importing anything).
    check_count("pack learners", len(learners), MAX_PACK_LEARNERS)
    normalized, ids = [], []
    total_events = 0
    for learner in learners:
        if type(learner) is not dict or "id" not in learner:
            raise RequestContractError("pack learner entry needs an id")
        unknown = sorted(set(learner) - _LEARNER_KEYS, key=str)
        if unknown:
            raise RequestContractError(
                f"unknown pack learner field(s): "
                f"{', '.join(short_repr(u, 40) for u in unknown[:8])}")
        lid = check_str("pack learner id", learner["id"],
                        max_length=MAX_ID_CHARS)
        ids.append(lid)
        state = learner.get("state")
        if state is not None and type(state) is not dict:
            raise RequestContractError(
                f"pack learner {lid!r} state must be a JSON object")
        if state is not None:
            _check_blob(f"pack learner {lid!r} state", state,
                        MAX_STATE_BYTES)
            for section in ("skills", "interactions_since"):
                entries = state.get(section)
                if type(entries) is dict:
                    check_count(f"pack learner {lid!r} state {section}",
                                len(entries), MAX_LEARNER_SKILLS)
        plan = learner.get("latest_plan")
        if plan is not None and type(plan) is not dict:
            raise RequestContractError(
                f"pack learner {lid!r} latest_plan must be a JSON object")
        if plan is not None:
            _check_blob(f"pack learner {lid!r} latest_plan", plan,
                        MAX_PLAN_BYTES)
        raw_events = learner.get("events", [])
        if type(raw_events) is not list:
            raise RequestContractError(
                f"pack learner {lid!r} events must be a list")
        check_count(f"pack learner {lid!r} events", len(raw_events),
                    MAX_PACK_EVENTS_PER_LEARNER)
        total_events += len(raw_events)
        check_count("pack events", total_events, MAX_PACK_EVENTS_TOTAL)
        events = []
        for event in raw_events:
            if type(event) is not dict:
                raise RequestContractError(
                    f"pack learner {lid!r} event must be a JSON object")
            unknown = sorted(set(event) - _EVENT_KEYS, key=str)
            if unknown:
                raise RequestContractError(
                    f"unknown pack event field(s): "
                    f"{', '.join(short_repr(u, 40) for u in unknown[:8])}")
            if "skill_id" not in event or "correct" not in event:
                raise RequestContractError(
                    f"pack learner {lid!r} event needs skill_id and correct")
            correct = event["correct"]
            if type(correct) is bool:
                correct = 1 if correct else 0
            elif type(correct) is not int or correct not in (0, 1):
                raise RequestContractError(
                    f"pack event correct must be true/false or 0/1, "
                    f"got {short_repr(correct)}")
            created_at = event.get("created_at")
            if created_at is not None:
                created_at = check_number("pack event created_at",
                                          created_at, 0, MAX_TIMESTAMP)
            events.append({
                "skill_id": check_str("pack event skill_id",
                                      event["skill_id"],
                                      max_length=MAX_ID_CHARS),
                "correct": correct,
                "hint_count": check_int("hint_count",
                                        event.get("hint_count", 0), 0,
                                        MAX_HINT_COUNT),
                "attempt_count": check_int("attempt_count",
                                           event.get("attempt_count", 1), 1,
                                           MAX_ATTEMPT_COUNT),
                "created_at": created_at,
            })
        normalized.append({
            "id": lid,
            "name": check_str("pack learner name",
                              learner.get("name", ""), allow_empty=True,
                              max_length=MAX_NAME_CHARS),
            "class_name": check_str("pack learner class_name",
                                    learner.get("class_name", ""),
                                    allow_empty=True,
                                    max_length=MAX_NAME_CHARS),
            "state": state, "events": events, "latest_plan": plan,
        })
    seen, dup_set = set(), set()
    for i in ids:
        (dup_set if i in seen else seen).add(i)
    duplicates = sorted(dup_set)
    if duplicates:
        raise RequestContractError(
            f"pack contains duplicate learner id(s): "
            f"{', '.join(duplicates[:8])}")
    return normalized


def import_pack(store, pack, actor="coordinator"):
    check_str("actor", actor, allow_empty=True, max_length=MAX_NAME_CHARS)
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
