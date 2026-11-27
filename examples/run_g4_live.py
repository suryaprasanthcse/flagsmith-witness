"""Replay G4 with the SDK engine and the live, transaction-local API mapper."""

import argparse
from collections import Counter
from importlib.metadata import version
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from time import perf_counter
from uuid import uuid4

import bootstrap

sys.path.insert(0, str(bootstrap.ROOT))
from compiler.canonical import canonical_hash
from compiler.environment import compile_environment
from compiler.ir import load_environment
from orrery.run_g1_full import _atomic_report
from orrery.run_g4_bounded import COUNTS, fault, label
from sidecar.verify import _finish_aggregate, _verify_rule

GROUP_SIZE = 10
PAYLOAD_BOUNDARY = "\n# G4 request follows\n"
LOADER = (
    "import sys; "
    f"source, request = sys.stdin.read().split({PAYLOAD_BOUNDARY!r}, 1); "
    "sys.argv = ['g4', request]; exec(compile(source, '<g4>', 'exec'))"
)
ORACLE_B = """
import json
import sys
import django
django.setup()
from django.db import transaction
from environments.models import Environment
from witness_admission.oracles import aggregate_observations, confirm

results = []
for row in json.loads(sys.argv[1]):
    try:
        with transaction.atomic():
            environment = Environment.objects.get(pk=row["environment"])
            if "pool" in row:
                pool = row["pool"]
                result = aggregate_observations(environment, pool["identifiers"], pool["traits"], None)
            else:
                matches, observation = confirm(environment, row["witness"], row["oracle_a"])
                result = {"matches": matches, "oracle_b": observation}
    except Exception as error:
        result = {"error": type(error).__name__}
    results.append(result)
print(json.dumps(results))
"""


def shape(document):
    """Check that the native snapshot still represents the planted configuration."""
    environment = load_environment(document)
    names = {segment.key: segment.name for segment in environment.segments}

    def rules(items):
        return [(rule.type, [(c.operator, c.property, c.value) for c in rule.conditions], rules(rule.rules))
                for rule in items]

    def payload(value):
        variants = sorted(value.variants, key=lambda item: item.priority)
        return value.enabled, value.value, [(item.key, item.value, item.weight) for item in variants]

    return (
        environment.use_identity_composite_key_for_hashing,
        {row.name: rules(row.rules) for row in environment.segments},
        {item.name: (payload(item.default), {names[row.segment]: (row.priority, payload(row.payload))
                                             for row in item.overrides}) for item in environment.features},
        {identity.identifier: {name: payload(value) for name, value in identity.features.items()}
         for identity in environment.identity_overrides},
    )


