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
                    f"duplicate JSON key {key!r} (last value would "
                    f"silently win)")
            obj[key] = value
        return obj

    def no_constant(name):
        raise RequestContractError(
            f"non-finite JSON constant {name} is not accepted")

    return json.loads(text, object_pairs_hook=no_duplicates,
                      parse_constant=no_constant)


def check_bool(name, value):
    if type(value) is not bool:
        raise RequestContractError(f"{name} must be true or false, got {value!r}")
    return value


def check_int(name, value, minimum=None):
    if type(value) is not int:  # bool is not an int here
        raise RequestContractError(
            f"{name} must be a whole number, got {value!r}")
    if minimum is not None and value < minimum:
        raise RequestContractError(f"{name} must be >= {minimum}, got {value}")
    return value


def check_number(name, value, minimum=None, maximum=None,
                 exclusive_minimum=False):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise RequestContractError(
            f"{name} must be a finite number, got {value!r}")
    # Return the original int/float unchanged: converting 24 -> 24.0
    # would change plan JSON bytes for valid requests.
    if minimum is not None:
        if exclusive_minimum and value <= minimum:
            raise RequestContractError(f"{name} must be > {minimum}, got {value}")
        if not exclusive_minimum and value < minimum:
            raise RequestContractError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise RequestContractError(f"{name} must be <= {maximum}, got {value}")
    return value


def check_str(name, value, allow_empty=False):
    if type(value) is not str or (not allow_empty and not value.strip()):
        raise RequestContractError(
            f"{name} must be a {'string' if allow_empty else 'non-empty string'}, "
            f"got {value!r}")
    return value


def _body(body, allowed, required):
    if type(body) is not dict:
        raise RequestContractError(f"request body must be a JSON object, got {body!r}")
    unknown = sorted(set(body) - set(allowed))
    if unknown:
        raise RequestContractError(
            f"unknown field(s): {', '.join(unknown)} "
            f"(allowed: {', '.join(sorted(allowed))})")
    for field in required:
        if field not in body:
            raise RequestContractError(f"{field} is required")
    return body


def parse_learner_request(body):
    _body(body, ("id", "name", "class_name"), ("id",))
    return {"id": check_str("id", body["id"]),
            "name": check_str("name", body.get("name", ""), allow_empty=True),
            "class_name": check_str("class_name", body.get("class_name", ""),
                                    allow_empty=True)}


def parse_event_request(body, skill_ids):
    _body(body, ("learner_id", "skill_id", "correct", "hint_count",
                 "attempt_count", "days_since_last_session", "session_id"),
          ("learner_id", "skill_id", "correct"))
    skill_id = check_str("skill_id", body["skill_id"])
    if skill_id not in skill_ids:
        raise RequestContractError(f"skill_id {skill_id!r} is not in the curriculum")
    session_id = body.get("session_id")
    if session_id is not None:
        session_id = check_str("session_id", session_id)
    return {"learner_id": check_str("learner_id", body["learner_id"]),
            "skill_id": skill_id,
            "correct": check_bool("correct", body["correct"]),
            "hint_count": check_int("hint_count", body.get("hint_count", 0), 0),
            "attempt_count": check_int("attempt_count",
                                       body.get("attempt_count", 1), 1),
            "days_since_last_session": check_number(
                "days_since_last_session",
                body.get("days_since_last_session", 0), 0),
            "session_id": session_id}


def parse_plan_request(body):
    _body(body, ("learner_id", "budget_minutes"), ("learner_id",))
    return {"learner_id": check_str("learner_id", body["learner_id"]),
            "budget_minutes": check_number(
                "budget_minutes", body.get("budget_minutes", 24), 0)}


def parse_allocate_request(body):
    _body(body, ("learner_ids", "total_minutes"),
          ("learner_ids", "total_minutes"))
    ids = body["learner_ids"]
    if type(ids) is not list:
        raise RequestContractError(
            f"learner_ids must be a list of learner ids, got {ids!r}")
    ids = [check_str("learner_ids entry", lid) for lid in ids]
    duplicates = sorted({lid for lid in ids if ids.count(lid) > 1})
    if duplicates:
        raise RequestContractError(
            f"learner_ids contains duplicate id(s): {', '.join(duplicates)}")
    return {"learner_ids": ids,
            "total_minutes": check_number("total_minutes",
                                          body["total_minutes"], 0)}
