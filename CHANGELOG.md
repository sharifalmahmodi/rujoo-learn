# Changelog

All notable changes follow semantic versioning. Dates are release dates;
history is never backdated.

## [0.9.0] - 2026-12-30
### Fixed
- Resource envelope: magnitudes, counts and lengths were validated
  for type/sign (0.4.0) but not bounded, so small inputs amplified
  into unbounded allocation/CPU or unnamed crashes. Measured live on
  unmodified 0.8.0 (`scripts/resource_envelope_benchmark.py`, bars
  B1-B5 pre-registered): 20,000 horizon points made one 24-minute
  plan take 11.918 s (200,000 accepted at construction; horizon
  probabilities 1e308+1e308 normalised to all-zero weights;
  unlock_weight=1e308 gave plan value inf); allocate/pack duplicate
  checks were O(n^2) (20,000 ids/learners ~4.9 s each); a reversed
  5,000-skill prerequisite chain crashed `load_curriculum` with
  RecursionError and a 2,000-prerequisite fan-in plan took 5.101 s;
  a 5 MB learner name was accepted over HTTP (201), stored verbatim
  and returned by list_learners (no body cap, unbounded string
  fields); hint_count/attempt_count=10**30 crashed unnamed in
  SQLite, events(limit=-1) silently meant all rows and
  limit=10**30 crashed unnamed; simulator learners/days were
  unbounded (5 x 100,000 days = 201,432 items, 2.787 s; CLI
  benchmark multiplied learners by 27 runs); the worker replanned
  every learner with no cap (500 learners 2.06 s); pack
  state/latest_plan were stored verbatim at any size (100,000-skill
  state, 2.79 MB serialised, reloaded per request); deeply nested
  JSON crashed the strict parser with RecursionError and
  check_number(10**400) with OverflowError. Rejected as
  non-amplifying (measured): budget/total_minutes=1e12 alone
  (0.024 s / 0.026 s, bounded by curriculum/per-learner cap),
  max_new alone, downstream depth, BKT gap. Fix: named `MAX_*` caps
  in `rujoo.request` refused by field name before the allocation
  they bound at every door (SDK exceptions, HTTP 400, CLI exit 3,
  client pre-checks, worker named job failure before any write),
  bounded refusal messages (inputs are not echoed back), O(n)
  duplicate checks, iterative acyclic/topo walks, and exact
  memoisation (downstream weights, topological order/index, per-plan
  score cache keyed by planned prerequisites) with identical
  outputs. Boundaries accepted and measured: 64 horizons, 1440
  budget, 500-learner allocation at 10080 minutes in 0.459 s,
  2000-skill curricula, 2000-learner worker sweep in 2.539 s,
  5000-learner / 100,000-event pack validation, simulator 2000
  learners and 3650 days separately. Controls byte-identical to
  0.8.0 (demo plan, 60-minute allocation, small simulator hashes).
  Declared breaking changes: past-cap inputs that 0.8.0 accepted
  now refuse by name; a session plan holds at most 64 items; skill
  minutes must be in [0.05, 480]; pack export past 5000 learners /
  100,000 events per learner refuses instead of building an
  unimportable pack (export in batches by learner_ids); worker
  sweeps past 2000 learners refuse before any write. Residuals:
  combined maxima still multiply (2000-skill wide curriculum +
  1440-minute budget + max_new=2000 plans in ~12 s returning the
  64-item cap); no HTTP rate limit (per-request cost is bounded);
  chunked transfer encoding is not read; store totals and
  list_learners grow in proportion to data actually written.
  `docs/resource-envelope.json`. Headline model/simulator metrics
  unchanged, not re-run. Four regression tests added (51 total).

