# Prior art, problem size, and market

## The suffering, with named sources
- At least **30 million children are out of school in MENA** — about 1 in 3
  children across 12 countries, most fragile or conflict-affected
  (UNICEF MENA, *Children and education in emergencies*, 2025 analysis).
- Globally **234 million** school-aged children in crisis settings need
  urgent education support, including **85 million** out of school
  (Education Cannot Wait, via UNICEF).
- UNESCO's Arab States GEM report (2026): pre-primary participation 45% in
  2024 vs 75% global; conflict has destroyed or converted schools across
  Gaza, Sudan, Syria and Yemen.
- Humanitarian education funding fell 4% in 2023 to $1.12B (UNESCO EiE
  strategy terms) — catch-up must be cheap and offline or it does not happen.

The specific failure Rujoo targets is the *return*: a child reappears after
weeks or months, is placed by age or last grade, repeats what they know or
drowns in what they missed, on a device shared with siblings or a class,
with no promise of a next session date.

## Prior art (searched 20 Dec 2026)
| System | What it does well | What it does not do |
|---|---|---|
| Kolibri (Learning Equality) | Offline content channels, Arabic, coach tracking, USB distribution; UNHCR Jordan hubs | No return-uncertainty scheduling; content-first, mastery allocation is the teacher's problem |
| Khan Academy mastery | Prerequisite-aware mastery practice at scale | Assumes regular connected access; closed platform |
| Anki + FSRS | Best-in-class memory scheduling, open algorithm | Chooses review dates for one learner's deck; no prerequisites, no shared-device budget, no class equity |
| BKT / DKT / PFA | Knowledge tracing prediction (ASSISTments benchmark) | Predicts; does not allocate a scarce session |
| Duolingo HLR | Forgetting prediction from 13M traces | Language items, daily-app assumption |

Gap claimed, honestly bounded: no searched system combines uncertain
return horizons, prerequisite closure, diagnostic probes after absence,
shared-device equity allocation, and Arabic offline deployment. That is a
combination gap in searched sources, not a claim nobody ever thought of it.

## Who pays, and why
- **Payers:** education-in-emergencies NGOs, UNHCR/UNICEF implementing
  partners, ministries running catch-up/second-chance programmes, and
  private tutoring centres serving displaced learners.
- **Costly pain:** teacher time spent placing returnees by hand; devices
  (the scarce asset) spent re-teaching known material; dropout after a
  humiliating first session back.
- **Alternatives and prices:** Kolibri is free (content, not scheduling);
  commercial adaptive platforms are per-seat subscriptions assuming
  connectivity. Rujoo is self-hosted, zero-dependency, MIT — the sellable
  layer is deployment, curriculum-graph authoring per country, teacher
  training, and support, priced per hub/school rather than per child.
- **Adoption friction:** runs offline on existing hardware, Arabic-first
  console and sheets, USB pack transfer, no accounts for children.
- No revenue, customer or pilot is claimed. Next proof step is a classroom
  pilot measuring placement accuracy and session usefulness with teachers.