def measure(items, in_container, seed_source):
    fixtures = [fault(number, serial, mutant) for number, serial, mutant in items]
    for (number, _, mutant), (document, _, _, _) in zip(items, fixtures, strict=True):
        if number == 8 and mutant:
            # Flagsmith rejects sums above 100. Plant two-variant drift with a
            # total of 90 on the live path, preserving the blue weight and target.
            blue, green = document["feature_states"][0]["multivariate_feature_state_values"]
            green["percentage_allocation"] = 90 - blue["percentage_allocation"]
    seeded = in_container(seed_source, [fixture[0] for fixture in fixtures])
    rows, checks, requests = [], [], []
    for row_info, fixture, live in zip(items, fixtures, seeded, strict=True):
        number, _, mutant = row_info
        expected, invariant, domains, anchor = fixture
        row = {"id": invariant["id"], "mutant": mutant}
        if number == 8 and mutant:
            row["fixture_adjustment"] = "two configured variant weights sum to 90 percent on the live path"
        rows.append(row)
        if "error" in live:
            row.update(status="UNKNOWN", reason="fixture materialization", error=live["error"])
            continue
        document = live["document"]
        live_shape, expected_shape = shape(document), shape(expected)
        if live_shape != expected_shape:
            sections = ("composite hashing", "segments", "features", "identity overrides")
            row.update(status="UNKNOWN", reason="live fixture shape mismatch",
                       live_document_sha256=canonical_hash(document),
                       mismatch=[section for section, a, b in zip(sections, live_shape, expected_shape, strict=True)
                                 if a != b])
            if "features" in row["mismatch"]:
                row["feature_shape"] = {"expected": expected_shape[2], "live": live_shape[2]}
            continue

        compiled = compile_environment(document, path="api")
        if anchor:
            if number in (8, 18):
                anchor = compiled.features["f"].default.key
            else:
                name = next(segment["name"] for segment in expected["project"]["segments"]
                            if str(segment["id"]) == anchor)
                anchor = next(str(segment["id"]) for segment in document["project"]["segments"]
                              if segment["name"] == name)
        row.update(bounded_engine=label(document, invariant, domains, anchor),
                   live_document_sha256=canonical_hash(document))
        found = _verify_rule(compiled, document, invariant, "api")
        row.update(status=found["status"], reason=found.get("reason"))
        if found["status"] == "AGGREGATE":
            requests.append({"environment": live["environment"], "pool": found["aggregate"]["pool"]})
            checks.append((row, found))
        elif found["status"] == "CANDIDATE":
            requests.append({"environment": live["environment"], "witness": found["witness"], "oracle_a": found["oracle_a"]})
            checks.append((row, found))

    if not requests:
        return rows
    replays = in_container(ORACLE_B, requests)
    for (row, finding), observed in zip(checks, replays, strict=True):
        row["oracle_b_attempted"] = True
        if "error" in observed or observed.get("reason"):
            row.update(status="UNKNOWN", reason=observed.get("reason") or observed["error"])
        elif finding["status"] == "AGGREGATE":
            result = _finish_aggregate({**finding["aggregate"], "oracle_b": observed["observations"]})["aggregate"]
            row.update(**result)
        else:
            row.update(status="VIOLATED" if observed["matches"] else "DIVERGENT",
                       witness=finding["witness"], oracle_a=finding["oracle_a"], oracle_b=observed["oracle_b"])
    return rows


