# WITNESS

WITNESS is a Toggle Wars project for self-hosted open-source Flagsmith. The pre-event planning notes are in [docs/MASTER_BLUEPRINT.md](docs/MASTER_BLUEPRINT.md), [docs/COMPILER_PIPELINE.md](docs/COMPILER_PIPELINE.md), and [docs/ORRERY_SPEC.md](docs/ORRERY_SPEC.md).

Run the full test suite from the repository root with `.\.venv\Scripts\python.exe -m pytest` in the shared environment.

For this submission, a cycle in the environment's flag dependency graph yields
UNKNOWN with reason `circular-flag-dependency`. The admission gate follows the
invariant's existing UNKNOWN policy. Full cycle evaluation is deferred until
after the hackathon. [Compiler scope](docs/COMPILER_PIPELINE.md#713-flag-dependencies)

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
