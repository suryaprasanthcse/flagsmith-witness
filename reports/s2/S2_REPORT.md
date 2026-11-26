# S2 save-time gate feasibility

**PASS.** All five demo writes returned HTTP 409 after their upstream handlers succeeded, with zero residue in the measured PostgreSQL rows and timestamps. Oracle B read the pending change inside the same transaction. Both SDK endpoints stayed within the blueprint's p95 overhead budget. The stock dashboard showed a generic error toast for the rejected edit. [Database evidence](rollback/segment-edit.json) · [Oracle B](oracle-b.json) · [SDK timings](sdk-summary.json) · [Dashboard](dashboard-409.png)

Measured on 2026-11-26 IST using the derived image from the pinned open-source Flagsmith `2.295.2` image, with Flag Engine `11.1.2` and feature versioning v2. The isolated Compose project was `flagsmith-witness-s2` on loopback port `18002`. Its database volume was preserved after `docker compose down` at **18:07 IST**. The container filter and S2 runner process check both returned empty. [Build and runtime metadata](build.json) · [Shutdown](shutdown.json)

## Checks

| Check | Result | Observation | Evidence |
| --- | --- | --- | --- |
| Derived image and settings | PASS | The API ran as UID 65534 with `witness_s2.settings`. The probe middleware loaded immediately after Django authentication. The authenticated SDK and admin health requests each returned 200. | [Build](build.json) |
| Segment edit | PASS | Upstream PUT returned 200. The gate returned 409 with zero persisted residue. | [Before, after and diff](rollback/segment-edit.json) |
| Override add | PASS | The v2 create-and-publish request returned upstream 201. The gate returned 409 with zero persisted residue. | [Before, after and diff](rollback/override-add.json) |
| Override reorder | PASS | The priority update returned upstream 200. The gate returned 409 with zero persisted residue. | [Before, after and diff](rollback/override-reorder.json) |
| Weight change | PASS | The v2 create-and-publish request returned upstream 201. The gate returned 409 with zero persisted residue. | [Before, after and diff](rollback/weight-change.json) |
| Draft publish | PASS | The standalone publish request returned upstream 200. The gate returned 409 with zero persisted residue. | [Before, after and diff](rollback/publish.json) |
| Dashboard denial capture | PASS | Clicking **Update Segment** sent a PUT and received 409 with `witness_violation`. The toast read **Error creating segment**. The structured WITNESS detail appeared only in the HTTP response. | [Screenshot](dashboard-409.png) · [Response body](dashboard.json) |
| Oracle B inside the transaction | PASS | `evaluation.services.evaluate_identity` returned `staff-access` before the segment edit and `fallback-access` while the edit was pending, with the same PostgreSQL transaction ID. A transient SDK request after rollback returned `staff-access`. | [Oracle trace](oracle-b.json) |
| SDK overhead | PASS | The enabled-minus-disabled p95 difference was −0.090 ms for flags and +1.486 ms for identities. Both were below 5 ms. Both modes returned the same response-body hash for each endpoint. | [Summary](sdk-summary.json) · [Raw samples](sdk-samples.csv) |

## Rollback measurement

For each mutation, two independent database reads captured sorted fingerprints of every row in 51 audit, task, history and configuration tables, plus the raw `Environment.updated_at` values. Each evidence file contains both snapshots and their diff. All five upstream handlers staged configuration, history and task changes in the transaction. The task processor was paused before fixture creation so it could neither claim nor delete queued rows during the comparison. None of the five handlers staged an audit row or moved `Environment.updated_at` during the request. Both were included in the post-denial comparison for every write. [Table inventory](build.json) · [Publish diff](rollback/publish.json)

## SDK timings

Measurements are local HTTP round trips through the SDK endpoints. The test recreated only the API container between four phases in enabled, disabled, disabled, enabled order. Both modes used the same derived image, database and port. Each phase alternated endpoint requests, ran 30 warmups per endpoint, and recorded 200 measured requests per endpoint. That gives 400 measured samples per endpoint per mode. p95 uses the nearest-rank definition. [Raw samples](sdk-samples.csv) · [Summary](sdk-summary.json)

| SDK request | Median without | p95 without | Median with | p95 with | Median difference | p95 difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `GET /api/v1/flags/` | 14.749 ms | 19.116 ms | 14.777 ms | 19.026 ms | +0.028 ms | −0.090 ms |
| Transient `POST /api/v1/identities/` | 18.410 ms | 23.956 ms | 18.613 ms | 25.442 ms | +0.203 ms | +1.486 ms |

## D1 recommendation

Proceed with the in-process save-time gate. The five rollback checks and the Oracle B trace show that the gate can evaluate and deny pending changes atomically on the pinned image. The measured SDK overhead fits the budget. For the demo, use the blueprint's notification channel to surface the structured denial because the stock segment editor shows a generic toast. [Rollback evidence](rollback/segment-edit.json) · [Oracle B](oracle-b.json) · [SDK timings](sdk-summary.json) · [Dashboard response](dashboard.json)

Broader endpoint and authentication coverage, production concurrency, external side effects, PostgreSQL sequence gaps, sidecar round-trip latency, and full G6 integration coverage remain `[unmeasured]` in S2.

## Replay

Use Python 3.12 in `.venv`, an installed Chrome, a free loopback port and an empty database volume for the S2 project. The browser capture configures the dashboard's own startup flags against an empty local environment. The first setup attempt exposed a package directory permission error under `nobody`. The Dockerfile now gives the directory traversal permissions. [Build](build.json) · [Dockerfile](../../deploy/Dockerfile.s2)

```powershell
uv pip sync --python .venv\Scripts\python.exe reports/s2/requirements.txt
.\.venv\Scripts\python.exe examples/run_s2.py prepare --port 18002
.\.venv\Scripts\python.exe examples/run_s2.py rollback
.\.venv\Scripts\python.exe examples/s2_dashboard.py
.\.venv\Scripts\python.exe examples/run_s2.py oracle
.\.venv\Scripts\python.exe examples/s2_benchmark.py
docker compose --project-name flagsmith-witness-s2 --env-file .env -f deploy/compose.yml -f deploy/compose.s2.yml down
```
