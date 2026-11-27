"""Measure the first end-to-end denial on the merged builder branch."""

import argparse
import json
import os
import subprocess
import sys
from hashlib import sha256
from time import monotonic

import bootstrap
import run_s2 as s2
from bootstrap import ROOT, read_env

sys.path.insert(0, str(ROOT))
from compiler.canonical import canonical_hash, canonicalize

PROJECT = "flagsmith-witness-m2-b"
COMPOSE_FILES = [
    "-f", "deploy/compose.yml", "-f", "deploy/compose.witness.yml", "-f", "deploy/compose.m2.yml",
]
POLICY = {
    "id": "m2-admin-panel-staff-only",
    "description": "Only staff identities can receive the admin panel",
    "kind": "always", "environments": ["Demo"], "paths": "api",
    "within": "trait(role) is string",
    "expr": 'enabled(admin_panel) implies trait(role) == "staff"',
}


def compose(*args, gate="enabled", **kwargs):
    settings = read_env()
    env = {name: value for name, value in os.environ.items() if name not in settings}
    env["WITNESS_GATE"] = gate
    if args == ("build", "flagsmith"):
        args = (*args, "witness")
    command = [
        "docker", "compose", "--project-name", PROJECT, "--env-file", str(bootstrap.ENV_FILE), *COMPOSE_FILES,
    ]
    return subprocess.run([*command, *args], cwd=ROOT, env=env, check=True, **kwargs)


def setup(port, config=None):
    config = config or ROOT / "runs" / "m2-invariants.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps([POLICY], indent=2), encoding="utf-8")
    s2.prepare(port, wait_timeout=600)
    from run_wp12_gate import mode

    mode("enforcing", create=True)


def sdk_flag(identifier, traits):
    response = s2.request("POST", "/api/v1/identities/", {
        "identifier": identifier, "transient": True,
        "traits": [{"trait_key": key, "trait_value": value} for key, value in traits.items()],
    }, sdk=True)
    if response["status"] != 200:
        return response["status"], None
    observed = next(flag for flag in response["body"]["flags"] if flag["feature"]["name"] == "admin_panel")
    return response["status"], {"enabled": observed["enabled"], "value": observed["feature_state_value"]}


def replay():
    scenario = next(case for case in s2.read_fixture()["cases"] if case["name"] == "segment-edit")
    baseline_status, baseline = sdk_flag("m2-baseline", {"role": "contractor"})
    before = s2.database()
    tick = monotonic()
    response = s2.request(scenario["method"], scenario["path"], scenario["body"], admin=True)
    seconds = round(monotonic() - tick, 3)
    after = s2.database()
    body = response["body"] if isinstance(response["body"], dict) else {}
    witness = body.get("witness")
    observed = body.get("observed") or {}
    if witness:
        after_status, committed = sdk_flag(witness["identifier"], witness["traits"])
    else:
        after_status, committed = None, None
    a, b = observed.get("oracle_a"), observed.get("oracle_b")
    before_document = s2.request("GET", "/api/v1/environment-document/", sdk=True)
    target = a["flags"]["admin_panel"] if a and "flags" in a else None
    certificate = body.get("certificate")
    proof = body.get("proof_certificate")
    proof_run = body.get("proof_run")
    dual = a is not None and a == b
    artifact_sha256 = None
    if isinstance(proof, dict) and proof.get("id") == certificate:
        unsigned = {key: value for key, value in proof.items() if key != "id"}
        records = proof.get("verdicts") or []
        if (canonical_hash(unsigned) == certificate and len(records) == 1
                and records[0]["verdict"] == "VIOLATED" and records[0]["witness"] == witness
                and records[0]["oracle_a"] == a and records[0]["oracle_b"] == b
                and proof["replay"]["command"][-1] == "<flagsmith-url>" + scenario["path"]
                and isinstance(proof_run, dict) and proof_run.get("certificate") == certificate
                and len(proof_run.get("invariants", [])) == 1):
            certificate_bytes = canonicalize(proof)
            s2.OUTPUT.mkdir(parents=True, exist_ok=True)
            draft = s2.OUTPUT / "certificate.next.json"
            with draft.open("wb") as stream:
                stream.write(certificate_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            draft.replace(s2.OUTPUT / "certificate.json")
            s2.write_json(s2.OUTPUT / "proof-run.json", proof_run)
            s2.write_json(s2.OUTPUT / "protected-write.json", scenario["body"])
            artifact_sha256 = sha256(certificate_bytes).hexdigest()
    verdict = {
        "http_status": response["status"], "code": body.get("code"), "mode": body.get("mode"),
        "invariant_id": (body.get("invariant") or {}).get("id"),
        "witness": witness, "observed": observed, "certificate": certificate,
        "certificate_bytes_sha256": artifact_sha256,
        "rolled_back": before == after, "database_tables_compared": sum(len(items) for items in before["tables"].values()),
        "baseline_http": baseline_status, "baseline_observed": baseline,
        "after_http": after_status, "after_observed": committed, "document_http": before_document["status"],
        "seconds": seconds, "both_oracles_confirmed": dual,
    }
    verdict["passed"] = (
        response["status"] == 409 and verdict["code"] == "witness_violation" and verdict["mode"] == "enforcing"
        and verdict["invariant_id"] == POLICY["id"] and dual and target and target["enabled"]
        and witness and witness["traits"] == {"role": "contractor"}
        and bool(artifact_sha256)
        and verdict["rolled_back"] and baseline_status == after_status == before_document["status"] == 200
        and baseline == committed and baseline is not None and not baseline["enabled"]
    )
    verdict["passed"] = bool(verdict["passed"])
    s2.write_json(s2.OUTPUT / "denial.json", verdict)
    print(json.dumps({key: verdict[key] for key in ("http_status", "code", "both_oracles_confirmed", "rolled_back", "passed")}))
    return 0 if verdict["passed"] else 1


def configure(*, output, fixture):
    s2.PROJECT = PROJECT
    s2.IMAGE = "witness-gate-flagsmith:2.295.2"
    s2.MIDDLEWARE = "witness_admission.middleware.AdmissionGate"
    s2.SETTINGS_MODULE = "witness_admission.settings"
    s2.OUTPUT = output
    s2.FIXTURE = fixture
    s2.compose = compose


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "replay"))
    parser.add_argument("--port", type=int, default=18129)
    args = parser.parse_args()
    configure(output=ROOT / "reports" / "run-2026-11-27b" / "m2",
              fixture=ROOT / "runs" / "m2-fixture.json")
    if args.stage == "prepare":
        setup(args.port)
        return 0
    return replay()


if __name__ == "__main__":
    raise SystemExit(main())
