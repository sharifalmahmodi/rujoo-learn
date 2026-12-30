# Benchmarks

Two different kinds of evidence, kept separate on purpose:
1. **Real data** for the mastery model (ASSISTments 2009-2010).
2. **Disclosed simulation** for scheduling policies, because no public
   dataset captures return-from-interruption sessions. Simulation numbers
   are never presented as learning gains with real children.

Reproduce: `python scripts/fetch_data.py data.csv && python scripts/train.py data.csv`
and `python scripts/benchmark.py --learners 60 --seeds 11,22,33`.
Raw outputs: `docs/evaluation.json`.

## 1. Mastery model — real student interactions
ASSISTments 2009-2010 skill-builder: 283,105 interactions with a skill,
4,163 learners, 149 skills, 75 schools, correct rate 0.658.
Grouped split by learner (no learner in both sides):
223,609 train / 59,496 test interactions.

| Model | Test AUC | Log loss |
|---|---:|---:|
| Skill base rate only | 0.6297 | 0.6198 |
| PFA original (Pavlik et al.) | 0.6914 | 0.5863 |
| BKT plain (Corbett & Anderson; prior-attempt subset n=50,393) | 0.6997 | 0.6304 |
| BKT + forgetting decay | 0.7000 | 0.6235 |
| **Adapted PFA (shipped)** | **0.7336** | **0.5618** |
| Adapted PFA without gap features (ablation) | 0.7331 | 0.5621 |
| Adapted PFA, held-out schools (n=24,487) | 0.7484 | 0.5762 |
| Adapted PFA, long-gap returns only (gap>=20, n=2,966) | 0.7269 | 0.5363 |

Calibration: predicted vs observed within 0.01 in every decile from 0.3 up;
the lowest deciles over-predict (0.16 predicted vs 0.11 observed at
0.1-0.2) — printed in evaluation.json, not hidden.
Error analysis: the model is weakest exactly where teachers need care —
first attempts on a skill (no history) and very low predicted success.
That is why RUJOO caps new skills and probes diagnostically instead of
trusting a point estimate.

## 2. Scheduling — disclosed simulator
60 learners x 3 seeds, 180 days, irregular attendance (55% gaps of 2-5d,
30% 7-21d, 15% interruptions of 30-75d), 24-minute shared-device sessions,
36-skill prerequisite graph. Ground truth differs from the planner
(learning rate, decay exponent, observation noise). Weights were tuned on
a separate seed and frozen before these seeds ran.
Retained mastery is measured 30 days after the last session.

| Policy | Retained mastery | Worst quartile | Mastered skills | Wasted items |
|---|---:|---:|---:|---:|
| Curriculum order | 0.2464 | 0.1493 | 6.69 | 0.6255 |
| Weakest-first | 0.1147 | 0.0734 | 0.00 | 0.9550 |
| Due-first (lowest retrievability) | 0.1317 | 0.0786 | 0.25 | 0.9626 |
| Random | 0.2283 | 0.1360 | 5.58 | 0.7976 |
| **RUJOO (full)** | **0.2947** | **0.1898** | **9.50** | 0.6945 |
| RUJOO - unlock term | 0.2922 | 0.1839 | 9.49 | 0.6865 |
| RUJOO - diagnostic term | 0.2912 | 0.1848 | 9.42 | 0.6977 |
| RUJOO - horizon distribution (point 7d) | 0.2933 | 0.1893 | 9.32 | 0.6895 |
| RUJOO - frustration penalty | 0.2921 | 0.1888 | 9.34 | 0.6831 |

Readings, including the unflattering ones:
- RUJOO retains +19.6% relative to curriculum order and masters 9.50 vs
  6.69 skills; every ablation is below the full algorithm, so each term
  earns its place in this simulator.
- RUJOO's wasted-item share (0.69) is *worse* than curriculum order
  (0.63): it deliberately probes and stretches. If a pilot shows probing
  frustrates returnees, the frustration weight is the knob.
- Weakest-first and due-first collapse (0.11-0.13): drilling over missing
  foundations, or only reviewing the most-forgotten, starves progress.
  This is the simulator's clearest lesson and matches classroom intuition.

## 3. Load (this machine, single process)
- Planner: 79 plans/s (36-skill graph, 24-minute budget).
- Class allocation: 40 learners in 0.40s within a 600-minute device budget.
- API: ~598 event POST/s, ~143 plan POST/s (localhost, SQLite).
A school hub needs a few plans per minute; headroom is two orders of
magnitude. These are laptop numbers, not a scaling claim.

## 4. Shared-device equity weight — before/after (0.2.0)
`allocate_class` weights learners by how far behind they are. The 0.1.0
rule averaged raw mastery over only the touched skills, so a learner who
had mastered a few early skills (rest untouched) or returned after a long
absence (retrievability decayed, raw mastery unchanged) looked "ahead"
and received fewer device minutes. The 0.2.0 rule is 1 minus the
importance-weighted retained mastery (mastery x retrievability) over all
36 curriculum skills, missing skill = 0 retained.

