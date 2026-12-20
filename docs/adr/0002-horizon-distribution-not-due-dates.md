# ADR 0002: Optimise over return horizons, not due dates
Status: accepted (2026-12-20).
Context: FSRS/SM-2 assume the scheduler controls the next review date.
In interrupted schooling nobody controls it.
Decision: RUJOO integrates retained mastery over a return-horizon
distribution {(1d,.20),(7d,.35),(30d,.30),(90d,.15)}, configurable per site.
A point-horizon ablation is kept in the benchmark to price this choice.
Rejected: due-date queue (starves new material after long absence),
weakest-first (drills over missing foundations).