## [0.8.0] - 2026-12-30
### Fixed
- Duplicate JSON keys (and NaN/Infinity constants) at every text door:
  plain `json.loads` silently kept the last value of a duplicated key,
  so the 0.4.0 request contract never saw the first one. Measured live
  on unmodified 0.7.0 (`scripts/duplicate_key_benchmark.py`, bars
  B1-B5 pre-registered): server 4/4 silent accepts — `correct: false`
  rewritten to `true` and recorded correct=1 (HTTP 200), plan budget
  6 rewritten to 240, learner id `ghost-a` rewritten to `l2` (201),
  allocate total 0 rewritten to 60; gate 3/3 silent PASS (a
  `curriculum` policy hidden behind a duplicate `rujoo`, seed and
  budget mismatches hidden); pack import 3/3 silent (event correct
  0->1, real learner list hidden behind `"learners": []`, bare NaN in
  nested state stored — the checksum seals the parsed dict, so it
  cannot catch this); curriculum 2/2 loaded rewritten (minutes 30->0.5,
  difficulty 0.9->0.1, skill id a->b); model artifact 2/2 loaded
  (duplicate intercept -5->5 predicted 0.986, NaN weight predicted
  NaN). Fix: `loads_json_strict` (duplicate keys at any depth and
  NaN/Infinity constants refused by name) at the HTTP body, gate
  scenario files, pack import, curriculum JSON, SDK responses, and a
  new validating `load_model(path)` (finite intercept/weights/means,
  positive sds; `ModelContractError`). Refusals: HTTP 400 named, CLI
  exit 3, zero writes/imports. Controls unchanged (valid event 200,
  gate identical PASS exit 0, honest pack imports 1 learner
  correct=1, shipped-model prediction 0.4965434949126534 identical).
  `docs/duplicate-key.json`. Declared: identical-value duplicates are
  refused too; dict-API callers bypass text parsing by construction; a
  missing/unparseable shipped `model.json` still falls back to the
  declared heuristic, but a duplicate-key/NaN artifact is refused by
  name. Headline model/simulator metrics unchanged, not re-run. Four
  regression tests added (47 total).

## [0.7.0] - 2026-12-29
### Fixed
- Prerequisite closure in the local-swap improvement pass: a swap could
  remove a foundation skill and keep its dependents, because trial-plan
  value counted blocked skills at full value. Measured live on
  unmodified 0.6.0 over a deterministic grid (150 returning-learner
  states x budgets 12/24/36 = 450 plans): 25 closure violations in 22
  plans (4.89%) — e.g. `area-perimeter` scheduled while its prerequisite
  `angles` had mastery 0.0 and was not in the plan. A plan whose
  prerequisite is neither solid (mastery >= 0.55) nor scheduled earlier
  is now invalid (`_plan_value` returns -inf), so swaps that orphan
  dependents are rejected, and final items are rescored in plan order
  (reported value/predicted success now describe the returned plan; a
  blocked item would be dropped with its dependents instead of reaching
  a teacher). Fixed: 0 violations in 450 plans, allocate door 0,
  budget/max_new violations 0, mean total plan value 4.2756 vs legacy
  4.278 (99.94% retention — the small drop is honest: legacy counted
  blocked skills at full value), same mean minutes 23.79.
  `docs/prerequisite-closure.json`
  (`scripts/prerequisite_closure_benchmark.py`). Declared change: plans
  that previously contained orphaned skills now differ (foundation kept
  or dependent dropped); closure is checked against the planner's own
  0.55 threshold, which this fix does not validate pedagogically.
  Headline model/simulator metrics unchanged, not re-run. Three
  regression tests added (43 total).

## [0.6.0] - 2026-12-27
### Added
- CI learning-equity gate: `rujoo gate --baseline --candidate
  [--max-retained-drop-pct 2] [--max-worst-quartile-drop-pp 2]
  [--max-mastered-drop-pct 5] [--max-wasted-increase-pp 2]
  [--format text|json]` runs baseline/candidate policies on the same
  disclosed-simulator cohort (seed/learners/days/budget must match,
  strict scenario parsing, refusal by name exit 3) and exits 1 naming
  violations. Composite GitHub Action (`action.yml`, not Marketplace-
  listed) plus `examples/ci-gate/` fixtures; CI runs the shipped action
  on the passing fixture and asserts the curriculum-order regressed
  fixture exits 1 (retained -20.99%, worst quartile -2.44pp, mastered
  -40.65% on seed 7 / 24 learners). Legacy measured live on 0.5.0:
  `rujoo gate` invalid choice exit 2, no action.yml, benchmark exit 0
  for every policy. `docs/ci-gate.json`
  (`scripts/ci_gate_benchmark.py`). Policy gate over the disclosed
  simulator, not classroom outcomes. Headline metrics unchanged, not
  re-run. Two regression tests added (40 total).

## [0.5.0] - 2026-12-26
### Fixed
- Offline pack integrity: export carries all events (the store's
  default 1,000-row page silently truncated a 1,500-event learner to
  1,000); import validates the whole pack by field name before any
  mutation and writes atomically in one transaction (an invalid second
  learner previously left the first learner + 1,000 events imported);
  re-importing the same pack is idempotent (events 2,000 -> 1,500 after
  double import, plans 2 -> 1) via count-aware event identity including
  the original `created_at`, which is now preserved instead of dropped;
  unknown learner ids in export are refused by name instead of silently
  producing an empty pack. Legacy measured live on unmodified 0.4.0;
  `docs/pack-integrity.json` (`scripts/pack_integrity_benchmark.py`).
  Events in hand-made packs without `created_at` cannot be deduplicated
  and are imported as new (declared). Headline metrics unchanged, not
  re-run. Three regression tests added (38 total).

