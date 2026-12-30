# Rujoo Learn — رجوع

**Catch-up learning after interrupted schooling.** At least 30 million
children are out of school in MENA (UNICEF). When one returns after weeks
or months, they get one short session on a shared device — and nobody knows
whether the next session is tomorrow or next term. Rujoo decides what that
session should contain.

> **Measured:** mastery model AUC **0.734** vs original PFA 0.691 on
> 59,496 held-out interactions from 283,105 real ASSISTments student
> responses. Scheduler retained mastery **0.295** vs curriculum order
> 0.246 (+19.6%) in a disclosed simulator — simulation, not a classroom
> claim. Every ablation and the unflattering numbers are printed in
> [docs/benchmarks.md](docs/benchmarks.md).

![Session plan](docs/screenshots/01-session-plan.png)
![Benchmark](docs/screenshots/02-benchmark.png)
![Arabic teacher sheet](docs/screenshots/03-arabic-sheet.png)
![Equity allocation before/after](docs/screenshots/04-equity-allocation.png)

![Session-gap ageing before/after](docs/screenshots/05-session-gap.png)

![Request-contract before/after](docs/screenshots/06-request-contract.png)

![Pack-integrity before/after](docs/screenshots/07-pack-integrity.png)

![CI learning-equity gate](docs/screenshots/08-ci-gate.png)

![Prerequisite-closure before/after](docs/screenshots/09-prerequisite-closure.png)

![Duplicate-key before/after](docs/screenshots/10-duplicate-key.png)

![Resource-envelope before/after](docs/screenshots/11-resource-envelope.png)

*Screenshots 10–11 are agent-drawn PIL renderings of the real
benchmark-script output (legacy numbers measured live before each
fix), like screenshots 04–09 — renderings of measured output, not
tool screenshots.*

## The algorithm: RUJOO

**RUJOO — Return-Uncertainty Joint Opportunity Optimizer**, an original
algorithm by Sharif Ahmed Mohammed Musaed AL-MAHMODI. FSRS/SM-2 choose a
review *date* assuming you can return tomorrow; knowledge tracing predicts
but allocates nothing; curriculum order ignores forgetting. RUJOO instead
maximises expected retained, prerequisite-unlocking mastery integrated
over a distribution of possible return horizons (1/7/30/90 days), subject
to the session minutes you actually have, a cap on brand-new skills, and
prerequisite closure — plus diagnostic probes after long absence, a
frustration penalty, and equity-weighted sharing of one device across a
class. Full formulation, complexity and defence: [docs/algorithms.md](docs/algorithms.md).

Algorithm provenance, honestly: PFA (Pavlik et al.) **adapted** with
learner history, skill difficulty, hint dependence and interruption gap
(0.691 -> 0.734 AUC before/after); BKT (Corbett & Anderson) kept as
reference; FSRS-family power-law forgetting used as the decay curve;
RUJOO itself is from scratch for the uncertain-return constraint
combination. No first-in-the-world claim: the gap is documented against
Kolibri, Khan Academy, Anki/FSRS and knowledge-tracing literature in
[docs/prior-art-and-market.md](docs/prior-art-and-market.md).

## Quick start

```bash
pip install .
rujoo demo                 # a learner returns after six weeks: plan + Arabic sheet
rujoo serve                # Arabic console + API on http://127.0.0.1:8765
rujoo token admin --label coordinator
docker compose up          # or self-host with the nightly worker
```

Zero runtime dependencies, Python >= 3.10, SQLite, fully offline.
Child data never leaves the site's machine; sites exchange
checksum-sealed pack files (`rujoo pack export/import`) by USB/SD.

## The system

| Layer | What it does |
|---|---|
| Curriculum graph | 36-skill grades 4-9 mathematics DAG, Arabic/English, replaceable by JSON |
| Mastery model | Adapted PFA fitted on ASSISTments 2009-2010; BKT reference |
| RUJOO planner | Session plans + shared-device class allocation |
| Store | SQLite, schema migrations, hashed role tokens, audit log |
| Server + console | JSON API and Arabic RTL teacher console |
| Worker | Nightly aging, replan, overdue-diagnostic sweep |
| Offline packs | SHA-256-sealed export/import between disconnected sites |
| Reports | Printable Arabic teacher sheet, class summary |
| SDK + CLI | Python client; demo/plan/sheet/serve/worker/pack/token/benchmark/gate |
| Simulator | Disclosed policy benchmark with ablations (not production) |

## Evidence and limits

- Mastery: grouped learner split, held-out schools AUC 0.748, calibration
  printed per decile. The interruption-gap features add only +0.0005 AUC
  on ASSISTments (its gaps are interaction counts, not calendar absence) —
  kept for the deployment it was designed for, and labelled.
