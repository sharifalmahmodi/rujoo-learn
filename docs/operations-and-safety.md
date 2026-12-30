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

## Resource envelope (0.9.0)
Named caps (`MAX_*` in `src/rujoo/request.py`) bound every magnitude,
count and length that could amplify a small input, refused by field
name before the allocation they bound (HTTP 400, CLI exit 3, SDK/client
pre-checks, worker named failure before any write):

| Cap | Value | Cap | Value |
|---|---|---|---|
| HTTP body | 1 MB | Session budget | 1,440 min |
| Allocation | 500 learners, 10,080 min | Session plan | 64 items |
| Horizon points | 64 (days <= 3,650) | Curriculum | 2,000 skills, 64 prereqs/skill |
| Ids / names | 128 / 256 chars | Hint/attempt per response | 10,000 |
| Absence gap | 36,500 days | Learner state skills | 2,000 |
| Pack | 5,000 learners, 100k events/learner, 500k total, 128 MB file | State/plan serialised | 1 MB each |
| Worker sweep | 2,000 learners | Simulator | 2,000 learners, 3,650 days, 64 seeds |
| CLI benchmark | 500 learners | Gate scenario file | 1 MB |
| Model artifact | 16 MB, 10,000 entries/section | Explicit store limits | events 100k, audit 10k |

Declared breaking changes: past-cap inputs refuse by name; plans cap
at 64 items; skill minutes in [0.05, 480]; oversized pack export and
worker sweeps refuse (batch by `learner_ids` / split the store)
instead of truncating or partially running. Residuals: combined
maxima still multiply (~12 s worst measured plan at combined caps);
there is no HTTP rate limit, so a token holder can repeat bounded
requests — put the LAN proxy's rate limit in front if that matters;
chunked transfer encoding is not read; database totals grow in
proportion to data actually written. Measured in
`docs/resource-envelope.json`.
