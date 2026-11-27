"""Measure cached proofs and separate Oracle B latency using local Docker."""

import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from time import perf_counter
from traceback import extract_tb
from types import SimpleNamespace
from uuid import uuid4

import bootstrap

sys.path.insert(0, str(bootstrap.ROOT))

from compiler.canonical import canonicalize
from compiler.extractor import extract_http
from orrery.confirmation import remote_oracle
from orrery.run_g7 import BASES, SIZE, run, workload


def measure(output, run_id=None):
    project = "flagsmith-witness-g7-" + (run_id or uuid4().hex[:10])
    directory = bootstrap.ROOT / "runs" / project
    directory.mkdir(parents=True, exist_ok=run_id is not None)
    bootstrap.ENV_FILE = directory / ".env"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    values = bootstrap.read_env() if run_id else {key: secrets.token_urlsafe(32) for key in (
        "POSTGRES_PASSWORD", "DJANGO_SECRET_KEY", "WAREHOUSE_CREDENTIALS_SECRET",
    )}
    values["WITNESS_PORT"] = str(port)
    bootstrap.write_env(values)
    env = {name: value for name, value in os.environ.items() if name not in values}
    base_url = f"http://127.0.0.1:{port}"
    command = ["docker", "compose", "--project-name", project, "--env-file", str(bootstrap.ENV_FILE),
               "-f", "deploy/compose.yml"]
    source = Path(__file__).with_name("benchmark_seed.py").read_text(encoding="utf-8")
    second_oracles = {}
    report = {"status": "INCOMPLETE", "project": project, "port": port,
              "samples": 0, "required_samples": len(BASES) * SIZE[2]}

    def save():
        output.parent.mkdir(parents=True, exist_ok=True)
        draft = output.with_suffix(".next.json")
        with draft.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        draft.replace(output)

    def checkpoint(rows):
        report.update(samples=len(rows), samples_detail=rows)
        save()

    def compose(*args, **kwargs):
        return subprocess.run([*command, *args], cwd=bootstrap.ROOT, env=env, check=True, **kwargs)

    def cases():
        for profile in BASES:
            spec, invariants = workload(profile)
            out = compose("exec", "-T", "flagsmith", "python", "-c", source,
                          input=json.dumps(spec), capture_output=True, text=True, timeout=180)
            key = json.loads(out.stdout.splitlines()[-1])["key"]
            second_oracles[spec["name"]] = remote_oracle(base_url, key, timeout=15.0)
            yield extract_http(base_url, key), invariants

    def corroborate(name, candidate):
        witness = candidate["witness"]
        started = perf_counter()
        observation = second_oracles[name](SimpleNamespace(**witness))
        elapsed = perf_counter() - started
        expected = candidate["oracle_a"]
        flags = observation.flags or {}
        actual = {"flags": {key: flags.get(key) for key in expected.get("flags", {})}}
        equal = observation.http_status == 200 and canonicalize(actual) == canonicalize(expected)
        result = {"oracle_b_seconds": elapsed, "oracle_b_agrees": equal}
        if not equal:
            result.update(witness=witness, oracle_a=expected, oracle_b=actual,
                          oracle_b_http_status=observation.http_status)
        return result

    save()
    try:
        compose("up", "-d", "--wait", "--wait-timeout", "600", timeout=630)
        compose("stop", "flagsmith-task-processor", timeout=45)
        report.update(run(cases(), path="api", second_oracle=corroborate, on_sample=checkpoint))
    except subprocess.CalledProcessError as error:
        marker = (error.stderr or "").splitlines()[-1:] if isinstance(error.stderr, str) else []
        report.update(exit_status=error.returncode, error_class=marker[0].partition(":")[0]
                      if marker and marker[0].partition(":")[0].isidentifier() else type(error).__name__)
    except Exception as error:
        report.update(error_class=type(error).__name__,
                      frames=[{"file": Path(frame.filename).name, "function": frame.name, "line": frame.lineno}
                              for frame in extract_tb(error.__traceback__)])
    finally:
        try:
            compose("down", timeout=120)
            report["compose_down"] = True
        finally:
            save()
    print(json.dumps({key: report.get(key) for key in ("status", "p95_seconds", "oracle_b_p95_seconds")}))
    return report["status"] == "PASS"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.run_id and (len(args.run_id) != 10 or any(c not in "0123456789abcdef" for c in args.run_id)):
        parser.error("run ID must be ten lowercase hexadecimal characters")
    raise SystemExit(int(not measure(args.output, args.run_id)))
