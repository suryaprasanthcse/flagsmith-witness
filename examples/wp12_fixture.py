"""Test-only verifier for the WP12 transaction and failure-mode checks."""

import json
import os
from pathlib import Path
import subprocess
import sys
from time import sleep

_EVALUATE_SDK = '''
import json
import sys
from flag_engine.engine import get_evaluation_result
from flagsmith.local_evaluation import LocalEvaluation
payload = json.load(sys.stdin)
witness = payload["witness"]
context, _ = LocalEvaluation.from_environment_document(payload["document"]).get_identity_context(
    witness["identifier"], witness["traits"],
)
flag = get_evaluation_result(context)["flags"]["admin_panel"]
print(json.dumps({
    "admin_panel": {"enabled": flag["enabled"], "value": flag["value"], "variant": flag["variant"],
                    "reason": flag["reason"].split(";", 1)[0]},
}))
'''


def verify(payload, timeout):
    control = json.loads(Path("/app/witness-gate-fixtures/wp12-control.json").read_text())
    case = control["case"]
    if case == "timeout":
        sleep(timeout + 0.03)
    if case in ("allow", "timeout"):
        return {"verdicts": [{"status": "PROVED"}]}
    invariant = {"id": "wp12-test", "description": "WP12 middleware fixture", "on_violation": "block"}
    if case == "block-unknown":
        return {"verdicts": [{"status": "UNKNOWN", "invariant": {**invariant, "on_unknown": "block"}}]}

    witness = {"identifier": "s2-staff", "traits": {"role": "staff"}}
    # The application image uses an older SDK. Keep the pinned local-evaluation
    # SDK in a separate process so Django keeps its installed dependencies.
    completed = subprocess.run(
        [sys.executable, "-c", _EVALUATE_SDK],
        input=json.dumps({"document": payload["after"], "witness": witness}),
        text=True, capture_output=True, timeout=timeout, check=False,
        env={**os.environ, "PYTHONPATH": "/app/witness-gate-fixtures/wp12-sdk"},
    )
    if completed.returncode:
        raise ValueError("Fixture SDK evaluation failed")
    flags = json.loads(completed.stdout)
    if case == "diverge":
        flags["admin_panel"]["value"] = "different observation"
    return {"verdicts": [{
        "status": "VIOLATED", "invariant": invariant, "witness": witness, "oracle_a": {"flags": flags},
        "certificate": "wp12-test-certificate", "region": "S2 fixture",
    }]}
