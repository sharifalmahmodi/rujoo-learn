"""Python SDK for a running Rujoo Learn server."""
from __future__ import annotations

import json
import urllib.request

from .request import loads_json_strict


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
            return loads_json_strict(resp.read().decode("utf-8"))

    def health(self):
        return self._call("GET", "/api/health")

    def add_learner(self, learner_id, name="", class_name=""):
        return self._call("POST", "/api/learners",
                          {"id": learner_id, "name": name, "class_name": class_name})

    def record_event(self, learner_id, skill_id, correct, hint_count=0,
                     attempt_count=1, days_since_last_session=0.0,
                     session_id=None):
        # Before 0.4.0 the SDK could not send attempt_count, the return
        # absence, or session_id at all, so SDK clients could not report
        # the gap the session-scoped ageing fix is built around.
        body = {"learner_id": learner_id, "skill_id": skill_id,
                "correct": correct, "hint_count": hint_count,
                "attempt_count": attempt_count,
                "days_since_last_session": days_since_last_session}
        if session_id is not None:
            body["session_id"] = session_id
        return self._call("POST", "/api/events", body)

    def plan(self, learner_id, budget_minutes=24):
        return self._call("POST", "/api/plan",
                          {"learner_id": learner_id, "budget_minutes": budget_minutes})

    def allocate(self, learner_ids, total_minutes):
        return self._call("POST", "/api/allocate",
                          {"learner_ids": learner_ids, "total_minutes": total_minutes})
