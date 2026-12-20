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
| POST | `/api/events` | `{learner_id, skill_id, correct, hint_count}` -> mastery + predicted next |
| POST | `/api/plan` | `{learner_id, budget_minutes}` -> RUJOO session plan |
| POST | `/api/allocate` | `{learner_ids, total_minutes}` -> per-learner plans |
| GET | `/api/sheet/<id>` | Arabic teacher sheet (text) |

## Python SDK
```python
from rujoo.client import RujooClient
client = RujooClient("http://127.0.0.1:8765", token="...")
client.add_learner("l1", "ليلى", "الصف الخامس")
client.record_event("l1", "multiplication", True)
plan = client.plan("l1", budget_minutes=24)
```
