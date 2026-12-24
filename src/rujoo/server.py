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
from urllib.parse import urlparse

from .curriculum import default_curriculum
from .mastery import LearnerState, SkillState, predict_correct
from .report import learner_sheet
from .rujoo import Rujoo
from .store import Store


def state_to_learner(learner_id, state):
    learner = LearnerState(learner_id)
    if state:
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
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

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
                learner_id = path.split("/", 3)[3]
                learner = state_to_learner(learner_id, store.load_state(learner_id))
                plan = planner.plan(learner, budget_minutes=24)
                return self._send(200, learner_sheet(curriculum, learner, plan),
                                  "text/plain")
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._body()
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "invalid JSON body"})
            if path == "/api/learners":
                if not self._require(("teacher", "coordinator", "admin")):
                    return self._json(403, {"error": "token with teacher role required"})
                store.add_learner(body["id"], body.get("name", ""),
                                  body.get("class_name", ""))
                return self._json(201, {"id": body["id"]})
            if path == "/api/events":
                if not self._require(("teacher", "coordinator", "admin")):
                    return self._json(403, {"error": "token with teacher role required"})
                learner = state_to_learner(body["learner_id"],
                                           store.load_state(body["learner_id"]))
                try:
                    learner.record(body["skill_id"], bool(body["correct"]),
                                   int(body.get("hint_count", 0)),
                                   int(body.get("attempt_count", 1)),
                                   float(body.get("days_since_last_session", 0)),
                                   session_id=body.get("session_id"))
                except ValueError as exc:
                    return self._json(400, {"error": str(exc)})
                store.record_event(body["learner_id"], body["skill_id"],
                                   bool(body["correct"]),
                                   int(body.get("hint_count", 0)),
                                   int(body.get("attempt_count", 1)))
                store.save_state(body["learner_id"], learner_to_state(learner))
                return self._json(200, {
                    "mastery": round(learner.skills[body["skill_id"]].mastery, 3),
                    "predicted_next": round(
                        predict_correct(learner, body["skill_id"]), 3)})
            if path == "/api/plan":
                learner = state_to_learner(body["learner_id"],
                                           store.load_state(body["learner_id"]))
                plan = planner.plan(learner,
                                    budget_minutes=float(body.get("budget_minutes", 24)))
                store.save_plan(body["learner_id"], plan.to_dict())
                return self._json(200, plan.to_dict())
            if path == "/api/allocate":
                learners = [state_to_learner(lid, store.load_state(lid))
                            for lid in body["learner_ids"]]
                plans = planner.allocate_class(
                    learners, total_minutes=float(body["total_minutes"]))
                return self._json(200, {lid: p.to_dict() for lid, p in plans.items()})
            return self._json(404, {"error": "not found"})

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