Paired cohorts in the disclosed simulator (`scripts/equity_benchmark.py`,
raw output `docs/equity-allocation.json`): 40 learners x 5 seeds, device
rounds every 7 days for 180 days, 240 device-minutes per round, observed
state holds only touched skills (deployment shape), retained measured
30 days after day 180.

| Equity weight | Mean retained | Worst quartile | Mastered | Bottom-half minutes |
|---|---:|---:|---:|---:|
| Old: touched raw mastery (0.1.0) | 0.2196 | 0.1673 | 5.45 | 59.5% |
| **New: all-skills retained (0.2.0)** | **0.2203** | **0.1741** | **5.46** | **62.5%** |

Worst-quartile retained rose on every seed (+0.0033 to +0.0082) with mean
retained not lower: the fix moves minutes to the learners the equity
weight exists for, at no measured efficiency cost in this simulator.
Simulation only — the classroom pilot remains the real test.

## Session-gap ageing (0.3.0)

`days_since_last_session` is a property of the return session, but
<=0.2.0 `record()` added it to every other skill on every response and
never aged the practised skill. Replay (42-day absence, 12 responses
reporting the gap): untouched skill aged 504 days, retrievability 0.152
vs correct 0.682; practised-skill spacing bonus factor 1.6 vs correct
3.0. Exposure on real ASSISTments 2009-2010 (346,860 responses, 66,239
user-assignments; assignment is a session proxy): median 3 responses,
mean 5.24, response-weighted mean multiplier 16.39, 50.1% of responses
in assignments of 10+. The pre-registered median>=5 bar did not trip and
is printed in `docs/session-gap.json`; the fix ships on the exact n*G
defect plus response-weighted exposure. Reproduce:
`python scripts/session_gap_benchmark.py --data assist2009.csv`.

## Request contract (0.4.0)

Every door coerced instead of validating: `correct: "false"` recorded
as a correct answer (mastery 0.4475 after one such response), typo'd
`budget_minute: 6` planned at the 24-minute default, NaN budget bounded
nothing (30.0-minute/10-item demo plan at a nominal 24), unknown
learner/skill events succeeded against phantom state, duplicate
allocate ids returned 2 entries and 30 of 60 device minutes, NaN
allocate total returned 36 minutes, and `hint_count: -5` inflated
mastery to 0.71 vs 0.4475 at 0 hints. On a preregistered 40-case
invalid-input grid (legacy 0.3.0 parsing reproduced in-script and
labelled, verified against live 0.3.0 probes before the fix): legacy
silently accepted 36, crashed unnamed on 4, refused 0 by name; 0.4.0
refuses 40/40 by field name (HTTP 400/404, CLI exit 3). The
preregistered NaN-plan >72-minute bar did not trip (30 minutes;
max_new/prerequisite caps bound it) and is printed, not rewritten, in
`docs/request-contract.json`. Clean controls (demo plan, distinct
allocation, valid event) are byte-identical to 0.3.0 by hash; headline
mastery/simulator metrics are unchanged and were not re-run (no model
or scoring change). Reproduce:
`python scripts/request_contract_benchmark.py`.

## Pack integrity (0.5.0)

Offline packs are the USB/SD bridge between disconnected sites, so a
silent truncation or a doubled import corrupts the learner record the
planner reads. Scenario: a learner with 1,500 events, the same pack
imported twice (USB retry), and a pack whose second learner has
`hint_count: "many"`. Legacy measured live on unmodified 0.4.0: export
carried 1,000 of 1,500 events, double import left 2,000 events and 2
plans, timestamps were not preserved, and the invalid pack left both
learners and 1,000 events imported. Fixed 0.5.0: 1,500 exported, 1,500
events / 1 plan after double import, timestamps preserved, invalid pack
refused by name leaving 0 learners / 0 events. Events without
`created_at` (hand-made packs) cannot be deduplicated — declared.
Headline mastery/simulator metrics unchanged, not re-run. Reproduce:
`python scripts/pack_integrity_benchmark.py` (`docs/pack-integrity.json`).

## Prerequisite closure (0.7.0)

RUJOO promises prerequisite closure: a skill is only scheduled when its
prerequisites are solid (mastery >= 0.55) or scheduled earlier in the same
plan. The greedy pass honoured that; the local-swap improvement pass did
not — trial-plan value counted blocked skills at full value, so a swap
could remove a foundation skill, keep its dependents, and still register
as an improvement. Deterministic grid (`scripts/prerequisite_closure_benchmark.py`,
raw output `docs/prerequisite-closure.json`): 150 returning-learner states
(seeded partial mastery over the 36-skill graph) x budgets 12/24/36 minutes
= 450 plans, every item checked against the closure rule. Legacy measured
live on unmodified 0.6.0 before the fix.

