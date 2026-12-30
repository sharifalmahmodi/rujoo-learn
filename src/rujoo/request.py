"""Strict request contract shared by every door (API, CLI, SDK, core).

Before 0.4.0 each door coerced instead of validating: the API turned
``correct: "false"`` into a correct answer via ``bool()``, truncated
fractional hint counts via ``int()``, accepted NaN/string budgets via
``float()``, silently ignored typo'd keys (``budget_minute: 6`` planned
at the 24-minute default), crashed unnamed on missing keys, and happily
recorded events/plans for learner_ids that were never added. Measured
in docs/request-contract.json (scripts/request_contract_benchmark.py).

The contract: no coercions (a JSON string is not a number, 1 is not a
boolean), no unknown keys, required fields named when missing, counts
are whole numbers in range, quantities are finite reals in range, ids
are non-empty strings, skills must exist in the curriculum. Legal
edges stay legal: budget/total 0 (empty plan), hint_count 0, gap 0.
"""
from __future__ import annotations

import json
import math


class RequestContractError(ValueError):
    """A request field violated the contract; the message names it."""


# -- resource envelope (0.9.0) -------------------------------------------
# Generous for a school hub / shared-device session, finite for a
# hostile or typo'd small input. Each cap is refused by field name
# before the allocation/loop it bounds, at every door that reaches it.
MAX_BODY_BYTES = 1_000_000            # HTTP request body
MAX_RESPONSE_BYTES = 16_000_000       # SDK response read
MAX_ID_CHARS = 128                    # learner/skill ids
MAX_NAME_CHARS = 256                  # names, class names, token labels
MAX_SESSION_ID_CHARS = 128
MAX_HINT_COUNT = 10_000               # per response
MAX_ATTEMPT_COUNT = 10_000            # per response
MAX_GAP_DAYS = 36_500                 # ~100 years of absence
MAX_BUDGET_MINUTES = 1_440            # one session <= 24 h
MAX_TOTAL_MINUTES = 10_080            # shared-device split <= 1 week
MAX_LEARNERS_PER_ALLOCATION = 500
MAX_PLAN_ITEMS = 64                   # items in one session plan
MAX_HORIZON_POINTS = 64
MAX_HORIZON_DAYS = 3_650
MAX_HORIZON_PROBABILITY = 1_000_000
MAX_PLANNER_WEIGHT = 1_000
MAX_SKILLS = 2_000                    # curriculum size
MAX_PREREQUISITES_PER_SKILL = 64
MIN_SKILL_MINUTES = 0.05
MAX_SKILL_MINUTES = 480
MAX_SKILL_IMPORTANCE = 1_000
MAX_LEARNER_SKILLS = 2_000            # distinct skills in one learner state
MAX_SIM_LEARNERS = 2_000
MAX_SIM_DAYS = 3_650
MAX_SIM_SEEDS = 64
MAX_CLI_BENCHMARK_LEARNERS = 500
MAX_PACK_LEARNERS = 5_000
MAX_PACK_EVENTS_PER_LEARNER = 100_000
MAX_PACK_EVENTS_TOTAL = 500_000
MAX_PACK_BYTES = 128_000_000          # pack file read at the CLI door
MAX_STATE_BYTES = 1_000_000           # one learner state, serialised
MAX_PLAN_BYTES = 1_000_000            # one stored plan, serialised
MAX_EVENT_LIMIT = 100_000             # explicit store.events(limit=...)
MAX_AUDIT_LIMIT = 10_000
MAX_WORKER_LEARNERS = 2_000           # learners per nightly sweep
MAX_CLASS_SUMMARY_LEARNERS = 5_000
MAX_CURRICULUM_TEXT_CHARS = 16_000_000
MAX_MODEL_BYTES = 16_000_000
MAX_MODEL_ENTRIES = 10_000            # per model section / skill_rates
MAX_SCENARIO_BYTES = 1_000_000        # gate scenario file
MAX_TIMESTAMP = 253_402_300_799       # 9999-12-31, epoch seconds


