# Operations and safety

## Child-data rules (non-negotiable)
- Learner records live in one SQLite file on the site's own machine.
  Nothing phones home; there is no telemetry.
- No child accounts or passwords. Teachers/coordinators hold role tokens
  (teacher / coordinator / admin), stored only as SHA-256 hashes.
- Offline packs are integrity-sealed (SHA-256) but **not encrypted**:
  treat a pack file like a paper register — carry it, don't email it.
- Audit log records token creation, learner adds, pack imports, replans.
- Never attach a real database or pack to a GitHub issue.

## Deployment
- Laptop/Pi: `pip install .` then `rujoo serve` (binds 127.0.0.1).
  For a classroom LAN, put it behind your own reverse proxy with TLS;
  the built-in server does not terminate TLS.
- Containers: `docker compose up` (API + nightly worker, named volume).
- First run is open until the first token exists; create one immediately:
  `rujoo token admin --label "coordinator"`.

## Backup, migration, rollback
- Backup = copy `rujoo.db` (and keep one exported pack off-site).
- Schema migrations run automatically and are versioned (`meta` table);
  v1 -> v2 added learner state + event index.
- Rollback: stop the server, restore the previous `rujoo.db` copy and the
  previous package version; plans are regenerable, events are append-only.

## Observability
- `GET /api/health` returns store counts + schema version.
- Worker reports replanned learners and overdue diagnostics each run;
  schedule it nightly (Compose service or cron `rujoo worker --once`).
- Load numbers are in docs/benchmarks.md.

## Threat model (summary)
Assets: learner records, teacher tokens. Adversaries: curious insiders,
lost USB packs, LAN snooping. Mitigations: hashed tokens, role checks on
writes, localhost default, checksum-verified packs, audit trail.
Residual risks, stated plainly: no encryption at rest (use disk
encryption), no TLS built in, pack confidentiality is physical.
