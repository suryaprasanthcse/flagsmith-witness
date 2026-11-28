# WITNESS

WITNESS is a Toggle Wars project for self-hosted open-source Flagsmith.

The pre-event notes were written on 23 Nov 2026 and committed unchanged in
`e7e0e1c`. The files in `docs/` are the later versions edited during the event.
[Original master blueprint](../../blob/e7e0e1cc89442038805d4613ca865f997e3f0c47/docs/MASTER_BLUEPRINT.md) · [Original compiler pipeline](../../blob/e7e0e1cc89442038805d4613ca865f997e3f0c47/docs/COMPILER_PIPELINE.md) · [Original Orrery spec](../../blob/e7e0e1cc89442038805d4613ca865f997e3f0c47/docs/ORRERY_SPEC.md)

Run the full test suite from the repository root with `.\.venv\Scripts\python.exe -m pytest` in the shared environment.

## Hackathon submission

WITNESS checks proposed changes to self-hosted Flagsmith targeting rules against
feature flag invariants. It uses Z3 to find a concrete identity that violates a
policy and replays that identity through the SDK engine and the live API
evaluator in the pending write transaction. If both confirm a violation in
enforcing mode, the gate rejects the write and rolls it back.

### How this was built

OpenAI Codex wrote the code in separate Git worktrees. A Claude session verified
each run report and reran the test suite. As the human lead, I made every design
and scope decision. Those decisions are recorded in the project reports.
[Open questions](reports/OPEN_QUESTIONS.md) · [WP04 decisions list](reports/wp04/WP04_REPORT.md#decisions-from-the-human-lead-2026-11-26)

### M2 demo

With Python 3.12 or newer and Docker Compose available, run this command from
the repository root.

```powershell
python examples/demo_m2.py
```

The demo proposes a segment edit that would enable `admin_panel` for an
identity whose `role` is `"contractor"`. The request returns HTTP 409 with
the witness, both oracle observations and a canonical proof certificate.
The demo checks that the write rolled back and a new evaluation still returns
the disabled flag. Under `runs/`, it writes the certificate, a companion
timing report and the protected write payload. It shuts down its isolated
Compose project and retains the database volume. Add `--replays 3` to repeat
the denial and compare the three certificates byte for byte.

### Measured gates

| Gate | Result |
|---|---|
| G1 baseline | 1,000,000 generated, 998,942 compared, 1,058 refused, 0 disagreements. Sixteen reachable cells fell below the 1,000-observation coverage target. [Evidence](reports/run-2026-11-28b/g1-baseline.json) |
| G1 directed coverage | Passed. 1,000,000 generated, 999,417 compared, 583 refused, 0 disagreements. Every reachable cell met the 1,000-observation coverage target. [Evidence](reports/run-2026-11-28b/g1-directed.json) |
| G2 live API | Passed. All 10,000 SDK and transient HTTP results agreed across 200 configurations. [Evidence](reports/run-2026-11-28b/g2-final.json) |
| G4 planted faults | Failed. Both oracles confirmed 151 of 172 violating faults (87.79% recall against a 98% target), with 0 false VIOLATED results. The verifier proved 42 of 50 clean controls. Flagsmith rejected 12 F08 over-allocation fixtures at materialization. The live run used under-allocation splits totalling 90% for those fixtures, and those splits still violated the 50/50 invariant. All 8 DIVERGENT verdicts came from F12 stored-identity overrides. The SDK applied the override, and the API evaluator returned the default. [Evidence](reports/run-2026-11-28b/g4-live.json) · [Run report](reports/RUN_2026-11-28b.md) |
| G7 proof latency | The first run, alongside other gates, measured 2.034 s p95 and failed the 1.5 s limit. The isolated repeat passed at 0.379 s p95 across 160 invariants. All 41 HTTP confirmations in the isolated repeat agreed. [Evidence](reports/run-2026-11-28b/g7-isolated.json) · [Run report](reports/RUN_2026-11-28b.md) |
| G8 certificate equality | Passed. Three live HTTP 409 denials emitted byte-identical 1,726-byte certificates and rolled back across all 51 compared tables. [Evidence](reports/run-2026-11-28b/g8-live.json) |

G4 fault families, including F01–F15 (for example, F08 and F12), use a separate numbering scheme from the WP04 findings (F1–F9).

One finding was reported privately to Flagsmith on 28 Nov 2026; details are withheld until they respond.

### Scope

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

## License

Copyright 2026 Surya Prasanth R. Licensed under either of the [Apache License 2.0](LICENSE-APACHE) or the [MIT License](LICENSE-MIT), at your option.