def short_repr(value, limit=80):
    """Bounded repr for refusal messages: never echo a huge input back
    (a 5 MB name, a 100,000-digit int) inside the error that refuses it."""
    if type(value) is int and value.bit_length() > 128:
        return f"<int with {value.bit_length()} bits>"
    if type(value) is str and len(value) > limit:
        return f"<str of {len(value)} chars> {value[:40]!r}..."
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "..."


def check_count(name, count, maximum):
    """Refuse a collection size over the envelope, by field name."""
    if count > maximum:
        raise RequestContractError(
            f"{name} has {count} entries, exceeding the {maximum} "
            f"resource envelope")
    return count


def loads_json_strict(text):
    """Parse JSON text refusing duplicate keys and NaN/Infinity (0.8.0).

    Plain ``json.loads`` keeps the last value of a duplicated key at
    any depth, so ``{"correct": false, "correct": true}`` silently
    rewrote a wrong answer as correct at every door that parsed text
    (HTTP bodies, gate scenario files, pack import, curriculum JSON,
    the model artifact) -- measured in docs/duplicate-key.json. The
    pack checksum could not catch it: it seals the parsed dict, i.e.
    the last-wins result. NaN/Infinity constants are refused too;
    field checks already caught them where fields are validated, but
    nested pack state carried a bare NaN token into the store.
    Identical-value duplicates are refused as well: the text is
    ambiguous either way. Dict-API callers are unaffected.
    """
    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise RequestContractError(
                    f"duplicate JSON key {short_repr(key, 40)} (last value would "
                    f"silently win)")
            obj[key] = value
        return obj

    def no_constant(name):
        raise RequestContractError(
            f"non-finite JSON constant {name} is not accepted")

    try:
        return json.loads(text, object_pairs_hook=no_duplicates,
                          parse_constant=no_constant)
    except RecursionError:
        # ~500k nested brackets fit in a 1 MB body; the parser recursed
        # and crashed the handler unnamed before 0.9.0.
        raise RequestContractError(
            "JSON nesting too deep (resource envelope)") from None
    except json.JSONDecodeError:
        raise
    except ValueError as exc:
        # e.g. an integer literal past Python's digit limit.
        raise RequestContractError(
            f"invalid JSON number: {short_repr(str(exc))}") from None


def check_bool(name, value):
    if type(value) is not bool:
        raise RequestContractError(
            f"{name} must be true or false, got {short_repr(value)}")
    return value


def check_int(name, value, minimum=None, maximum=None):
    if type(value) is not int:  # bool is not an int here
        raise RequestContractError(
            f"{name} must be a whole number, got {short_repr(value)}")
    if minimum is not None and value < minimum:
        raise RequestContractError(
            f"{name} must be >= {minimum}, got {short_repr(value)}")
    if maximum is not None and value > maximum:
        raise RequestContractError(
            f"{name} must be <= {maximum} (resource envelope), "
            f"got {short_repr(value)}")
    return value


def check_number(name, value, minimum=None, maximum=None,
                 exclusive_minimum=False):
    # Ints are finite by construction; math.isfinite(10**400) raised an
    # unnamed OverflowError before 0.9.0, so only floats are checked.
    if type(value) not in (int, float) or \
            (type(value) is float and not math.isfinite(value)):
        raise RequestContractError(
            f"{name} must be a finite number, got {short_repr(value)}")
    # Return the original int/float unchanged: converting 24 -> 24.0
    # would change plan JSON bytes for valid requests.
    if minimum is not None:
        if exclusive_minimum and value <= minimum:
            raise RequestContractError(
                f"{name} must be > {minimum}, got {short_repr(value)}")
        if not exclusive_minimum and value < minimum:
            raise RequestContractError(
                f"{name} must be >= {minimum}, got {short_repr(value)}")
    if maximum is not None and value > maximum:
        raise RequestContractError(
            f"{name} must be <= {maximum} (resource envelope), "
            f"got {short_repr(value)}")
    return value


def check_str(name, value, allow_empty=False, max_length=None):
    if type(value) is not str or (not allow_empty and not value.strip()):
        raise RequestContractError(
            f"{name} must be a {'string' if allow_empty else 'non-empty string'}, "
            f"got {short_repr(value)}")
    if max_length is not None and len(value) > max_length:
        raise RequestContractError(
            f"{name} is {len(value)} chars, exceeding the "
            f"{max_length}-char resource envelope")
    return value


