# ADR 0001: Local-first child data, packs as federation
Status: accepted (2026-12-20).
Context: learners are displaced children; connectivity is intermittent and
a central database of minors is a liability and a target.
Decision: SQLite on site, no telemetry, no child accounts; sites exchange
checksum-sealed pack files physically. Rejected: cloud sync (connectivity,
data-protection exposure), per-child accounts (shared devices, literacy).
Consequence: cross-site analytics are pack-based and delayed — accepted.
