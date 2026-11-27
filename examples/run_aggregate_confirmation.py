"""Measure §7.3.1 with the SDK engine and the pinned transaction-local API mapper."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from bootstrap import COMPOSE, ROOT, read_env

sys.path.insert(0, str(ROOT))

from compiler.extractor import extract_http
from compiler.ir import load_environment
from orrery.aggregate import make_pool, replay
from orrery.confirmation import local_oracle
from sidecar.verify import _finish_aggregate

_BATCH = '''
import json
import sys
import django
django.setup()
from django.db import transaction
from environments.models import Environment
request = json.load(sys.stdin)
with transaction.atomic():
    env = Environment.objects.get(pk=request["environment"])
    result = aggregate_observations(env, request["identifiers"], request["traits"], None)
    result["inside_atomic"] = transaction.get_connection().in_atomic_block
    transaction.set_rollback(True)
print(json.dumps(result))
'''


def container_python(source, input_text=""):
    completed = subprocess.run(
        [*COMPOSE, "exec", "-T", "flagsmith", "python", "-c", source],
        cwd=ROOT, capture_output=True, text=True, input=input_text, timeout=120,
    )
    if completed.returncode:
        line = completed.stderr.splitlines()[-1] if completed.stderr else ""
        allowed = ("Experiment fixture create HTTP", "Experiment fixture start HTTP")
        details = line.partition(": ")[2] if any(token in line for token in allowed) else line.partition(":")[0]
        raise RuntimeError(f"Aggregate fixture process failed ({details})")
    return json.loads(completed.stdout.splitlines()[-1])


def main():
    started = perf_counter()
    fixture = container_python(Path(__file__).with_name("aggregate_fixture.py").read_text(encoding="utf-8"))
    document = extract_http("http://127.0.0.1:" + os.environ["WITNESS_PORT"], read_env()["FLAGSMITH_SERVER_KEY"])
    environment = load_environment(document)
    oracle_a = local_oracle(document)
    source = (ROOT / "admission/gate/oracles.py").read_text(encoding="utf-8")
    container_source = "import django\ndjango.setup()\n" + source + "\n" + _BATCH
    evidence = []
    for item in fixture["fixtures"]:
        experiment = next((entry for entry in environment.experiments if entry.id == item["experiment"]), None)
        if item["kind"] == "EXP-3" and experiment is None:
            raise RuntimeError("Aggregate fixture lacks a materialized rollout annotation")
        pool = make_pool(environment, item["feature"], {}, {"blue": 50, "green": 50}, 0.5, experiment=experiment)
        print(f"{item['kind']} {'drift' if item['drift'] else 'clean'} pool {pool.sha256}", flush=True)
        first = replay(pool, oracle_a)
        request = {"environment": fixture["environment_id"], "identifiers": pool.identifiers, "traits": pool.traits}
        second = container_python(container_source, json.dumps(request))
        if second["reason"] or not second["inside_atomic"]:
            result = {"status": "UNKNOWN", "reason": second["reason"] or "transaction missing"}
        else:
            result = _finish_aggregate({
                "pool": asdict(pool), "first": asdict(first), "oracle_b": second["observations"],
            })["aggregate"]
        expected = "VIOLATED" if item["drift"] else "NOT_CONFIRMED"
        evidence.append({**item, **result, "expected_status": expected, "passed": result["status"] == expected})
        print(f"  {result['status']}", flush=True)
    output = ROOT / "reports" / "aggregate-confirmation" / "gate.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"fixtures": evidence, "seconds": round(perf_counter() - started, 3)},
                                 indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return int(not all(item["passed"] for item in evidence))


if __name__ == "__main__":
    raise SystemExit(main())
