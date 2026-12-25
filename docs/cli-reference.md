# CLI and API reference

## CLI
```
rujoo demo                          # return-after-interruption example plan + sheet
rujoo plan <learner> [--minutes 24] [--db rujoo.db]
rujoo sheet <learner>               # printable Arabic teacher sheet
rujoo serve [--host 127.0.0.1] [--port 8765] [--db rujoo.db]
rujoo worker --once [--db rujoo.db]  # nightly replan + overdue sweep
rujoo pack export|import <file> [--db rujoo.db]
rujoo token teacher|coordinator|admin [--label NAME]
rujoo benchmark [--learners 40]     # disclosed simulator
```

## HTTP API (JSON; `Authorization: Bearer <token>` once tokens exist)
| Method | Path | Body / result |
|---|---|---|
| GET | `/` | Arabic RTL console |
| GET | `/api/health` | status + store counts |
| GET | `/api/curriculum` | skill graph |
| GET | `/api/learners` | learner list |
| POST | `/api/learners` | `{id, name, class_name}` |
| POST | `/api/events` | `{learner_id, skill_id, correct, hint_count, attempt_count, days_since_last_session, session_id}` -> mastery + predicted next |
| POST | `/api/plan` | `{learner_id, budget_minutes}` -> RUJOO session plan |
| POST | `/api/allocate` | `{learner_ids, total_minutes}` -> per-learner plans |
| GET | `/api/sheet/<id>` | Arabic teacher sheet (text) |

## Python SDK
```python
from rujoo.client import RujooClient
client = RujooClient("http://127.0.0.1:8765", token="...")
client.add_learner("l1", "ليلى", "الصف الخامس")
client.record_event("l1", "multiplication", True,
                    days_since_last_session=42.0, session_id="return-1")
plan = client.plan("l1", budget_minutes=24)
```

## Request contract (0.4.0)

All doors validate strictly and refuse by field name (HTTP 400, unknown
learner 404, CLI exit 3): no coercions (`correct` must be a JSON
boolean, counts whole numbers, minutes finite numbers), no unknown or
typo'd keys, `skill_id` must exist in the curriculum, `learner_id`
must have been added first, and `learner_ids` must not contain
duplicates. Legal edges stay legal: `budget_minutes: 0` and
`total_minutes: 0` return empty plans, `hint_count: 0` and
`days_since_last_session: 0` are ordinary values. All POST writes
(including plan/allocate) require a teacher-role token once tokens
exist. Measured before/after: `docs/request-contract.json`.
