# WITNESS

WITNESS is a Toggle Wars project for self-hosted open-source Flagsmith. The pre-event planning notes are in [docs/MASTER_BLUEPRINT.md](docs/MASTER_BLUEPRINT.md), [docs/COMPILER_PIPELINE.md](docs/COMPILER_PIPELINE.md), and [docs/ORRERY_SPEC.md](docs/ORRERY_SPEC.md).

Run the full test suite from the repository root with `.\.venv\Scripts\python.exe -m pytest` in the shared environment.

## Hackathon submission

WITNESS checks proposed changes to self-hosted Flagsmith targeting rules against
feature flag invariants. It uses Z3 to find a concrete identity that violates a
policy and replays that identity through the SDK engine and the live API
evaluator in the pending write transaction. If both confirm a violation in
enforcing mode, the gate rejects the write and rolls it back.

### M2 demo

With Python 3.12 or newer and Docker Compose available, run this command from
the repository root.

```powershell
python examples/demo_m2.py
```

The demo proposes a segment edit that would enable `admin_panel` for an
identity whose `role` is `"contractor"`. The request returns HTTP 409 with
the witness and both oracle observations. The demo checks that the write
rolled back and a new evaluation still returns the disabled flag. It prints
the location of redacted evidence under `runs/` and shuts down its isolated
Compose project, keeping the database volume.

### Limits and gate coverage

- The M2 policy covers string-valued roles. Missing and non-string roles are
  outside this demo's policy scope.
- A cycle in the environment's flag dependency graph yields UNKNOWN with reason
  `circular-flag-dependency`. The admission gate follows the invariant's
  UNKNOWN policy. Full cycle evaluation is deferred until after the hackathon.
  [Compiler scope](docs/COMPILER_PIPELINE.md#713-flag-dependencies)
- Aggregate confirmation for `split` and EXP-3 checks a reproducible pool
  of 1,000 identities using a fixed denominator rule and tolerance. The
  observations cover that pool. [Aggregate gate](reports/aggregate-confirmation/gate.json)
- G3 beyond the seven bounded fixtures, G5 beyond the tested confirmations,
  and G6 beyond the S2 demo writes are [unmeasured].
- G4 failed the clean-control requirement in the bounded benchmark. The
  full dual-oracle recall and false-violation rate are [unmeasured].
- G8 certificate byte equality is [unmeasured]. Three live denials returned
  the same certificate ID. The complete proof certificate artifact is pending.

The run reports record the measured release gate results.
[Continuation](reports/RUN_2026-11-28b.md) · [Previous run](reports/RUN_2026-11-28.md)

## Start the local demo

With Docker Compose and Python 3.12 installed, run this PowerShell command from a clean checkout.

```powershell
py -3.12 -m venv .venv; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\python.exe examples/bootstrap.py }
```

With `uv`, use `uv venv --python 3.12 .venv` in place of `py -3.12 -m venv .venv`. With an existing Python 3.12 `.venv`, run only `.\.venv\Scripts\python.exe examples/bootstrap.py`.

The script generates credentials in `.env`, waits for the stack, provisions Acme / Demo with feature versioning v2, and checks that the environment document returns HTTP 200 using the server-side key. The dashboard and API listen on `http://127.0.0.1:18000`.

This command stops the stack and keeps the database volume.

```powershell
docker compose --project-name flagsmith-witness --env-file .env -f deploy/compose.yml down
```

For a second checkout on the same machine, set `WITNESS_COMPOSE_PROJECT` to a unique Compose project name and `WITNESS_PORT` to an unused loopback port before running the setup command. Use that project name in the stop command.