- Scheduling: simulator ground truth deliberately differs from the
  planner; weights tuned on a separate seed; RUJOO's wasted-item share is
  worse than curriculum order (it probes and stretches) — printed.
- No classroom pilot, customer, or learning-gain claim yet. That pilot is
  the next proof step, with placement accuracy and teacher usefulness as
  the first measures.
- Load: 79 plans/s, 40-learner allocation in 0.40s, ~598 event POST/s
  on one laptop process.
- 0.9.0 resource envelope: magnitudes/counts/lengths were validated
  for type/sign but unbounded, so small inputs amplified — measured
  live on unmodified 0.8.0: 20,000 return-horizon points made one
  24-minute plan take 11.918 s, 20,000-id duplicate checks (allocate
  and pack) took ~4.9 s each before any refusal, a 5 MB learner name
  was accepted over HTTP (201) and stored verbatim, a reversed
  5,000-skill prerequisite chain crashed with `RecursionError`,
  `hint_count=10**30` crashed unnamed in SQLite, `events(limit=-1)`
  silently meant all rows, 5 simulated learners x 100,000 days
  produced 201,432 items, and a 100,000-skill pack state (2.79 MB
  serialised) was stored and reloaded per request. Now named caps
  (`MAX_*` in `rujoo.request`: 64 horizon points, 1440-minute session
  budget, 500 learners per allocation, 2000 curriculum skills,
  64 items per session plan, 1 MB HTTP body, 128-char ids / 256-char
  names, 5000 pack learners, 2000-learner worker sweep, simulator
  2000 learners / 3650 days, and more) refuse by field name before
  the allocation they bound — HTTP 400, CLI exit 3, SDK/client
  pre-checks, worker named job failure with zero writes. Exact
  memoisation (downstream weights, topo order, per-plan score cache)
  and iterative graph walks keep boundaries fast: 500-learner
  allocation 0.459 s, 2000-learner worker sweep 2.539 s. Controls
  byte-identical to 0.8.0 (demo plan / allocation / simulator
  hashes). Declared breaking: past-cap inputs now refuse; plans cap
  at 64 items; skill minutes in [0.05, 480]. Residuals: combined
  maxima still multiply (2000-skill wide curriculum + 1440 budget +
  max_new 2000 plans in ~12 s), no HTTP rate limit, store totals
  grow with data actually written. Measured in
  `docs/resource-envelope.json`
  (`scripts/resource_envelope_benchmark.py`, bars B1–B5);
  headline metrics unchanged, not re-run. 51 tests.
- 0.8.0 duplicate-key fix: plain `json.loads` silently kept the last
  value of a duplicated key at every text door, so `{"correct": false,
  "correct": true}` recorded a correct answer (HTTP 200), a gate
  scenario could hide `"policy": "curriculum"` behind a duplicate
  `"policy": "rujoo"` and PASS, a pack could hide its learner list
  behind `"learners": []` (the checksum seals the parsed dict), a
  curriculum skill's minutes could be rewritten 30->0.5, and a model
  artifact with a duplicate intercept or NaN weight loaded and
  predicted 0.986 / NaN. Measured live on unmodified 0.7.0: server
  4/4, gate 3/3, pack 3/3, curriculum 2/2, model 2/2 silent. Now
  `loads_json_strict` refuses duplicate keys at any depth and
  NaN/Infinity constants by name (HTTP 400, CLI exit 3, zero writes),
  and `load_model(path)` validates the artifact. Controls unchanged;
  identical-value duplicates refused too (declared). Measured in
  `docs/duplicate-key.json` (`scripts/duplicate_key_benchmark.py`);
  headline metrics unchanged, not re-run. 47 tests.
- 0.7.0 prerequisite-closure fix: the local-swap improvement pass could
  remove a foundation skill and keep its dependents, because trial-plan
  value counted blocked skills at full value — a returning learner could
  be handed `area-perimeter` while `angles` (mastery 0.0) was neither
  solid nor in the plan. Measured live on unmodified 0.6.0 over 450
  grid plans (150 learner states x 12/24/36-minute budgets): 25 closure
  violations in 22 plans (4.89%). Now a closure-broken plan is invalid
  (value -inf), orphaning swaps are rejected, and final items are
  rescored in plan order: 0 violations, mean total plan value 4.2756 vs
  legacy 4.278 (99.94% — legacy counted blocked skills at full value,
  so the small drop is declared, not hidden), same mean minutes.
  Measured in `docs/prerequisite-closure.json`
  (`scripts/prerequisite_closure_benchmark.py`); headline metrics
  unchanged, not re-run. 43 tests.
