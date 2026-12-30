"""Python SDK for a running Rujoo Learn server."""
from __future__ import annotations

import json
import urllib.request

from .request import (MAX_ATTEMPT_COUNT, MAX_GAP_DAYS, MAX_HINT_COUNT,
                      MAX_ID_CHARS, MAX_LEARNERS_PER_ALLOCATION,
                      MAX_RESPONSE_BYTES,
                      MAX_SESSION_ID_CHARS, RequestContractError, check_bool,
                      check_int, check_number, check_str, loads_json_strict,
                      parse_allocate_request, parse_learner_request,
                      parse_plan_request)


class RujooClient:
    def __init__(self, base_url="http://127.0.0.1:8765", token=None):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def _call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=30) as resp:
            # Resource envelope (0.9.0): read at most cap+1 bytes; an
            # unbounded response was read whole before.
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RequestContractError(
                    f"response body exceeds the {MAX_RESPONSE_BYTES}-byte "
                    f"resource envelope")
            return loads_json_strict(raw.decode("utf-8"))

    # Client pre-checks (0.9.0): the same envelope the server enforces,
    # refused by field name before anything is sent.
    def health(self):
        return self._call("GET", "/api/health")

    def add_learner(self, learner_id, name="", class_name=""):
        body = parse_learner_request(
            {"id": learner_id, "name": name, "class_name": class_name})
        return self._call("POST", "/api/learners", body)

    def record_event(self, learner_id, skill_id, correct, hint_count=0,
                     attempt_count=1, days_since_last_session=0.0,
                     session_id=None):
        # Before 0.4.0 the SDK could not send attempt_count, the return
        # absence, or session_id at all, so SDK clients could not report
        # the gap the session-scoped ageing fix is built around.
        body = {"learner_id": check_str("learner_id", learner_id,
                                        max_length=MAX_ID_CHARS),
                "skill_id": check_str("skill_id", skill_id,
                                      max_length=MAX_ID_CHARS),
                "correct": check_bool("correct", correct),
                "hint_count": check_int("hint_count", hint_count, 0,
                                        MAX_HINT_COUNT),
                "attempt_count": check_int("attempt_count", attempt_count,
                                           1, MAX_ATTEMPT_COUNT),
                "days_since_last_session": check_number(
                    "days_since_last_session", days_since_last_session,
                    0, MAX_GAP_DAYS)}
        if session_id is not None:
            body["session_id"] = check_str(
                "session_id", session_id, max_length=MAX_SESSION_ID_CHARS)
        return self._call("POST", "/api/events", body)

    def plan(self, learner_id, budget_minutes=24):
        body = parse_plan_request({"learner_id": learner_id,
                                   "budget_minutes": budget_minutes})
        return self._call("POST", "/api/plan", body)

    def allocate(self, learner_ids, total_minutes):
        # Materialise with the cap applied during iteration, so a
        # huge generator is refused by name, not drained (0.9.0).
        bounded = []
        for lid in learner_ids:
            if len(bounded) >= MAX_LEARNERS_PER_ALLOCATION:
                raise RequestContractError(
                    f"learner_ids has more than "
                    f"{MAX_LEARNERS_PER_ALLOCATION} entries, exceeding "
                    f"the {MAX_LEARNERS_PER_ALLOCATION} resource envelope")
            bounded.append(lid)
        body = parse_allocate_request(
            {"learner_ids": bounded, "total_minutes": total_minutes})
        return self._call("POST", "/api/allocate", body)
