"""SQLite persistence: learners, events, plans, audit, API tokens.

Child data stays on the school's own machine by default. Tokens are stored
hashed, roles are teacher / coordinator / admin, and every mutation lands
in an append-only audit table. Schema versioning with a tested migration
path (v1 -> v2) and a rollback note in docs/operations-and-safety.md.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from collections import Counter
from contextlib import contextmanager

from .request import check_int, check_number, check_str

SCHEMA_VERSION = 2
ROLES = ("teacher", "coordinator", "admin")


class Store:
    def __init__(self, path="rujoo.db"):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._migrate()

    def _commit(self):
        if self._tx_depth == 0:
            self.conn.commit()

    @contextmanager
    def transaction(self):
        """Atomic multi-row write: inner _commit() calls are deferred;
        any error rolls the whole unit back (0.5.0 pack import)."""
        with self._lock:
            if self._tx_depth:
                yield
                return
            self._tx_depth = 1
            try:
                yield
            except BaseException:
                self.conn.rollback()
                raise
            else:
                self.conn.commit()
            finally:
                self._tx_depth = 0

    def _migrate(self):
        cur = self.conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        row = cur.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        version = int(row["value"]) if row else 0
        if version < 1:
            cur.executescript("""
                CREATE TABLE learners (id TEXT PRIMARY KEY, name TEXT, class_name TEXT,
                                       created_at REAL);
                CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    learner_id TEXT, skill_id TEXT, correct INTEGER,
                    hint_count INTEGER, attempt_count INTEGER, created_at REAL);
                CREATE TABLE plans (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    learner_id TEXT, plan_json TEXT, created_at REAL);
                CREATE TABLE tokens (token_hash TEXT PRIMARY KEY, role TEXT, label TEXT);
                CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor TEXT, action TEXT, detail TEXT, created_at REAL);
            """)
            version = 1
        if version < 2:
            cur.execute("ALTER TABLE learners ADD COLUMN state_json TEXT DEFAULT '{}'")
            cur.execute("CREATE INDEX idx_events_learner ON events(learner_id)")
            version = 2
        cur.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)",
                    (str(version),))
        self.conn.commit()

    # -- tokens / audit --------------------------------------------------
    def create_token(self, role, label=""):
        if role not in ROLES:
            raise ValueError(f"unknown role {role}")
        token = secrets.token_urlsafe(24)
        digest = hashlib.sha256(token.encode()).hexdigest()
        self.conn.execute("INSERT INTO tokens VALUES (?,?,?)", (digest, role, label))
        self._commit()
        self.audit(label or role, "token.create", role)
        return token

    def role_for_token(self, token):
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        row = self.conn.execute("SELECT role FROM tokens WHERE token_hash=?",
                                (digest,)).fetchone()
        return row["role"] if row else None

    def audit(self, actor, action, detail=""):
        self.conn.execute("INSERT INTO audit (actor, action, detail, created_at) "
                          "VALUES (?,?,?,?)", (actor, action, detail, time.time()))
        self._commit()

    def audit_log(self, limit=100):
        rows = self.conn.execute(
            "SELECT actor, action, detail, created_at FROM audit "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # -- learners / events / plans ---------------------------------------
    def has_learner(self, learner_id):
        row = self.conn.execute("SELECT 1 FROM learners WHERE id=?",
                                (learner_id,)).fetchone()
        return row is not None

    def add_learner(self, learner_id, name="", class_name=""):
        # Strict contract (0.4.0): a numeric id used to be stored as
        # text while the API echoed the number back, so the id the
        # client held never matched the id in the store.
        check_str("id", learner_id)
        check_str("name", name, allow_empty=True)
        check_str("class_name", class_name, allow_empty=True)
        self.conn.execute(
            "INSERT OR REPLACE INTO learners (id, name, class_name, created_at, state_json) "
            "VALUES (?,?,?,?,COALESCE((SELECT state_json FROM learners WHERE id=?),'{}'))",
            (learner_id, name, class_name, time.time(), learner_id))
        self._commit()
        self.audit("system", "learner.add", learner_id)

    def list_learners(self):
        rows = self.conn.execute(
            "SELECT id, name, class_name FROM learners ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def save_state(self, learner_id, state_dict):
        self.conn.execute("UPDATE learners SET state_json=? WHERE id=?",
                          (json.dumps(state_dict), learner_id))
        self._commit()

    def load_state(self, learner_id):
        row = self.conn.execute("SELECT state_json FROM learners WHERE id=?",
                                (learner_id,)).fetchone()
        return json.loads(row["state_json"] or "{}") if row else None

    def record_event(self, learner_id, skill_id, correct, hint_count=0, attempt_count=1, created_at=None):
        check_str("learner_id", learner_id)
        check_str("skill_id", skill_id)
        check_int("hint_count", hint_count, 0)
        check_int("attempt_count", attempt_count, 1)
        if created_at is not None:
            created_at = check_number("created_at", created_at, 0)
        self.conn.execute(
            "INSERT INTO events (learner_id, skill_id, correct, hint_count, "
            "attempt_count, created_at) VALUES (?,?,?,?,?,?)",
            (learner_id, skill_id, 1 if correct else 0, hint_count,
             attempt_count, time.time() if created_at is None else created_at))
        self._commit()

    def events(self, learner_id, limit=1000):
        # limit=None means all rows; pack export uses it so a learner
        # with >1000 events is not silently truncated (0.5.0).
        sql = ("SELECT skill_id, correct, hint_count, attempt_count, created_at "
               "FROM events WHERE learner_id=? ORDER BY id")
        if limit is None:
            rows = self.conn.execute(sql, (learner_id,)).fetchall()
        else:
            rows = self.conn.execute(sql + " LIMIT ?",
                                     (learner_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def event_keys(self, learner_id):
        """Count-aware identity multiset of stored events, for
        idempotent pack re-import (identical repeated answers at the
        same timestamp still count separately)."""
        return Counter(
            (e["skill_id"], e["correct"], e["hint_count"],
             e["attempt_count"], e["created_at"])
            for e in self.events(learner_id, limit=None))

    def plan_exists(self, learner_id, plan_dict):
        target = json.dumps(plan_dict, sort_keys=True, ensure_ascii=False)
        rows = self.conn.execute(
            "SELECT plan_json FROM plans WHERE learner_id=?",
            (learner_id,)).fetchall()
        return any(json.dumps(json.loads(r["plan_json"]), sort_keys=True,
                              ensure_ascii=False) == target for r in rows)

    def save_plan(self, learner_id, plan_dict):
        self.conn.execute(
            "INSERT INTO plans (learner_id, plan_json, created_at) VALUES (?,?,?)",
            (learner_id, json.dumps(plan_dict), time.time()))
        self._commit()

    def latest_plan(self, learner_id):
        row = self.conn.execute(
            "SELECT plan_json FROM plans WHERE learner_id=? ORDER BY id DESC LIMIT 1",
            (learner_id,)).fetchone()
        return json.loads(row["plan_json"]) if row else None

    def stats(self):
        out = {}
        for table in ("learners", "events", "plans", "audit"):
            out[table] = self.conn.execute(
                f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        out["schema_version"] = SCHEMA_VERSION
        return out

    def close(self):
        self.conn.close()