- 0.6.0 CI learning-equity gate: `rujoo gate --baseline --candidate`
  runs both policies on the same disclosed-simulator cohort (seed/
  learners/days/budget must match) and exits 1 naming violations when
  retained mastery drops >2%, worst-quartile retained drops >2pp,
  mastered skills drop >5%, or wasted-item share rises >2pp (all
  thresholds configurable; refusal by name exits 3). Before, there was
  no gate and no GitHub Action: swapping RUJOO for plain curriculum
  order passed any pipeline silently. On the shipped fixture (seed 7,
  24 simulated learners) curriculum order retained 0.2078 vs RUJOO
  0.263 (-20.99%), worst quartile 12.7% vs 15.1% (-2.44pp), mastered
  4.92 vs 8.29 (-40.65%) — gate FAIL exit 1; identical policy PASS
  exit 0. Composite `action.yml` ships for CI (not yet listed on the
  Marketplace); this repo's CI runs the shipped action on the passing
  fixture and asserts the regressed fixture exits 1. Policy gate over
  the disclosed simulator, not classroom outcomes. Measured in
  `docs/ci-gate.json` (`scripts/ci_gate_benchmark.py`); headline
  metrics unchanged, not re-run. 40 tests.
- 0.5.0 pack-integrity fix: offline packs are now complete, atomic and
  idempotent. Before, export silently truncated a learner at 1,000
  events (a 1,500-event learner exported 1,000), importing the same pack
  twice — the normal USB retry — doubled events (2,000) and plans, an
  invalid second learner left the first learner and 1,000 events
  imported, and event timestamps were dropped. Now export carries all
  events, the whole pack is validated by field name before any write
  and imported in one transaction (invalid pack leaves 0 learners /
  0 events), re-import skips already-present events (count-aware
  identity including original `created_at`, now preserved) and an
  identical latest plan. Measured legacy-live on 0.4.0 vs fixed in
  `docs/pack-integrity.json` (`scripts/pack_integrity_benchmark.py`);
  headline metrics unchanged, not re-run. 38 tests.
- 0.4.0 request-contract fix: every door (API/CLI/SDK/planner/curriculum
  JSON) now validates instead of coercing — `correct: "false"` was
  recorded as a correct answer, a typo'd `budget_minute: 6` planned at
  the 24-minute default, a NaN budget bounded nothing (30-minute demo
  plan), events for never-added learners and unknown skills succeeded
  against phantom state, and duplicate allocate ids returned 30 of 60
  device minutes. A 40-case invalid-input grid: legacy silently
  accepted 36, crashed unnamed on 4, refused 0 by name; 0.4.0 refuses
  40/40 by field name (HTTP 400/404, CLI exit 3). The preregistered
  NaN-plan >72-minute bar did not trip (30 minutes — other caps bound
  it) and is printed in `docs/request-contract.json`
  (`scripts/request_contract_benchmark.py`); clean controls are
  byte-identical to 0.3.0 and headline metrics are unchanged (not
  re-run). The SDK can now send `attempt_count`,
  `days_since_last_session` and `session_id`.
- 0.3.0 session-gap fix: the return absence is applied once per session
  to all skills (`session_id`), not once per response to every other
  skill — a 42-day absence reported on 12 responses aged untouched
  skills 504 days before (retrievability 0.152 vs correct 0.682);
  response-weighted multiplier on real ASSISTments is 16.39
  ([benchmarks](docs/benchmarks.md), screenshot above is a rendering of
  the real benchmark output).
- 0.2.0 equity fix: the shared-device weight now counts untouched skills
  and forgetting (all-skills retained mastery), not raw mastery over
  touched skills only — worst-quartile retained 0.1741 vs 0.1673 in
  paired simulator cohorts, mean not lower
  ([benchmarks](docs/benchmarks.md), screenshot above is a rendering of
  the real benchmark output).

## Docs

[Algorithms](docs/algorithms.md) · [Benchmarks](docs/benchmarks.md) ·
[Architecture](docs/architecture.md) ·
[Prior art & market](docs/prior-art-and-market.md) ·
[Operations & safety](docs/operations-and-safety.md) ·
[CLI/API](docs/cli-reference.md) · [FAQ](docs/faq.md) ·
[Scorecard & harsh judge](docs/scorecard-and-harsh-judge.md) ·
[ADRs](docs/adr/)

## Who pays

Education-in-emergencies NGOs, UNHCR/UNICEF implementing partners,
ministries running catch-up programmes, tutoring centres for displaced
learners. The software is MIT and self-hosted; the sellable layer is
deployment, per-country curriculum graphs, teacher training and support —
priced per hub/school, not per child.

## Citation

Cite via [CITATION.cff](CITATION.cff). AI assistance was used in building
this project; algorithm design, evaluation protocol and claims are
documented in the repo. MIT licensed.
