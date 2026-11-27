"""Run the S2 checks against the dedicated local Compose project."""

import argparse
import http.client
import json
import os
import secrets
import subprocess
from pathlib import Path

from bootstrap import ENV_FILE, ROOT, read_env, write_env

PROJECT = "flagsmith-witness-s2"
IMAGE = "witness-s2-flagsmith:2.295.2"
OUTPUT = ROOT / "reports" / "s2"
FIXTURE = ROOT / "runs" / "s2-fixture.json"
MIDDLEWARE = "witness_s2.middleware.DenyWrites"
SETTINGS_MODULE = "witness_s2.settings"
ADMIN_EMAIL = "s2-admin@example.invalid"
COMPOSE = [
    "docker", "compose", "--project-name", PROJECT, "--env-file", ".env",
    "-f", "deploy/compose.yml", "-f", "deploy/compose.s2.yml",
]


def compose(*args, gate="enabled", **kwargs):
    env = {key: value for key, value in os.environ.items() if key not in read_env()}
    env["WITNESS_S2_GATE"] = gate
    return subprocess.run([*COMPOSE, *args], cwd=ROOT, env=env, check=True, **kwargs)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    output = json.dumps(data, indent=2, sort_keys=True) + "\n"
    for name, value in read_env().items():
        if name != "WITNESS_PORT" and value:
            output = output.replace(value, f"<redacted:{name.lower()}>")
    path.write_text(output, encoding="utf-8", newline="\n")


def in_container(source):
    try:
        output = compose(
            "exec", "-T", "flagsmith", "python", "-", input=source,
            encoding="utf-8", capture_output=True, timeout=120,
        )
    except subprocess.CalledProcessError as error:
        lines = [line.strip() for line in error.stderr.splitlines() if 'File "<stdin>"' in line]
        detail = error.stderr.splitlines()[-1] if error.stderr else "unknown exception"
        raise RuntimeError(f"Container Python failed at {lines}: {detail.partition(':')[0]}") from None
    return json.loads(output.stdout.splitlines()[-1])


def port():
    return int(read_env()["WITNESS_PORT"])


def request(method, path, body=None, *, admin=False, sdk=False):
    headers = {"Content-Type": "application/json"}
    values = read_env()
    if admin:
        headers["Authorization"] = f"Token {values['S2_ADMIN_TOKEN']}"
    if sdk:
        headers["X-Environment-Key"] = values["FLAGSMITH_SERVER_KEY"]
    connection = http.client.HTTPConnection("127.0.0.1", port(), timeout=25)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = raw
        return {"status": response.status, "body": parsed, "witness_warning": response.getheader("X-Witness-Warnings")}
    finally:
        connection.close()


def prepare(selected_port, *, wait_timeout=300):
    if FIXTURE.exists():
        raise SystemExit("S2 fixture already exists. Run the remaining checks against that fixture.")
    values = read_env() if ENV_FILE.exists() else {}
    for name in ("POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET", "S2_ADMIN_PASSWORD"):
        if not values.get(name):
            values[name] = secrets.token_urlsafe(32)
    values["WITNESS_PORT"] = str(selected_port)
    write_env(values)

    compose("build", "flagsmith", timeout=300)
    compose("up", "-d", "--wait", "--wait-timeout", str(wait_timeout), timeout=wait_timeout + 30)
    # Measure queued rows before a worker can claim, update, or delete them.
    compose("stop", "flagsmith-task-processor", timeout=30)
    seed = Path(__file__).with_name("s2_seed.py").read_text(encoding="utf-8")
    result = in_container(f"admin_password = {values['S2_ADMIN_PASSWORD']!r}\n{seed}")
    values["FLAGSMITH_SERVER_KEY"] = result["server_key"]
    values["S2_ADMIN_TOKEN"] = result["admin_token"]
    write_env(values)
    fixture = result["fixture"]

    image_id = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE], cwd=ROOT, text=True,
    ).strip()
    public = result["metadata"]
    middleware = public["middleware"]
    health = request("GET", "/api/v1/environment-document/", sdk=True)
    admin = request("GET", fixture["cases"][0]["path"], admin=True)
    passed = (
        public["settings_module"] == SETTINGS_MODULE
        and public["versioning_v2"]
        and middleware.index(MIDDLEWARE) == middleware.index(
            "django.contrib.auth.middleware.AuthenticationMiddleware"
        ) + 1
        and middleware.index(MIDDLEWARE) < middleware.index("telemetry.middleware.ClientUsageLoggerMiddleware")
        and health["status"] == 200 and admin["status"] == 200
    )
    write_json(OUTPUT / "build.json", {
        **public, "image": IMAGE, "image_id": image_id, "project": PROJECT, "port": selected_port,
        "sdk_health_status": health["status"], "admin_health_status": admin["status"],
        "result": "PASS" if passed else "FAIL",
    })
    if not passed:
        raise SystemExit("FAIL S2 startup and health")
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(fixture, indent=2), encoding="utf-8")
    print(f"PASS derived image and local health on port {selected_port}", flush=True)