| | Legacy 0.6.0 | Fixed 0.7.0 |
|---|---:|---:|
| Closure violations | 25 | **0** |
| Plans with a violation | 22 / 450 (4.89%) | **0 / 450** |
| Allocate-door violations | 0 | 0 |
| Budget / max_new violations | 0 / 0 | 0 / 0 |
| Mean total plan value | 4.278 | 4.2756 (99.94%) |
| Mean plan minutes | 23.79 | 23.79 |

Example legacy violation (seed 4, 36 minutes): `area-perimeter` scheduled
while its prerequisite `angles` had mastery 0.0 and was not in the plan.
The fix makes a closure-broken plan invalid (`_plan_value` returns -inf, so
orphaning swaps are rejected) and rescores final items in plan order, so
reported value/predicted success describe the returned plan. Declared
loss: mean total value drops 0.06% because legacy counted blocked skills
at full value; plans that contained orphaned skills now differ. Closure is
checked against the planner's own 0.55 threshold — this fix enforces the
rule, it does not validate the threshold pedagogically. Headline
mastery/simulator metrics unchanged, not re-run.

## Duplicate JSON keys (0.8.0)

The 0.4.0 request contract validates parsed bodies, but plain
`json.loads` silently keeps the last value of a duplicated key, so the
first value never reached validation. Deterministic door-by-door probe
(`scripts/duplicate_key_benchmark.py`, raw output
`docs/duplicate-key.json`, bars B1-B5 pre-registered); legacy measured
live on unmodified 0.7.0 before the fix.

| Door | Legacy 0.7.0 | Fixed 0.8.0 |
|---|---|---|
| HTTP events/plan/learners/allocate | 4/4 silent (correct false->true recorded, budget 6->240, id ghost-a->l2, total 0->60) | **4/4 HTTP 400 named, zero writes** |
| Gate scenario files | 3/3 PASS exit 0 (curriculum policy, seed, budget hidden) | **3/3 exit 3 named** |
| Pack import | 3/3 imported (correct 0->1, learners hidden, NaN state stored) | **3/3 exit 3, 0 imported** |
| Curriculum JSON / model artifact | 2/2 + 2/2 loaded rewritten (minutes 30->0.5; intercept -5->5, NaN weight -> NaN prediction) | **4/4 refused by name** |
| Controls | valid event 200, gate PASS, honest pack 1 learner, predict 0.4965434949126534 | identical |

The fix is one strict parser (`loads_json_strict`: duplicate keys at
any depth, NaN/Infinity constants refused by name) wired into every
text door, plus a validating `load_model(path)`. Declared residuals:
identical-value duplicates are refused too; dict-API callers bypass
text parsing by construction; a missing/unparseable shipped
`model.json` still falls back to the declared heuristic, while a
duplicate-key/NaN artifact is refused by name. Headline
mastery/simulator metrics unchanged, not re-run.

## Resource envelope (0.9.0)

Magnitudes/counts/lengths were type/sign-validated (0.4.0) but
unbounded. Deterministic probe (`scripts/resource_envelope_benchmark.py`,
raw output `docs/resource-envelope.json`, bars B1–B5 pre-registered);
legacy measured live on unmodified 0.8.0 before the fix.

| Surface | Legacy 0.8.0 | Fixed 0.9.0 |
|---|---|---|
| Horizon points | 20,000 -> one plan 11.918 s; 200,000 accepted | cap 64, refused by name; 64-point plan 0.006 s |
| Duplicate checks (allocate/pack) | O(n^2), 20,000 ids ~4.9 s | O(n); count cap first (500 / 5000) |
| Curriculum graph | reversed 5,000-chain RecursionError; fan-in 2,000 plan 5.101 s | iterative walks; 2,000 skills, 64 prereqs/skill; chain plan 0.045 s |
| HTTP body / strings | 5 MB name 201, stored verbatim | 1 MB body cap (400 named, zero writes); ids 128 / names 256 chars |
| Counts | hint 10**30 OverflowError; limit=-1 = all rows | hint/attempt <= 10,000; explicit limits bounded, refused by name |
| Simulator / worker | 5 x 100,000 days = 201,432 items; worker unbounded | 2,000 learners / 3,650 days; worker 2,000-learner sweep 2.539 s, past cap named failure, zero writes |
| Pack state/plan | 100,000-skill state stored, reloaded per request | state/plan <= 1 MB serialised, <= 2,000 skill entries |
| Controls | demo plan / allocation / simulator hashes on 0.8.0 | byte-identical |

Rejected candidates (measured input-proportional or already bounded):
budget/total_minutes = 1e12 alone (0.024 s / 0.026 s — bounded by
curriculum and per-learner cap; capped anyway as session semantics),
max_new alone, downstream-weight depth, BKT gap. Declared residuals:
combined maxima multiply (2,000-skill wide curriculum + 1,440-minute
budget + max_new=2,000 plans in ~12 s, returning the 64-item cap);
no HTTP rate limit; chunked encoding unread; store totals grow with
data actually written. Headline mastery/simulator metrics unchanged,
not re-run.
