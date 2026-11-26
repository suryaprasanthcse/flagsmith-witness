# S4 experiment representation and segment edits

**PASS.** EXP-1 through EXP-5 are finalized for API and Python SDK local assignment. The experiment was created and started through the pinned Flagsmith OSS `2.295.2` API in a v2 environment with composite hashing and SDK local identity overrides enabled. API and in-process engine used Flag Engine `11.1.2`. Local evaluation used Python SDK `6.7.0` on Python `3.12.14`. [Fixture](fixture.json) · [Create request and response](create.json) · [Start request and response](start.json)

## Measurements

| Check | Status | Result and evidence |
| --- | --- | --- |
| Create and start via API | PASS | Create returned HTTP 201, start returned 200, and the database reported `running`. [Create](create.json) · [Start](start.json) · [Rows](running-rows.json) |
| Materialized system segment | PASS | The running environment document contained `experiment-1-rollout`. An ALL rule used `PERCENTAGE_SPLIT` of 60 on `$.identity.key`. A second ALL wrapper held the copied `cohort == eligible` rule. The database recorded `is_system_segment: true` and `managed_by: experiment`. [Document](running-document.json) · [Rows](running-rows.json) |
| Override priority | PASS | Ordinary overrides had priorities 0 and 1. The system override had priority 2. The priority-0 override pre-empted an eligible staff identity and the priority-1 override gave an ineligible identity green. All three evaluators showed these outcomes. [Document](running-document.json) · [Assignments](assignments.json) |
| Default and rollout variant weights | PASS | Default blue/green weights changed from 50/50 to 0/0 by the draft document and remained 0/0 while running. The rollout override carried blue 35 and green 65. A sampled caller on each side of the variant cutoff received the corresponding variant and enrolment metadata. [Before](before-experiment.json) · [Draft](draft-document.json) · [Running](running-document.json) · [Assignments](assignments.json) |
| Stored identity override | PASS | The document listed one identity override for the flag. All three evaluators returned disabled with value `identity-block` and no experiment metadata. The API serialized `variant: control`. The engine and SDK returned no variant. Preserve the path-specific outputs when reporting this exception. [Document](running-document.json) · [Assignments](assignments.json) |
| System segment edit | PASS | A PATCH that tried to rename the running system segment returned HTTP 404. [Request and response](system-edit.json) |
| Source audience edit | PASS | The source edit returned HTTP 200. The copied rules and all nine sampled assignments on each path stayed the same. [Request and readback](source-audience-edit.json) · [Document](after-audience-edit.json) · [Assignments](assignments.json) |
| Ordinary competitor edit | PASS | The competitor edit returned HTTP 200. The copies of the rollout rules were identical. The staff sample joined the rollout and the contractor sample lost enrolment in all three evaluators. [Request and readback](competitor-edit.json) · [Document](after-competitor-edit.json) · [Assignments](assignments.json) |

The runner used the same composite identity buckets for labelled trait comparisons and evaluated nine cases at each of three stages. Raw captures preserve API transient identity responses, the SDK-style in-process engine output, and Python SDK local output. The 24 comparisons for cases without stored identity overrides agreed on enabled state, value, variant and enrolment metadata across all three. The three comparisons for the stored identity agreed on enabled state, value and absent enrolment metadata. Variant serialization differed as shown above. [Assignments](assignments.json)

## Segment edits

Changing the source audience from `eligible` to `new-audience` left the frozen `eligible` rule in the system segment. `inside-green` stayed enrolled with green. `new-audience-only` stayed on control outside the experiment. Use the copied rules for EXP-5 comparisons. [Source edit](source-audience-edit.json) · [Before](running-document.json) · [After](after-audience-edit.json) · [Assignments](assignments.json)

Changing the priority-0 competitor from role `staff` to role `contractor` kept the same system rollout and its weights. On the same identifier and bucket, `inside-staff` changed from blue outside the experiment to green inside it, while `inside-contractor` changed from green inside to blue outside. EXP-5 must compare the affected witness regions even when EXP-1 already has a counterexample before the edit. [Competitor edit](competitor-edit.json) · [Before](after-audience-edit.json) · [After](after-competitor-edit.json) · [Assignments](assignments.json)

## Finalized checks

Define intended eligibility as the frozen audience and the rollout bucket condition together. Determine the effective winning payload separately on the API and SDK local paths. Use the compiler's existing treatment of finite identity exceptions. These are the query definitions for implementation. The outcomes below are from the S4 fixture. [Compiler templates](../../docs/COMPILER_PIPELINE.md#86-experiment-templates)

| Check | Final definition | Fixture observation |
| --- | --- | --- |
| EXP-1 | Find any eligible identity for which the rollout override loses. Report the winning override and the affected trait region. | The staff identity was eligible and pre-empted by priority 0. An eligible guest with the same bucket enrolled and received green. [Assignments](assignments.json) |
| EXP-2 | Require the effective variant to be control outside intended eligibility. Include ordinary overrides in the evaluation. | The bare outside-bucket and outside-audience cases got control. `outside-preempted` was ineligible and received green from priority 1, giving a counterexample. [Assignments](assignments.json) |
| EXP-3 | Compare the variant split conditional on the rollout override winning. Use the joint rollout and variant buckets and the existing tolerance. | Both configured variants were observed on the expected sides of the cutoff. The population split is `[unmeasured]`. [Rollout](running-document.json) · [Assignments](assignments.json) |
| EXP-4 | Enumerate stored identity overrides on the flag and capture the effective outcomes for each evaluator. | One stored override changed enabled state and value. The API and local paths serialized its variant differently. [Document](running-document.json) · [Assignments](assignments.json) |
| EXP-5 | For running experiments, compare EXP-1 through EXP-3 across a proposed segment edit using the materialized rollout and both effective precedence chains. Apply the gate policy to detected changes. | The source audience edit kept the sampled assignments. The ordinary competitor edit changed the EXP-1 witness region. Enforcement by WITNESS is `[unmeasured]` in the stock S4 stack. [Source edit](source-audience-edit.json) · [Competitor edit](competitor-edit.json) · [Assignments](assignments.json) |

Other priority layouts, population-frequency or solver measurements for EXP-3, notification or exposure event delivery, and gate enforcement for these experiment edits are `[unmeasured]`. EXP-6 retains the approved L10 finding for composite hashing disabled. [S1 P-11](../s1/P-11.json)

## Replay

Start with a fresh volume for the S4 Compose project. Use a free loopback port. From the S4 worktree with `uv` and Python 3.12 available, run the following.

```powershell
uv venv --python 3.12 .venv
uv pip sync --python .venv\Scripts\python.exe reports/s1/requirements.txt
$env:WITNESS_COMPOSE_PROJECT = 'flagsmith-witness-s4'
$env:S4_PORT = '18004'
$env:WITNESS_PORT = $env:S4_PORT
.\.venv\Scripts\python.exe examples/bootstrap.py
.\.venv\Scripts\python.exe examples/run_s4.py
docker compose --project-name flagsmith-witness-s4 --env-file .env -f deploy/compose.yml down
```

The measured run generated local credentials in the gitignored `.env` and kept them out of the captures. Identifiers and bucket values come from the isolated fixture. The S4 project had no remaining containers after shutdown and its database volume was retained. [Shutdown](shutdown.json)
