"""Measure document/SDK versus the transient-identity HTTP API."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import http.client
from importlib.metadata import version
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from time import monotonic
from traceback import extract_tb
from types import SimpleNamespace
from uuid import uuid4

import bootstrap

sys.path.insert(0, str(bootstrap.ROOT))

from compiler.canonical import canonicalize
from orrery.confirmation import local_oracle, remote_oracle

CONFIGURATIONS = 200
IDENTITIES = 50
PROJECT_SIZE = 10
RULES = (
    ("EQUAL", "staff", ("staff", "partner", "visitor", None)),
    ("NOT_EQUAL", "visitor", ("staff", "partner", "visitor", None)),
    ("IN", "staff,partner", ("staff", "partner", "visitor", "", None)),
    ("CONTAINS", "aff", ("staff", "affiliate", "visitor", "", None)),
    ("GREATER_THAN", "10", (-1, 0, 10, 11, 100, "11", None)),
    ("MODULO", "4|1", (-1, 0, 1, 4, 5, "5", None)),
    ("REGEX", "^(staff|partner)$", ("staff", "partner", "visitor", "staff2", None)),
    ("IS_SET", None, ("staff", "", False, 0, None)),
)

SEED_ADMIN = """
import django
django.setup()
import json
from django.conf import settings
from organisations.models import Organisation, OrganisationRole, UserOrganisation
from rest_framework.authtoken.models import Token
from users.models import FFAdminUser
org, _ = Organisation.objects.get_or_create(name="WITNESS G2")
user, _ = FFAdminUser.objects.get_or_create(email="g2-admin@example.invalid")
UserOrganisation.objects.get_or_create(user=user, organisation=org, defaults={"role": OrganisationRole.ADMIN})
token, _ = Token.objects.get_or_create(user=user)
names = ("CACHE_FLAGS_SECONDS", "CACHE_ENVIRONMENT_DOCUMENT_SECONDS", "GET_IDENTITIES_ENDPOINT_CACHE_SECONDS",
         "DJANGO_DB_CONN_MAX_AGE")
runtime = {name: getattr(settings, name) for name in names}
runtime["CONN_MAX_AGE"] = settings.DATABASES["default"]["CONN_MAX_AGE"]
print(json.dumps({"organisation": org.id, "token": token.key,
                  "runtime": runtime}))
