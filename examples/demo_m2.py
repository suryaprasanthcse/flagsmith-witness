"""Run the live WITNESS denial demo in its own local Compose project."""

import argparse
import json
import os
from pathlib import Path
import socket
from subprocess import CalledProcessError, TimeoutExpired
from uuid import uuid4

import bootstrap
import run_m2_gate as m2
import run_s2 as s2


def run(replays, output=None, run_id=None):
    m2.PROJECT = "flagsmith-witness-demo-" + (run_id or uuid4().hex[:10])
    state = bootstrap.ROOT / "runs" / m2.PROJECT
    state.mkdir(parents=True, exist_ok=run_id is not None)
    bootstrap.ENV_FILE = s2.ENV_FILE = state / ".env"
    config = state / "invariants.json"
    os.environ.update(
        WITNESS_M2_INVARIANTS_FILE=config.as_posix(),
        WITNESS_VERIFY_URL="http://witness:8765/verify", WITNESS_POLICIES="",
        WITNESS_GATE_TIMEOUT="3", WITNESS_VERIFIER="",
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    m2.configure(output=state, fixture=state / "fixture.json")
    statuses = []
    certificates = []
    cleaned = False
    error = None

    def byte_equality():
        if replays != 3 or len(certificates) != replays:
            return "[unmeasured]"
        return len(set(certificates)) == 1

    def save():
        if output is None:
            return
        report = {"project": m2.PROJECT, "port": port, "compose_down": cleaned,
                  "requested_replays": replays, "runs": statuses, "error": error,
                  "certificate_byte_equality": byte_equality()}
        output.parent.mkdir(parents=True, exist_ok=True)
        draft = output.with_suffix(".next.json")
        with draft.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        draft.replace(output)

    save()
    try:
        m2.setup(port, config)
        for index in range(replays):
            s2.OUTPUT = state / f"replay-{index + 1}"
            (s2.OUTPUT / "certificate.json").unlink(missing_ok=True)
            m2.replay()
            verdict = json.loads((s2.OUTPUT / "denial.json").read_text(encoding="utf-8"))
            statuses.append(verdict)
            if verdict["passed"]:
                certificates.append((s2.OUTPUT / "certificate.json").read_bytes())
            save()
            print(f"Demo evidence: {s2.OUTPUT.relative_to(bootstrap.ROOT) / 'denial.json'}", flush=True)
    except (Exception, SystemExit) as failure:
        error = type(failure).__name__
        if isinstance(failure, CalledProcessError):
            error += f" (exit {failure.returncode})"
        print(f"Demo could not complete ({error})", flush=True)
    finally:
        if bootstrap.ENV_FILE.exists():
            for attempt in range(2):
                try:
                    m2.compose("down", timeout=120)
                    cleaned = True
                    break
                except (CalledProcessError, TimeoutExpired) as failure:
                    if attempt == 1:
                        error = f"Compose cleanup failed ({type(failure).__name__})"
                        print(error, flush=True)
        save()
    return (cleaned and len(statuses) == replays and all(status["passed"] for status in statuses)
            and (replays != 3 or byte_equality() is True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replays", type=int, choices=(1, 3), default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.run_id and (len(args.run_id) != 10 or any(c not in "0123456789abcdef" for c in args.run_id)):
        parser.error("run ID must be ten lowercase hexadecimal characters")
    raise SystemExit(int(not run(args.replays, args.output, args.run_id)))