def run(output):
    started = perf_counter()
    fault_cases = [(number, serial, True) for number, count in enumerate(COUNTS, 1) for serial in range(count)]
    controls = [(number, serial, False) for serial in range(3) for number in range(1, 19)][:50]
    cases = controls + fault_cases
    versions = {"sdk": version("flagsmith"), "engine": version("flagsmith-flag-engine"), "z3": version("z3-solver")}
    saved = json.loads(output.read_bytes()) if output.exists() else None
    rows = saved["rows"] if saved else []
    run_id = uuid4().hex[:10]
    if saved:
        run_id = saved["project"].removeprefix("flagsmith-witness-g4-")
        if (any(saved.get(key) != value for key, value in versions.items())
                or len(run_id) != 10 or any(c not in "0123456789abcdef" for c in run_id)
                or [row["id"] for row in rows] != [fault(*args)[1]["id"] for args in cases[:len(rows)]]):
            raise ValueError("The G4 checkpoint does not match this run")
    pending = [index for index, row in enumerate(rows)
               if row.get("reason") in ("fixture materialization", "live fixture shape mismatch")]
    pending.extend(range(len(rows), len(cases)))
    if saved and saved["compose_down"] and not pending:
        return saved["status"] == "PASS"
    project = "flagsmith-witness-g4-" + run_id
    root = bootstrap.ROOT
    state = root / "runs" / project
    state.mkdir(parents=True, exist_ok=bool(saved))
    bootstrap.ENV_FILE = state / ".env"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    configure = bootstrap.read_env() if saved else {name: secrets.token_urlsafe(32) for name in (
        "POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET",
    )}
    bootstrap.write_env({**configure, "WITNESS_PORT": str(port)})
    compose_env = {k: v for k, v in os.environ.items() if k not in configure and k != "WITNESS_PORT"}
    compose_env.update(WITNESS_GATE="disabled", WITNESS_POLICIES="", WITNESS_VERIFIER="")
    command = ["docker", "compose", "--project-name", project, "--env-file", str(bootstrap.ENV_FILE),
               "-f", "deploy/compose.yml", "-f", "deploy/compose.witness.yml", "-f", "deploy/compose.g2.yml"]

    def compose(*arguments, **kwargs):
        return subprocess.run([*command, *arguments], cwd=root, env=compose_env, check=True, **kwargs)

    def in_container(source, payload):
        result = compose("exec", "-T", "flagsmith", "python", "-c", LOADER,
                         input=(source + PAYLOAD_BOUNDARY + json.dumps(payload)).encode("utf-8"),
                         capture_output=True, timeout=180)
        return json.loads(result.stdout.splitlines()[-1])

    output.parent.mkdir(parents=True, exist_ok=True)
    seed_source = Path(__file__).with_name("g4_fixture.py").read_text(encoding="utf-8")
    stopped = False
    error = None
    previous_seconds = saved["elapsed_seconds"] if saved else 0

    def save(done):
        labelled = [row for row in rows if "bounded_engine" in row]
        violating = [row for row in labelled if row["mutant"] and row["bounded_engine"]["violations"]]
        contradicted = [row["id"] for row in labelled if row["status"] == "PROVED" and row["bounded_engine"]["violations"]]
        proved = sum(not row["mutant"] and row["status"] == "PROVED" for row in rows)
        complete = done and len(labelled) == len(cases)
        detected = sum(row["status"] == "VIOLATED" for row in violating)
        false_hits = sum(row["status"] == "VIOLATED" and not row["bounded_engine"]["violations"] for row in labelled)
        status = "[unmeasured]"
        if done and (proved < len(controls) or contradicted or false_hits):
            status = "FAIL"
        elif complete:
            status = "PASS" if detected * 100 >= len(violating) * 98 else "FAIL"
        counts = Counter(row["status"] for row in rows)
        report = {"scope": "SDK-engine truth labels and Oracle A; live transaction-local API evaluator as Oracle B",
                  "status": status, "project": project, "compose_down": stopped, "error": error,
                  "configurations_completed": len(rows), "configurations_labelled": len(labelled),
                  "required_faults": len(fault_cases), "required_controls": len(controls),
                  "controls_proved": proved, "contradicted_proofs": contradicted,
                  "bounded_engine_evaluations": sum(row["bounded_engine"]["evaluations"] for row in labelled),
                  "faults_labelled_violating": len(violating), "true_violated": detected, "statuses": dict(counts),
                  "oracle_b_attempted": sum(row.get("oracle_b_attempted", False) for row in rows),
                  "recall": detected / len(violating) if complete and violating else "[unmeasured]",
                  "false_violated": false_hits if complete else "[unmeasured]",
                  "unknown_rate": counts["UNKNOWN"] / len(cases) if done else "[unmeasured]",
                  "unknown_configurations": {row["id"]: row.get("reason") for row in rows if row["status"] == "UNKNOWN"},
                  "elapsed_seconds": round(previous_seconds + perf_counter() - started, 3),
                  **versions, "rows": rows}
        _atomic_report(output, report)
        return report

    save(False)
    try:
        compose("build", "flagsmith", timeout=300)
        compose("up", "-d", "--wait", "--wait-timeout", "600", timeout=630)
        compose("stop", "flagsmith-task-processor", timeout=45)
        for start in range(0, len(pending), GROUP_SIZE):
            indices = pending[start:start + GROUP_SIZE]
            measured = measure([cases[index] for index in indices], in_container, seed_source)
            for index, row in zip(indices, measured, strict=True):
                if index < len(rows):
                    rows[index] = row
                else:
                    rows.append(row)
            save(False)
            labelled = sum("bounded_engine" in row for row in rows)
            print(f"G4 live configurations checked: {len(rows)}/{len(cases)}, labelled: {labelled}", flush=True)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as failure:
        error = type(failure).__name__
        if isinstance(failure, subprocess.CalledProcessError) and failure.stderr:
            tail = failure.stderr.decode("utf-8", errors="replace").splitlines()[-1]
            name = tail.partition(":")[0].strip()
            if name.isidentifier():
                error += f" ({name})"
        print(f"G4 live halted: {error}", flush=True)
    finally:
        try:
            compose("down", timeout=120)
            stopped = True
        finally:
            report = save(len(rows) == len(cases))
    print(json.dumps({key: report[key] for key in ("status", "controls_proved", "recall", "false_violated")}))
    return report["status"] == "PASS" and stopped


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    raise SystemExit(int(not run(parser.parse_args().output)))
