"""HTTP API + Arabic RTL teacher console (standard library only).

Endpoints (JSON, token auth when tokens exist):
  GET  /                  Arabic console
  GET  /api/health        liveness + store stats
  GET  /api/curriculum    skill graph
  GET  /api/learners      list learners
  POST /api/learners      {id, name, class_name}
  POST /api/events        {learner_id, skill_id, correct, hint_count,
                           days_since_last_session, session_id} (gap applied
                           once per session_id; see mastery.begin_session)
  POST /api/plan          {learner_id, budget_minutes} -> RUJOO session plan
  POST /api/allocate      {learner_ids, total_minutes} -> shared-device split
  GET  /api/sheet/<id>    printable Arabic teacher sheet (text)
Binds localhost by default; put it behind your own proxy for a LAN.
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from .curriculum import default_curriculum
from .mastery import LearnerState, SkillState, predict_correct
from .report import learner_sheet
from .request import (MAX_BODY_BYTES, MAX_ID_CHARS, MAX_LEARNER_SKILLS,
                      RequestContractError, check_count, check_str,
                      loads_json_strict, parse_allocate_request,
                      parse_event_request, parse_learner_request,
                      parse_plan_request, short_repr)
from .rujoo import Rujoo
from .store import Store


def state_to_learner(learner_id, state):
    learner = LearnerState(learner_id)
    if state:
        # Resource envelope (0.9.0): a stored state with unbounded
        # skill entries was rebuilt on every request for the learner.
        if type(state) is not dict:
            raise RequestContractError("learner state must be a JSON object")
        for section in ("skills", "interactions_since"):
            entries = state.get(section, {})
            if type(entries) is not dict:
                raise RequestContractError(
                    f"learner state {section} must be a JSON object")
            check_count(f"learner state {section}", len(entries),
                        MAX_LEARNER_SKILLS)
        learner.total_attempts = state.get("total_attempts", 0)
        learner.total_correct = state.get("total_correct", 0)
        learner.interactions_since = state.get("interactions_since", {})
        learner.last_session_id = state.get("last_session_id")
        learner.last_gap_days = state.get("last_gap_days")
        for sid, sdata in state.get("skills", {}).items():
            learner.skills[sid] = SkillState.from_dict(sdata)
    return learner


def learner_to_state(learner):
    return {"total_attempts": learner.total_attempts,
            "total_correct": learner.total_correct,
            "interactions_since": learner.interactions_since,
            "last_session_id": learner.last_session_id,
            "last_gap_days": learner.last_gap_days,
            "skills": {sid: st.to_dict() for sid, st in learner.skills.items()}}


CONSOLE_HTML = """<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>رجوع — خطة الاستدراك بعد الانقطاع</title>
<style>body{font-family:sans-serif;margin:2rem;background:#faf7f0;color:#222}
h1{color:#7a4a12}.card{background:#fff;border:1px solid #e3d9c8;border-radius:12px;
padding:1rem;margin:1rem 0}button{background:#7a4a12;color:#fff;border:0;
padding:.5rem 1rem;border-radius:8px;cursor:pointer}pre{white-space:pre-wrap}</style>
</head><body>
<h1>رجوع — الاستدراك بعد الانقطاع</h1>
<p>جلسة قصيرة على جهاز مشترك، وموعد الجلسة القادمة غير معروف:
رجوع يختار ما يبقى ويفتح الطريق، لا ما يبدو مكتملًا في السجل.</p>
<div class="card"><h2>حالة النظام</h2><pre id="health">…</pre></div>
<div class="card"><h2>المتعلمون</h2><pre id="learners">…</pre></div>
<script>
fetch('/api/health').then(r=>r.json()).then(d=>{
 document.getElementById('health').textContent=JSON.stringify(d,null,2)});
fetch('/api/learners').then(r=>r.json()).then(d=>{
 document.getElementById('learners').textContent=
  d.learners.map(l=>l.id+' — '+(l.name||'')+' '+(l.class_name||'')).join('\\n')||'لا متعلمين بعد'});
</script></body></html>"""


def make_handler(store, curriculum):
    planner = Rujoo(curriculum)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep console quiet; audit is in store
            pass

        def _send(self, code, body, content_type="application/json"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False))

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise RequestContractError("invalid Content-Length") from None
            if length < 0:
                raise RequestContractError("invalid Content-Length")
            if length > MAX_BODY_BYTES:
                # Resource envelope (0.9.0): before, the declared
                # length was read whole -- a 5 MB learner name was
                # accepted and stored verbatim (HTTP 201). Refuse by
                # name before reading a byte of the body.
                raise RequestContractError(
                    f"request body Content-Length {length} exceeds "
                    f"the {MAX_BODY_BYTES}-byte resource envelope")
            if not length:
                return {}
            # Strict (0.8.0): duplicate keys / NaN constants refused
            # by name (400) instead of silently last-wins.
            return loads_json_strict(
                self.rfile.read(length).decode("utf-8"))

        def _role(self):
            token = self.headers.get("Authorization", "").replace("Bearer ", "")
            return store.role_for_token(token)

        def _require(self, roles):
            # Open only until the first token exists (first-run setup);
            # after that every write needs a token with a fitting role.
            has_tokens = store.conn.execute(
                "SELECT COUNT(*) AS n FROM tokens").fetchone()["n"] > 0
            if not has_tokens:
                return True
            return self._role() in roles

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self._send(200, CONSOLE_HTML, "text/html")
            if path == "/api/health":
                return self._json(200, {"status": "ok", **store.stats()})
            if path == "/api/curriculum":
                return self._json(200, curriculum.to_dict())
            if path == "/api/learners":
                return self._json(200, {"learners": store.list_learners()})
            if path.startswith("/api/sheet/"):
                learner_id = unquote(path.split("/", 3)[3])
                try:
                    check_str("learner_id", learner_id,
                              max_length=MAX_ID_CHARS)
                except RequestContractError as exc:
                    return self._json(400, {"error": str(exc)})
                if not store.has_learner(learner_id):
                    return self._json(404, {"error":
                        f"unknown learner_id {short_repr(learner_id)}"})
                try:
                    learner = state_to_learner(
                        learner_id, store.load_state(learner_id))
                    plan = planner.plan(learner, budget_minutes=24)
                except RequestContractError as exc:
                    return self._json(400, {"error": str(exc)})
                return self._send(200, learner_sheet(curriculum, learner, plan),
                                  "text/plain")
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/api/learners", "/api/events", "/api/plan",
                            "/api/allocate"):
                return self._json(404, {"error": "not found"})
            # Every write needs the same token check; before 0.4.0 plan
            # and allocate skipped it (and plan writes a plan row).
            if not self._require(("teacher", "coordinator", "admin")):
                return self._json(403, {"error": "token with teacher role required"})
            try:
                body = self._body()
                if path == "/api/learners":
                    req = parse_learner_request(body)
                    store.add_learner(req["id"], req["name"], req["class_name"])
                    return self._json(201, {"id": req["id"]})
                if path == "/api/events":
                    req = parse_event_request(body, curriculum.skills)
                    if not store.has_learner(req["learner_id"]):
                        return self._json(404, {"error":
                            f"unknown learner_id {short_repr(req['learner_id'])}"})
                    learner = state_to_learner(
                        req["learner_id"], store.load_state(req["learner_id"]))
                    learner.record(req["skill_id"], req["correct"],
                                   req["hint_count"], req["attempt_count"],
                                   req["days_since_last_session"],
                                   session_id=req["session_id"])
                    store.record_event(req["learner_id"], req["skill_id"],
                                       req["correct"], req["hint_count"],
                                       req["attempt_count"])
                    store.save_state(req["learner_id"],
                                     learner_to_state(learner))
                    return self._json(200, {
                        "mastery": round(
                            learner.skills[req["skill_id"]].mastery, 3),
                        "predicted_next": round(
                            predict_correct(learner, req["skill_id"]), 3)})
                if path == "/api/plan":
                    req = parse_plan_request(body)
                    if not store.has_learner(req["learner_id"]):
                        return self._json(404, {"error":
                            f"unknown learner_id {short_repr(req['learner_id'])}"})
                    learner = state_to_learner(
                        req["learner_id"], store.load_state(req["learner_id"]))
                    plan = planner.plan(learner,
                                        budget_minutes=req["budget_minutes"])
                    store.save_plan(req["learner_id"], plan.to_dict())
                    return self._json(200, plan.to_dict())
                req = parse_allocate_request(body)
                unknown = [lid for lid in req["learner_ids"]
                           if not store.has_learner(lid)]
                if unknown:
                    return self._json(404, {"error":
                        f"unknown learner_id {short_repr(unknown[0])}"})
                learners = [state_to_learner(lid, store.load_state(lid))
                            for lid in req["learner_ids"]]
                plans = planner.allocate_class(
                    learners, total_minutes=req["total_minutes"])
                return self._json(200, {lid: p.to_dict()
                                        for lid, p in plans.items()})
            except RequestContractError as exc:
                return self._json(400, {"error": str(exc)})
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "invalid JSON body"})

    return Handler


def serve(host="127.0.0.1", port=8765, db_path="rujoo.db", curriculum=None):
    store = Store(db_path)
    curriculum = curriculum or default_curriculum()
    server = ThreadingHTTPServer((host, port), make_handler(store, curriculum))
    print(f"Rujoo Learn console: http://{host}:{port}/  (db: {db_path})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
    return server