"""


def request_json(port, operation, method, path, expected, *, body=None, token=None, key=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Token " + token
    if key:
        headers["X-Environment-Key"] = key
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.request(method, "/api/v1" + path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        raw = response.read()
        if response.status != expected:
            fields = []
            if response.status == 400:
                try:
                    payload = json.loads(raw)
                    if isinstance(payload, dict):
                        fields = sorted(payload)
                except (ValueError, TypeError):
                    pass
            raise RuntimeError(f"{operation}: HTTP {response.status}; validation fields {fields}")
        return json.loads(raw) if raw else None
    finally:
        connection.close()


def fixture(admin, project, serial, rules, progress):
    operator, constant, _ = rules
    feature = admin("create feature", "POST", f"/projects/{project}/features/", 201,
                    {"name": f"sample_{serial:03}", "initial_value": "default", "default_enabled": False})
    condition = {"operator": operator, "property": "audience", "value": constant}
    segment = admin("create segment", "POST", f"/projects/{project}/segments/", 201,
                   {"name": f"audience-{serial:03}", "rules": [{"type": "ALL", "conditions": [], "rules": [
                       {"type": "ALL", "conditions": [condition], "rules": []},
                   ]}]})
    environment = admin("create environment", "POST", "/environments/", 201,
                        {"name": f"g2-{serial:03}", "project": project})
    slug = f"/environments/{environment['api_key']}"
    progress.append(slug)
    key = admin("create server key", "POST", f"{slug}/api-keys/", 201, {"name": "Live parity"})
    state = {
        "feature_segment": {"segment": segment["id"]}, "enabled": True,
        "feature_state_value": {"string_value": f"cohort-{serial:03}", "value_type": "unicode"},
    }
    if environment["use_v2_feature_versioning"]:
        version_path = f"/environments/{environment['id']}/features/{feature['id']}/versions/"
        admin("create v2 override", "POST", version_path, 201,
              {"feature_states_to_create": [state], "publish_immediately": True})
    else:
        admin("create v1 override", "POST", f"{slug}/features/{feature['id']}/create-segment-override/", 201, state)
    return key["key"], feature["name"]


def measure(port, credentials, report, save, configurations):
    def admin(operation, method, path, expected, body=None):
        return request_json(port, operation, method, path, expected, body=body, token=credentials["token"])

    examples = {}
    outcomes = Counter()
    for first in range(0, configurations, PROJECT_SIZE):
        project = admin("create project", "POST", "/projects/", 201,
                        {"name": f"Live parity {first // PROJECT_SIZE:02}", "organisation": credentials["organisation"]})["id"]
        environments = []
        try:
            for serial in range(first, min(first + PROJECT_SIZE, configurations)):
                rules = RULES[serial % len(RULES)]
                key, name = fixture(admin, project, serial, rules, environments)
                document = request_json(port, "fetch environment document", "GET", "/environment-document/", 200, key=key)
                if not any(override["feature"]["name"] == name
                           for segment in document["project"]["segments"] for override in segment["feature_states"]):
                    raise RuntimeError("published override missing from SDK document")
                local = local_oracle(document)
                remote = remote_oracle(f"http://127.0.0.1:{port}", key, timeout=20.0)
                report["configurations"] += 1
                operator, constant, values = rules

                def person(index):
                    value = values[index % len(values)]
                    traits = {} if value is None else {"audience": value}
                    identifier = f"g2-{serial:03}-person-{index:02}"
                    return SimpleNamespace(identifier=identifier, traits=traits)

                people = tuple(person(index) for index in range(IDENTITIES))
                with ThreadPoolExecutor(max_workers=6) as pool:
                    observations = list(pool.map(remote, people))
                for witness, b in zip(people, observations, strict=True):
                    a = local(witness)
                    report["evaluations"] += 1
                    if a.flags is not None and b.http_status == 200 and canonicalize(a.flags) == canonicalize(b.flags):
                        outcomes["agree"] += 1
                        continue
                    outcomes["unexplained"] += 1
                    local_flag = None if a.flags is None else a.flags.get(name)
                    api_flag = None if b.flags is None else b.flags.get(name)
                    signature = json.dumps([operator, a.raises, b.http_status, local_flag, api_flag], sort_keys=True)
                    if signature not in examples:
                        examples[signature] = {
                            "configuration": serial, "operator": operator, "constant": constant,
                            "witness": vars(witness),
                            "oracle_e": {"flag": local_flag, "raises": a.raises},
                            "oracle_a": {"flag": api_flag, "http_status": b.http_status},
                        }
                report.update(outcomes=dict(outcomes), disagreements=list(examples.values()))
                save()
        finally:
            for slug in environments:
                admin("delete environment", "DELETE", slug + "/", 204)
            admin("delete project", "DELETE", f"/projects/{project}/", 204)
        print(json.dumps({k: report[k] for k in ("configurations", "evaluations", "outcomes")}), flush=True)


def reproduce(port, credentials, cases):
    def admin(operation, method, path, expected, body=None):
        return request_json(port, operation, method, path, expected, body=body, token=credentials["token"])

    replays = []
    for case in cases:
        serial = case["configuration"]
        project = admin("create reproduction project", "POST", "/projects/", 201,
                        {"name": f"Live parity reproduction {serial:03}", "organisation": credentials["organisation"]})["id"]
        environments = []
        try:
            key, name = fixture(admin, project, serial, RULES[serial % len(RULES)], environments)
            doc = request_json(port, "fetch reproduction document", "GET", "/environment-document/", 200, key=key)
            witness = SimpleNamespace(**case["witness"])
            oracle_e = local_oracle(doc)(witness)
            oracle_a = remote_oracle(f"http://127.0.0.1:{port}", key, timeout=20.0)
            replays.append({"fixture": serial, "operator": case["operator"], "constant": case["constant"],
                            "witness": case["witness"], "features": len(doc["feature_states"]),
                            "segments": len(doc["project"]["segments"]), "oracle_e": oracle_e.flags[name],
                            "oracle_a": [{"http_status": observed.http_status,
                                          "flag": None if observed.flags is None else observed.flags.get(name)}
                                         for observed in (oracle_a(witness) for _ in range(5))]})
        finally:
            for slug in environments:
                admin("delete reproduction environment", "DELETE", slug + "/", 204)
            admin("delete reproduction project", "DELETE", f"/projects/{project}/", 204)
    return replays


def run(output, configurations, run_id=None, diagnose=None):
    project = f"flagsmith-witness-g2-{run_id or uuid4().hex[:10]}"
    state = bootstrap.ROOT / "runs" / project
    state.mkdir(parents=True, exist_ok=run_id is not None)
    bootstrap.ENV_FILE = state / ".env"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    values = bootstrap.read_env() if run_id else {name: secrets.token_urlsafe(32) for name in (
        "POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET",
    )}
    values["WITNESS_PORT"] = str(port)
    bootstrap.write_env(values)
    subprocess_env = {k: v for k, v in os.environ.items() if k not in values}
    command = ["docker", "compose", "--project-name", project, "--env-file", str(bootstrap.ENV_FILE),
               "-f", "deploy/compose.yml", "-f", "deploy/compose.g2.yml"]

    def compose(*args, **kwargs):
        return subprocess.run([*command, *args], cwd=bootstrap.ROOT, env=subprocess_env, check=True, **kwargs)

    output.parent.mkdir(parents=True, exist_ok=True)
    start = monotonic()
    report = {"status": "RUNNING", "project": project, "port": port,
              "configurations": 0, "evaluations": 0, "required_configurations": CONFIGURATIONS,
              "required_evaluations": CONFIGURATIONS * IDENTITIES, "sdk": version("flagsmith"),
              "engine": version("flagsmith-flag-engine"), "flagsmith": "2.295.2"}
    safe_values = list(values.values())

    def save():
        draft = output.with_suffix(".next.json")
        capture = json.dumps({**report, "elapsed_seconds": round(monotonic() - start, 3)},
                             sort_keys=True, indent=2)
        for value in safe_values:
            if len(value) > 12:
                capture = capture.replace(value, "<redacted>")
        with draft.open("w", encoding="utf-8") as stream:
            stream.write(capture + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        draft.replace(output)

    save()
    try:
        compose("up", "-d", "--wait", "--wait-timeout", "600", timeout=630)
        ready = compose("exec", "-T", "flagsmith", "python", "-", input=SEED_ADMIN,
                        capture_output=True, text=True, timeout=45)
        credentials = json.loads(ready.stdout.splitlines()[-1])
        safe_values.append(credentials["token"])
        report["runtime"] = credentials["runtime"]
        if not report["runtime"] or any(report["runtime"].values()):
            raise RuntimeError("The G2 caches and retained database connections must be disabled")
        if diagnose:
            cases = json.loads(diagnose.read_text(encoding="utf-8"))["disagreements"]
            report["reproductions"] = reproduce(port, credentials, cases)
            report["reproductions_agree"] = bool(report["reproductions"]) and all(
                reading["http_status"] == 200 and reading["flag"] == row["oracle_e"]
                for row in report["reproductions"] for reading in row["oracle_a"]
            )
            save()
        measure(port, credentials, report, save, configurations)
        if (report["outcomes"].get("agree") != configurations * IDENTITIES
                or diagnose and not report["reproductions_agree"]):
            report["status"] = "FAIL"
        else:
            report["status"] = "PILOT" if configurations < CONFIGURATIONS else "PASS"
    except Exception as error:
        report.update(status="INCOMPLETE", error=type(error).__name__,
                      frames=[{"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                              for frame in extract_tb(error.__traceback__)])
        if isinstance(error, RuntimeError):
            report["detail"] = str(error)
        if isinstance(error, subprocess.CalledProcessError):
            report["exit_status"] = error.returncode
    finally:
        try:
            compose("down", timeout=120)
            report["compose_down"] = True
        finally:
            save()
    print(json.dumps({key: report[key] for key in ("status", "configurations", "evaluations")}))
    return report["status"] in ("PASS", "PILOT")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--run-id")
    parser.add_argument("--diagnose", type=Path)
    args = parser.parse_args()
    if args.run_id and (len(args.run_id) != 10 or any(c not in "0123456789abcdef" for c in args.run_id)):
        parser.error("run ID must be ten lowercase hexadecimal characters")
    raise SystemExit(int(not run(args.output, 1 if args.pilot else CONFIGURATIONS, args.run_id, args.diagnose)))
