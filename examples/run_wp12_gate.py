"""Run the G6 save-time checks in the separate WP12 project."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
from time import monotonic

import run_s2 as s2
from bootstrap import ROOT, read_env

PROJECT = "flagsmith-witness-wp12-b"
COMPOSE = [
    "docker", "compose", "--project-name", PROJECT, "--env-file", ".env",
    "-f", "deploy/compose.yml", "-f", "deploy/compose.witness.yml", "-f", "deploy/compose.witness-test.yml",
]


def compose(*args, gate="enabled", **kwargs):
    values = read_env()
    env = {name: value for name, value in os.environ.items() if name not in values}
    env["WITNESS_GATE"] = gate
    return subprocess.run([*COMPOSE, *args], cwd=ROOT, env=env, check=True, **kwargs)


def control(case):
    path = ROOT / "runs" / "wp12-control.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"case": case}), encoding="utf-8")


def mode(value, *, create=False):
    source = f"""
import django
django.setup()
import json
from environments.models import Environment
from features.models import Feature
from projects.models import Project
if {create!r}:
    demo = Environment.objects.get(pk={s2.read_fixture()['environment_id']!r})
    project = Project.objects.create(organisation=demo.project.organisation, name="witness-control")
    control = Environment.objects.create(project=project, name="Control")
    flag = Feature.objects.create(project=project, name="witness_mode", initial_value={value!r},
                                  default_enabled=True, type="MULTIVARIATE")
else:
    control = Environment.objects.get(project__name="witness-control", name="Control")
    flag = Feature.objects.get(project=control.project, name="witness_mode")
    state = flag.feature_states.get(environment=control, feature_segment=None)
    stored = state.feature_state_value
    stored.set_value({value!r}, "string")
    stored.save()
print(json.dumps({{"mode_value": {value!r}}}))
"""
    return s2.in_container(source)


def replay():
    import flagsmith

    shutil.copytree(
        Path(flagsmith.__file__).parent, ROOT / "runs" / "wp12-sdk" / "flagsmith",
        dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"),
    )
    fixture = s2.read_fixture()
    cases = fixture["cases"]
    checks = []

    def request_case(case, policy, expected, *, residue, warning=None, expected_code=None):
        control(policy)
        before = s2.database()
        start = monotonic()
        response = s2.request(case["method"], case["path"], case["body"], admin=True)
        elapsed = round(monotonic() - start, 3)
        after = s2.database()
        body = response["body"]
        observed = body.get("observed", {}) if isinstance(body, dict) else {}
        confirms = bool(observed.get("oracle_a")) and observed["oracle_a"] == observed.get("oracle_b")
        evidence = {
            "case": case["name"], "fixture_verdict": policy, "http": response["status"],
            "expected_http": expected, "code": body.get("code") if isinstance(body, dict) else None,
            "warning": response.get("witness_warning"),
            "oracle_a_and_b_agree": confirms,
            "configuration_or_audit_changed": before != after, "seconds": elapsed,
        }
        evidence["passed"] = (
            response["status"] == expected
            and (before == after) == (not residue)
            and (warning is None or warning in (response.get("witness_warning") or ""))
            and (expected_code is None or evidence["code"] == expected_code)
            and (expected_code != "witness_violation" or confirms)
        )
        checks.append(evidence)
        s2.write_json(s2.OUTPUT / "s2-writes.json", {"checks": checks})
        if not evidence["passed"]:
            raise SystemExit(f"WP12 check {case['name']} {policy} failed with HTTP {response['status']}")

    for case in cases:
        request_case(case, "deny", 409, residue=False, expected_code="witness_violation")
    sample = deepcopy(cases[0])
    request_case(sample, "timeout", 503, residue=False, expected_code="witness_unavailable")
    request_case(sample, "block-unknown", 409, residue=False, expected_code="witness_unknown")
    sample["body"]["description"] = "WP12 divergence"
    request_case(sample, "diverge", 200, residue=True, warning="witness_divergent")
    mode("advisory")
    sample["body"]["description"] = "WP12 advisory"
    request_case(sample, "deny", 200, residue=True, warning="witness_violation")
    mode("off")
    sample["body"]["description"] = "WP12 off"
    request_case(sample, "deny", 200, residue=True)
    mode("enforcing")
    sample["body"]["description"] = "WP12 allow"
    request_case(sample, "allow", 200, residue=True)
    print(f"{len(checks)} S2 write and failure-mode checks passed")


def check_control_write():
    route = s2.in_container("""
import django
django.setup()
import json
from django.urls import reverse
from projects.models import Project
project = Project.objects.get(name="witness-control")
print(json.dumps(reverse("api-v1:projects:project-detail", args=[project.pk])))
""")
    control("timeout")
    response = s2.request("PATCH", route, {"name": "witness-control"}, admin=True)
    passed = response["status"] == 200 and response["witness_warning"] is None
    s2.write_json(s2.OUTPUT / "control-write.json", {"http": response["status"], "passed": passed})
    print(f"Control project write HTTP {response['status']}")
    if not passed:
        raise SystemExit("The control project write did not bypass the gate")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "writes", "latency", "control"))
    parser.add_argument("--port", type=int, default=18128)
    args = parser.parse_args()
    s2.PROJECT = PROJECT
    s2.IMAGE = "witness-gate-flagsmith:2.295.2"
    s2.MIDDLEWARE = "witness_admission.middleware.AdmissionGate"
    s2.SETTINGS_MODULE = "witness_admission.settings"
    s2.OUTPUT = ROOT / "reports" / "wp12"
    s2.FIXTURE = ROOT / "runs" / "wp12-fixture.json"
    s2.compose = compose
    if args.stage == "prepare":
        control("allow")
        s2.prepare(args.port)
        mode("enforcing", create=True)
    elif args.stage == "writes":
        replay()
    elif args.stage == "control":
        check_control_write()
    else:
        from s2_benchmark import benchmark

        benchmark()


if __name__ == "__main__":
    main()
