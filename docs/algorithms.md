# Algorithms

## Provenance table (honest sourcing)

| Component | Source | What changed here |
|---|---|---|
| Performance Factors Analysis (PFA) | Pavlik, Cen & Koedinger (2009), ready-made | **Adapted**: original uses prior successes/failures on the skill only. Adaptation adds learner overall history, skill difficulty, hint dependence, attempt burden, streak, and interruption gap. Measured before/after below. |
| Bayesian Knowledge Tracing (BKT) | Corbett & Anderson (1995), ready-made | Kept as reference baseline; a forgetting-decay variant (tau=400 interactions) is measured and reported, including where it barely helps. |
| Power-law retrievability | FSRS / DSR memory model family (Ye et al.), ready-made | Used as the forgetting curve inside RUJOO; stability update is simplified for teacher-entered data, not FSRS parameter fitting. |
| **RUJOO** | **Original, from scratch, by Sharif Ahmed Mohammed Musaed AL-MAHMODI** | Return-Uncertainty Joint Opportunity Optimizer, below. |
| Greedy + local swap | Classic optimisation, ready-made | Applied to RUJOO's value function with prerequisite closure. |

No claim is made that PFA, BKT or FSRS were invented here, and no
"first in the world" claim is made for RUJOO: the documented gap is the
combination (uncertain return horizon + prerequisite graph + shared-device
session budget + diagnostic probes + Arabic offline deployment), which the
searched prior art (Kolibri, Khan Academy mastery, Anki/FSRS, BKT/DKT,
Duolingo HLR) does not ship as one system. See prior-art-and-market.md.

## Adapted PFA — before/after on real data

ASSISTments 2009-2010 skill-builder, grouped split by learner
(223,609 train / 59,496 test interactions, 4,163 learners, 149 skills):

| Model | AUC | Log loss |
|---|---:|---:|
| Skill base rate only | 0.6297 | 0.6198 |
| PFA original (success/failure counts) | 0.6914 | 0.5863 |
| BKT plain (prior-attempt subset) | 0.6997 | 0.6304 |
| BKT + forgetting decay tau=400 | 0.7000 | 0.6235 |
| **Adapted PFA (shipped)** | **0.7336** | **0.5618** |
| Adapted PFA, gap features removed (ablation) | 0.7331 | 0.5621 |
| Adapted PFA, held-out schools | 0.7484 | 0.5762 |

Honest readings: the interruption-gap features add only +0.0005 AUC on this
dataset, because ASSISTments gaps are interaction counts, not calendar
absence — the gap term is kept for the deployment it was designed for and
labelled as such. BKT forgetting helps log loss, not ranking. Calibration
is close across deciles (docs/evaluation.json).

## RUJOO — the original algorithm

**Problem.** A learner returns after an unknown absence. One short session
is available on a shared device. The next session may be tomorrow or in
three months. Which skills should this session contain?

**Why ready-made schedulers do not solve it.** SM-2/FSRS choose a review
*date* assuming daily access and one learner's deck; they have no
prerequisites and no session budget. Knowledge tracing predicts correctness
but allocates nothing. Curriculum order ignores forgetting and prior
knowledge. Weakest-first drills skills whose foundations are missing.

**Formulation.** For each skill, with mastery `m`, stability `S`,
predicted success `p`, learning gain
`g = eta * zone(p) * (1-m) * (0.4 + 0.6*readiness)` where `zone` peaks at
p=0.72 (desirable difficulty) and `readiness` is the weakest prerequisite:

```
value = importance * E_H[ retained(m+g, S', H) - retained(m, S, H) ]
        + 0.50 * downstream_weight * g          (unlock value)
        + 0.05 * uncertainty * (0.4 + downstream)  if long absence (diagnostic)
        - frustration(p)                         (p<0.35 or p>0.97)
retained(m, S, H) = m * (1 + H/(9S))^-1
H ~ {(1d,.20), (7d,.35), (30d,.30), (90d,.15)}   return-horizon distribution
```

Subject to: total minutes <= budget, at most `max_new` new skills, and
prerequisite closure (a skill is scheduled only if its prerequisites are
solid, mastery >= 0.55, or scheduled earlier in the same plan).
Selection is greedy by value-per-minute with rescoring as the plan grows,
then a local-swap pass that only accepts strictly better plans.

**Complexity.** Scoring is O(S*|H|) for S skills; greedy rescans are
O(P*S*|H|) for plan size P; swap pass O(S*P) plan evaluations. Memory O(S).
Since 0.9.0 the resource envelope caps S <= 2,000, |H| <= 64 and
P <= 64 items, and exact memoisation (downstream weights, topological
order/index, per-plan score cache keyed by planned prerequisites)
keeps boundary workloads measured-fast without changing outputs
(`docs/resource-envelope.json`).
On the bundled 36-skill graph a plan takes well under a second; the class
allocator reuses it per learner with equity weights (furthest-behind first).

**Correctness / edge cases.** Empty curriculum or zero budget returns an
empty plan, never an exception. Cycles and unknown prerequisites are
rejected at curriculum load. A learner with no history gets diagnostic
probes on root skills first (new-skill cap applies). Plans never exceed
budget and never schedule over a weak prerequisite — both are unit-tested
properties, including under class allocation.

**Evidence.** Scheduling is measured in the disclosed simulator
(docs/benchmarks.md): ground truth differs from the planner's model, and
ablations remove one RUJOO term at a time. Simulation is not evidence of
learning gains with real children; a classroom pilot is the next proof step.

**Defence in one paragraph.** "FSRS tells you *when* to review if you can
come back tomorrow. My learners often cannot. RUJOO decides *what fits in
the one session you have* so that the expected retained mastery is highest
whether the next session is in a day or a term, it refuses to build on
missing prerequisites, it spends a few minutes probing what survived the
absence, and it shares one device fairly across the class. The mastery
model under it is measured on 283k real student interactions; the scheduler
is measured against curriculum order, weakest-first, due-first and random
in a simulator whose ground truth I deliberately made different from the
planner, with ablations printed whether they flatter it or not."
