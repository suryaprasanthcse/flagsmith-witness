"""Start the isolated S3 trace image and prepare its synthetic dashboard fixtures."""

import json
import os
import secrets
import socket
import subprocess
from pathlib import Path

from bootstrap import ENV_FILE, ROOT, read_env, write_env

PROJECT = "flagsmith-witness-s3"
OUTPUT = ROOT / "reports" / "s3"
FIXTURE = ROOT / "runs" / "s3-fixture.json"
COMPOSE = ["docker", "compose", "--project-name", PROJECT, "--env-file", ".env",
           "-f", "deploy/compose.yml", "-f", "deploy/compose.s3.yml"]


def compose(*args, **kwargs):
    env = {name: value for name, value in os.environ.items() if name not in read_env()}
    return subprocess.run([*COMPOSE, *args], cwd=ROOT, env=env, check=True, **kwargs)


def in_container(source):
    try:
        result = compose("exec", "-T", "flagsmith", "python", "-", input=source,
                         encoding="utf-8", capture_output=True, timeout=100)
    except subprocess.CalledProcessError as error:
        detail = error.stderr.splitlines()[-1] if error.stderr else "unknown exception"
        raise RuntimeError(f"Container fixture setup failed: {detail.partition(':')[0]}") from None
    return json.loads(result.stdout.splitlines()[-1])


def write_capture(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    value = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    public = {"WITNESS_PORT", "S3_DASHBOARD_SDK_URL"}
    for name, secret in read_env().items():
        if name not in public and secret:
            value = value.replace(secret, f"<redacted:{name.lower()}>")
    path.write_text(value, encoding="utf-8", newline="\n")


def prepare(port):
    if FIXTURE.exists():
        raise SystemExit("S3 fixture exists. Keep fixtures and evidence for the current run.")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    values = read_env() if ENV_FILE.exists() else {}
    for name in ("POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET", "S2_ADMIN_PASSWORD"):
        if not values.get(name):
            values[name] = secrets.token_urlsafe(32)
    values["WITNESS_PORT"] = str(port)
    write_env(values)
    compose("build", "flagsmith", timeout=300)
    compose("up", "-d", "--wait", "--wait-timeout", "300", timeout=330)
    seed = Path(__file__).with_name("s2_seed.py").read_text(encoding="utf-8")
    seed = seed.replace('Organisation.objects.create(name="WITNESS S2")', 'Organisation.objects.create(name="WITNESS S3")')
    initial = in_container(f"admin_password = {values['S2_ADMIN_PASSWORD']!r}\n{seed}")
    fixture = initial["fixture"]
    extra = in_container(f"project_id = {fixture['project_id']}\n" + Path(__file__).with_name("s3_seed.py").read_text(encoding="utf-8"))
    values.update({
        "S3_ADMIN_TOKEN": initial["admin_token"], "FLAGSMITH_SERVER_KEY": initial["server_key"],
        "S3_DEMO_CLIENT_KEY": extra.pop("demo_key"), "S3_SIBLING_CLIENT_KEY": extra.pop("sibling_key"),
        "S3_DASHBOARD_CLIENT_KEY": extra.pop("dashboard_key"),
        "S3_DASHBOARD_SDK_URL": f"http://127.0.0.1:{port}/api/v1/",
    })
    write_env(values)
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "60", "flagsmith", timeout=90)
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    write_capture(FIXTURE, {**fixture, **extra})
    write_capture(OUTPUT / "fixture.json", {
        **extra, "project_id": fixture["project_id"], "segment_id": fixture["segment_id"],
        "environment_id": fixture["environment_id"], "versioning_v2": initial["metadata"]["versioning_v2"],
        "engine": initial["metadata"]["engine_version"], "settings_module": initial["metadata"]["settings_module"],
        "project": PROJECT, "port": port,
    })
    print(f"S3 fixture ready on loopback port {port}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18003)
    prepare(parser.parse_args().port)