## [0.4.0] - 2026-12-25
### Fixed
- Strict request contract at every door (`src/rujoo/request.py`, shared
  by API/CLI/SDK/planner/curriculum JSON/store): no coercions
  (`correct: "false"`/`1`, fractional or string counts, string/NaN/bool
  budgets refused), no unknown/typo keys (`budget_minute: 6` no longer
  plans at the 24-minute default), missing fields refused by name
  instead of unnamed KeyError crashes, unknown learner_id refused
  (HTTP 404; CLI exit 3) instead of phantom state with orphan
  event/plan rows, unknown skill_id refused, duplicate allocate
  learner_ids refused instead of collapsing in dicts (30 of 60 device
  minutes returned before), negative hint_count refused (evidence > 1
  inflated mastery 0.71 vs 0.4475), planner horizons/weights/eta/
  max_new and curriculum minutes/difficulty/importance validated
  finite and in range, duplicate curriculum skill ids refused instead
  of last-wins overwrite. `/api/plan` and `/api/allocate` now get the
  same token check as the other writes. SDK `record_event` gains
  `attempt_count`, `days_since_last_session` and `session_id`.
  Measured on a 40-case invalid-input grid (legacy 0.3.0 reproduced
  in-script and labelled, verified against live probes): legacy
  silently accepted 36, unnamed crashes 4, refused by name 0; fixed
  refuses 40/40 by name. Preregistered NaN-budget bar (>72-minute plan)
  did not trip — the NaN demo plan is 30 minutes, bounded by
  max_new/prerequisite caps while the budget bound nothing — printed
  in `docs/request-contract.json`
  (`scripts/request_contract_benchmark.py`). Clean controls
  byte-identical to 0.3.0; headline model/simulator metrics unchanged
  and not re-run. Six regression tests added (35 total).

## [0.3.0] - 2026-12-24
### Fixed
- Session-scoped absence ageing: `days_since_last_session` is now applied
  once per session to ALL skills (`LearnerState.begin_session`, optional
  `session_id` on `record()` and `POST /api/events`, persisted in learner
  state). Before, it was added to every other skill on every response, so
  reporting a 42-day absence on each of 12 responses aged untouched skills
  504 days (retrievability 0.152 vs correct 0.682) and the practised
  skill's spacing bonus used gap 0 (factor 1.6 vs 3.0). Exposure on real
  ASSISTments 2009-2010 (assignment as session proxy): response-weighted
  mean multiplier 16.39, 50.1% of responses in assignments of 10+; the
  pre-registered median>=5 bar did not trip (median 3) and is printed in
  `docs/session-gap.json` (`scripts/session_gap_benchmark.py`). Negative
  or non-finite gaps are refused (API 400). Five regression tests added
  (29 total).

## [0.2.0] - 2026-12-23
### Fixed
- Shared-device equity weight: "behind" is now 1 minus importance-weighted
  retained mastery (mastery x retrievability) over all curriculum skills,
  missing skill = 0. The 0.1.0 touched-skills raw-mastery average made
  narrow-progress and long-absent learners look ahead and starved them of
  device minutes. Paired simulator cohorts: worst-quartile retained
  0.1741 vs 0.1673, mean 0.2203 vs 0.2196, bottom-half minutes share
  62.5% vs 59.5% (`scripts/equity_benchmark.py`,
  `docs/equity-allocation.json`). Two regression tests added (24 total).

## [0.1.0] - 2026-12-20
### Added
- RUJOO algorithm (return-uncertainty session scheduling) with prerequisite
  closure, diagnostic probes after long absence, frustration penalty and a
  local-swap improvement pass.
- Adapted-PFA mastery model fitted on ASSISTments 2009-2010 (grouped learner
  split) with plain BKT kept as the reference baseline.
- Arabic RTL teacher console, JSON API with role tokens, printable Arabic
  teacher sheets, shared-device class allocation.
- Offline packs with SHA-256 checksum for USB/SD transfer between sites.
- Nightly worker (replan + overdue diagnostic sweep), Python SDK, CLI,
  Docker Compose self-hosting, disclosed policy simulator.
