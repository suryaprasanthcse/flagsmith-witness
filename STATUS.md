# WITNESS status

Stopped at 15:59 IST on Thursday, 2026-11-26, after WP01 and S1.

- The pinned Flagsmith stack started from a clean Git checkout with an empty database. Migrations succeeded and the server-side environment-document check returned HTTP 200 for Acme / Demo with feature versioning v2. [Setup](README.md) · [Image and engine pins](deploy/README.md)
- P-01 through P-18 ran against the transient-identity API, the engine with SDK-style mapping, and Python SDK local evaluation. Proposed spec corrections and human-lead questions are in the report. [S1 evidence and report](reports/s1/S1_REPORT.md)
- Both WITNESS Compose projects were taken down. Container checks returned empty for both projects. `flagsmith-witness_pgdata` and `flagsmith-witness-clean_pgdata` were verified present. The clean-checkout verification used `.worktrees/wp01-clean`. All replay and setup processes exited.

The local builder branch is `codex/wp01-s1`. WP01 is in `6b8b3c5` and `f255844`. S1 is in `fda5227`.
