# Admission

D1 selects the in-process save-time gate for self-hosted Flagsmith. The derived image loads the gate through its Django settings module. [S2 evidence](../reports/s2/S2_REPORT.md)

**`TASK_RUN_METHOD=TASK_PROCESSOR` is a hard requirement.** Retain the startup guard in the gate's settings module. In this mode the handler can enqueue database-backed tasks inside the same PostgreSQL transaction as the write, so a denial rolls back the queued rows with the change. [S2 rollback evidence](../reports/s2/rollback/segment-edit.json)

Use `deploy/compose.witness.yml` with the base Compose file for the
derived image. Set `WITNESS_VERIFY_URL` to the sidecar's private
`/verify` endpoint. A verifier returns a `verdicts` list. Candidate
violations include an invariant, witness, Oracle A's observations, and
certificate ID. The gate confirms the observations within the write's
transaction before returning `witness_violation`. The control project's
`witness_mode` flag selects the policy for each environment.

`examples/run_wp12_gate.py` replays the S2 fixture in a separate project.
It uses the test-only Compose override for the verifier adapter.

Return the structured HTTP 409 to the caller. After the denial and rollback, present the invariant, environment, witness, observed flag values and certificate ID through the sidecar's notification channel. The demo shows that channel alongside the stock dashboard's generic toast. [Response contract](../docs/MASTER_BLUEPRINT.md#615-http-409-response-contract) · [S2 dashboard capture](../reports/s2/dashboard-409.png)
