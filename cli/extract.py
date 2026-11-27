"""Write a Flagsmith environment document to a newly created local file."""

import argparse
import json
import os
from pathlib import Path

from compiler.extractor import ExtractionError, extract_cli, extract_http


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    sources = parser.add_subparsers(dest="source", required=True)
    http = sources.add_parser("http")
    http.add_argument("base_url")
    cli = sources.add_parser("flagsmith")
    cli.add_argument("--executable", default="flagsmith")
    cli.add_argument("--environment", help="Environment name in the CLI project")
    args = parser.parse_args(argv)
    try:
        if args.source == "http":
            document = extract_http(args.base_url, os.environ.get("FLAGSMITH_SERVER_KEY"))
        else:
            document = extract_cli(executable=args.executable, environment=args.environment)
        encoded = json.dumps(document, ensure_ascii=True, indent=2, allow_nan=False) + "\n"
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
                output.write(encoded)
        except OSError:
            args.output.unlink(missing_ok=True)
            raise
    except ExtractionError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, ValueError):
        parser.exit(1, "Could not write a new environment document file\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