def read_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def database():
    return in_container("import django; django.setup()\nimport json\n"
                        "from witness_s2.evidence import snapshot\nprint(json.dumps(snapshot()))")


def rollback():
    for case in read_fixture()["cases"]:
        before = database()
        raw = request(case["method"], case["path"], case["body"], admin=True)
        after = database()
        changes = {
            group: [table for table, rows in tables.items() if rows != after["tables"][group][table]]
            for group, tables in before["tables"].items()
        }
        timestamp_diff = {
            pk: {"before": before["environment_updated_at"].get(pk), "after": after["environment_updated_at"].get(pk)}
            for pk in before["environment_updated_at"].keys() | after["environment_updated_at"].keys()
            if before["environment_updated_at"].get(pk) != after["environment_updated_at"].get(pk)
        }
        trace = raw["body"].get("probe", {}) if isinstance(raw["body"], dict) else {}
        passed = (raw["status"] == 409 and before == after
                  and 200 <= trace.get("upstream_status", 0) < 300
                  and bool(trace.get("pending_table_changes", {}).get("configuration")))
        write_json(OUTPUT / "rollback" / f"{case['name']}.json", {
            "case": case, "response": raw, "before": before, "after": after,
            "diff": {"tables": changes, "environment_updated_at": timestamp_diff},
            "result": "PASS" if passed else "FAIL",
        })
        print(f"{'PASS' if passed else 'FAIL'} {case['name']} HTTP {raw['status']}", flush=True)
        if not passed:
            raise SystemExit(f"Stopped after {case['name']}")


def oracle():
    artifact = OUTPUT / "rollback" / "segment-edit.json"
    denial = json.loads(artifact.read_text(encoding="utf-8"))["response"]["body"]
    witness = denial["witness"]
    sdk = request("POST", "/api/v1/identities/", {
        "identifier": witness["identifier"], "transient": True,
        "traits": [{"trait_key": key, "trait_value": value} for key, value in witness["traits"].items()],
    }, sdk=True)
    trace = denial["probe"]
    observations = denial["observed"]
    environment = str(read_fixture()["environment_id"])
    before = observations["oracle_b_before"][environment]["flags"]["admin_panel"]
    pending = observations["oracle_b_after"][environment]["flags"]["admin_panel"]
    remote = next((flag for flag in sdk["body"]["flags"] if flag["feature"]["name"] == "admin_panel"), None
                  ) if sdk["status"] == 200 else None
    passed = (
        trace["outer_atomic_active"] and trace["transaction_before"] == trace["transaction_after"]
        and before["value"] == "staff-access" and pending["value"] == "fallback-access"
        and remote is not None and remote["feature_state_value"] == before["value"]
    )
    write_json(OUTPUT / "oracle-b.json", {
        "result": "PASS" if passed else "FAIL", "witness": witness, "service": "evaluation.services.evaluate_identity",
        "atomic_active": trace["outer_atomic_active"], "transaction_before": trace["transaction_before"],
        "transaction_after": trace["transaction_after"], "oracle_b_before": before, "oracle_b_pending": pending,
        "after_rollback_http": sdk, "transaction_source": "rollback/segment-edit.json",
    })
    print(f"{'PASS' if passed else 'FAIL'} Oracle B inside the transaction")
    if not passed:
        raise SystemExit("Stopped after Oracle B check")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("prepare", "rollback", "oracle"))
    parser.add_argument("--port", type=int, default=18002)
    args = parser.parse_args()
    if args.check == "prepare":
        prepare(args.port)
    elif args.check == "rollback":
        rollback()
    else:
        oracle()


if __name__ == "__main__":
    main()
