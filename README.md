# WITNESS

WITNESS is a Toggle Wars project for self-hosted open-source Flagsmith. The pre-event planning notes are in [docs/MASTER_BLUEPRINT.md](docs/MASTER_BLUEPRINT.md), [docs/COMPILER_PIPELINE.md](docs/COMPILER_PIPELINE.md), and [docs/ORRERY_SPEC.md](docs/ORRERY_SPEC.md).

## Start the local demo

With Docker Compose and Python 3.12 installed, run this PowerShell command from a clean checkout:

```powershell
py -3.12 -m venv .venv; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\python.exe examples/bootstrap.py }
```

With an existing Python 3.12 `.venv`, run `.\.venv\Scripts\python.exe examples/bootstrap.py`. The script generates credentials in `.env`, waits for the stack, provisions Acme / Demo with feature versioning v2, and checks that the environment document returns HTTP 200 using the server-side key. The dashboard and API listen on `http://127.0.0.1:18000`.

Stop the stack and keep the database volume:

```powershell
docker compose --project-name flagsmith-witness --env-file .env -f deploy/compose.yml down
```
