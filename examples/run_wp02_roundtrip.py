"""Replay the pinned WP02 integration gate and print only nonsecret assertions."""

import argparse
import json
import os
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--cli-in-container", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source = (root / "compiler/extractor.py").read_text(encoding="utf-8")
    source += "\n" + (root / "compiler/tests/live_extractor.py").read_text(encoding="utf-8")
    source += f"""
try:
    ok = verify({str(args.cli_in_container)!r})
except Exception as error:
    import traceback
    frame = traceback.extract_tb(error.__traceback__)[-1]
    details = str(error) if isinstance(error, ExtractionError) else type(error).__name__
    print(json.dumps({{"failure": details, "function": frame.name, "line": frame.lineno}}))
    ok = False
raise SystemExit(not ok)
"""
    docker = [
        "docker", "compose", "--project-name", args.project, "--env-file", str(args.env_file.resolve()),
        "-f", str(args.compose_file.resolve()), "exec", "-T", "flagsmith", "python", "-",
    ]
    result = subprocess.run(docker, input=source.encode(), capture_output=True, env=os.environ, timeout=90)
    try:
        data = json.loads(result.stdout.splitlines()[-1])
        if "checks" not in data and "failure" not in data:
            raise ValueError
    except (IndexError, ValueError):
        # Container diagnostics may include endpoints or credential material.
        raise SystemExit(f"Live round trip failed (exit {result.returncode}, diagnostics withheld)") from None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(data))
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
