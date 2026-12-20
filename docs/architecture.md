# Architecture

```
teacher / coordinator
        |
  Arabic RTL console ---- JSON API (role tokens) ---- Python SDK / CLI
        |                        |
        +----------- Store (SQLite, audit log, hashed tokens)
        |                        |
  Worker (nightly replan,   RUJOO planner ---- Curriculum graph (DAG)
   overdue sweep)                |                  |
        |                   Mastery model      Offline packs
  Morning teacher sheet     (adapted PFA)      (SHA-256 sealed JSON)
```

Layers, each independently testable:
- `curriculum.py` — skill DAG, validation, downstream weights. Bundled
  grades 4-9 mathematics spine in Arabic/English; replaceable by JSON.
- `mastery.py` — learner/skill state, adapted-PFA prediction, BKT reference.
- `rujoo.py` — the original scheduler + shared-device class allocation.
- `store.py` — SQLite persistence, schema migrations, hashed role tokens,
  append-only audit.
- `server.py` — stdlib HTTP API + Arabic console; localhost by default.
- `worker.py` — nightly aging, replan, overdue-diagnostic sweep.
- `packs.py` — offline export/import with checksum verification.
- `report.py` — printable Arabic teacher sheet + class summary.
- `client.py` / `cli.py` — SDK and command line.
- `simulator.py` — disclosed policy benchmark (not used in production paths).

Zero runtime dependencies: a school laptop, a Raspberry Pi in a learning
hub, or one shared Android-hosted server can run the whole system offline.
Docker Compose is provided for sites that prefer containers; the worker
runs as a second service sharing the data volume.

Scaling notes: planning is O(P*S*|H|) per learner (36 skills bundled);
the store is single-writer SQLite, right-sized for a school/hub, and the
pack format is the federation mechanism between sites — deliberately not a
cloud sync of child data.
