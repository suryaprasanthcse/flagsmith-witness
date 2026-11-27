"""Start Compose, provision the demo, and verify the SDK document endpoint."""

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
BASE_URL = f"http://127.0.0.1:{os.environ.get('WITNESS_PORT', '18000')}/api/v1"
COMPOSE = [
    "docker", "compose", "--project-name", os.environ.get("WITNESS_COMPOSE_PROJECT", "flagsmith-witness"),
    "--env-file", ".env",
    "-f", "deploy/compose.yml",
]


def read_env():
    return {
        key: value for line in ENV_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
        for key, _, value in [line.partition("=")]
    }


def write_env(values):
    temporary = ENV_FILE.with_suffix(".env.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.writelines(f"{key}={value}\n" for key, value in values.items())
    temporary.replace(ENV_FILE)


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Run this script with Python 3.12 in .venv")

    values = read_env() if ENV_FILE.exists() else {}
    for key in ("POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET"):
        if not values.get(key):
            values[key] = secrets.token_urlsafe(32)
    write_env(values)

    # Compose inherits the shell environment ahead of --env-file. Use the local file.
    process_env = {key: value for key, value in os.environ.items() if key not in values}
    subprocess.run(
        [*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "300"],
        cwd=ROOT, env=process_env, check=True,
    )
    setup = subprocess.run(
        [*COMPOSE, "exec", "-T", "flagsmith", "python", "-"],
        cwd=ROOT, env=process_env, input=Path(__file__).with_name("bootstrap_demo.py").read_text(),
        capture_output=True, text=True,
    )
    if setup.returncode:
        raise SystemExit(f"Demo provisioning failed (exit {setup.returncode})")
    demo = json.loads(setup.stdout.splitlines()[-1])
    values["FLAGSMITH_SERVER_KEY"] = demo["server_key"]
    write_env(values)

    request = Request(
        f"{BASE_URL}/environment-document/",
        headers={"X-Environment-Key": demo["server_key"]},
    )
    try:
        with urlopen(request, timeout=20) as response:
            document = json.load(response)
            if (response.status != 200 or document.get("name") != "Demo"
                    or document.get("project", {}).get("name") != "Acme"):
                raise SystemExit("Demo environment document health check failed")
    except URLError as error:
        raise SystemExit(f"Demo environment document health check failed ({type(error).__name__})") from None

    print(f"Acme / Demo v2 ready. Environment document HTTP 200. Engine {demo['engine_version']}.")


if __name__ == "__main__":
    main()
