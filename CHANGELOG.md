# Changelog

All notable changes follow semantic versioning. Dates are release dates;
history is never backdated.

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