def _body(body, allowed, required):
    if type(body) is not dict:
        raise RequestContractError(
            f"request body must be a JSON object, got {short_repr(body)}")
    unknown = sorted(set(body) - set(allowed), key=str)
    if unknown:
        shown = ", ".join(short_repr(u, 40) for u in unknown[:8])
        if len(unknown) > 8:
            shown += f", ... ({len(unknown)} unknown fields)"
        raise RequestContractError(
            f"unknown field(s): {shown} "
            f"(allowed: {', '.join(sorted(allowed))})")
    for field in required:
        if field not in body:
            raise RequestContractError(f"{field} is required")
    return body


def parse_learner_request(body):
    _body(body, ("id", "name", "class_name"), ("id",))
    return {"id": check_str("id", body["id"], max_length=MAX_ID_CHARS),
            "name": check_str("name", body.get("name", ""), allow_empty=True,
                              max_length=MAX_NAME_CHARS),
            "class_name": check_str("class_name", body.get("class_name", ""),
                                    allow_empty=True,
                                    max_length=MAX_NAME_CHARS)}


def parse_event_request(body, skill_ids):
    _body(body, ("learner_id", "skill_id", "correct", "hint_count",
                 "attempt_count", "days_since_last_session", "session_id"),
          ("learner_id", "skill_id", "correct"))
    skill_id = check_str("skill_id", body["skill_id"],
                         max_length=MAX_ID_CHARS)
    if skill_id not in skill_ids:
        raise RequestContractError(
            f"skill_id {short_repr(skill_id)} is not in the curriculum")
    session_id = body.get("session_id")
    if session_id is not None:
        session_id = check_str("session_id", session_id,
                               max_length=MAX_SESSION_ID_CHARS)
    return {"learner_id": check_str("learner_id", body["learner_id"],
                                    max_length=MAX_ID_CHARS),
            "skill_id": skill_id,
            "correct": check_bool("correct", body["correct"]),
            "hint_count": check_int("hint_count", body.get("hint_count", 0),
                                    0, MAX_HINT_COUNT),
            "attempt_count": check_int("attempt_count",
                                       body.get("attempt_count", 1), 1,
                                       MAX_ATTEMPT_COUNT),
            "days_since_last_session": check_number(
                "days_since_last_session",
                body.get("days_since_last_session", 0), 0, MAX_GAP_DAYS),
            "session_id": session_id}


def parse_plan_request(body):
    _body(body, ("learner_id", "budget_minutes"), ("learner_id",))
    return {"learner_id": check_str("learner_id", body["learner_id"],
                                    max_length=MAX_ID_CHARS),
            "budget_minutes": check_number(
                "budget_minutes", body.get("budget_minutes", 24), 0,
                MAX_BUDGET_MINUTES)}


def parse_allocate_request(body):
    _body(body, ("learner_ids", "total_minutes"),
          ("learner_ids", "total_minutes"))
    ids = body["learner_ids"]
    if type(ids) is not list:
        raise RequestContractError(
            f"learner_ids must be a list of learner ids, "
            f"got {short_repr(ids)}")
    # Count first: before 0.9.0 a 20,000-id list burned ~5 s in the
    # O(n^2) duplicate check (ids.count per id) before any refusal.
    check_count("learner_ids", len(ids), MAX_LEARNERS_PER_ALLOCATION)
    ids = [check_str("learner_ids entry", lid, max_length=MAX_ID_CHARS)
           for lid in ids]
    seen, duplicates = set(), set()
    for lid in ids:
        (duplicates if lid in seen else seen).add(lid)
    if duplicates:
        raise RequestContractError(
            f"learner_ids contains duplicate id(s): "
            f"{', '.join(sorted(duplicates)[:8])}")
    return {"learner_ids": ids,
            "total_minutes": check_number("total_minutes",
                                          body["total_minutes"], 0,
                                          MAX_TOTAL_MINUTES)}
