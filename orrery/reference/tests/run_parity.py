"""Run both parity sets and save the counts.

From the repository root:

    .venv\\Scripts\\python.exe -m orrery.reference.tests.run_parity --seed 20261126 --cases 20000

Exits with status 1 on any disagreement. Disagreeing random cases are shrunk
and saved to disagreements.json.
"""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version

from . import generator
from .parity import ROOT, compare, disagrees, run_s1, shrink

PACKAGES = ("flagsmith-flag-engine", "flagsmith", "jsonpath-rfc9535", "semver", "regex", "iregexp-check")
SHRINK_PER_SIGNATURE = 1


def _signature(case, reference, engine):
    operators = set()

    def walk(rules):
        for rule in rules:
            operators.update(condition["operator"] for condition in rule["conditions"])
            walk(rule["rules"])

    for segment in case["document"]["project"]["segments"]:
        walk(segment["rules"])
    return f"{sorted(operators)} reference={reference.get('error', 'ok')} engine={engine.get('error', 'ok')}"


def run_random(seed, cases):
    statuses, errors, reasons, features_seen = Counter(), Counter(), Counter(), Counter()
    coverage = Counter()
    disagreements, refused, signatures = [], Counter(), Counter()
    corpus = hashlib.sha256()

    def observe(operator, kind, outcome):
        coverage[f"{operator} {kind} {str(outcome).lower()}"] += 1

    for index in range(cases):
        case = generator.generate(seed, index)
        corpus.update(json.dumps(case, sort_keys=True).encode())
        status, reference, engine = compare(case["document"], case["identifier"], case["traits"], observer=observe)
        statuses[status] += 1
        if status == "unsupported":
            refused[reference["unsupported"]] += 1
        if status == "unsupported":
            pass  # Refused cases are reported on their own, not as compared cases.
        elif "error" in engine:
            errors[engine["error"]] += 1
        else:
            features_seen["features_compared"] += len(engine["flags"])
            features_seen["segments_matched"] += len(engine["segments"])
            for _, _, variant, reason in engine["flags"].values():
                reasons[reason] += 1
                features_seen["flags_with_a_variant"] += variant is not None
            features_seen["cases_with_identity_override_applied"] += "identity_overrides" in engine["segments"]
        if status == "disagree":
            signature = _signature(case, reference, engine)
            signatures[signature] += 1
            if signatures[signature] <= SHRINK_PER_SIGNATURE and len(disagreements) < 20:
                small = shrink(case, disagrees)
                _, small_reference, small_engine = compare(small["document"], small["identifier"], small["traits"])
                disagreements.append(
                    {"index": index, "case": small, "reference": small_reference, "engine": small_engine}
                )
    summary = {
        "generator": generator.VERSION,
        "seed": seed,
        "cases": cases,
        "case_definition": "one environment document and one identity",
        "compared": statuses["agree"] + statuses["disagree"],
        "agree": statuses["agree"],
        "disagree": statuses["disagree"],
        "refused": statuses["unsupported"],
        "refused_by_reason": {
            reason: {"cases": count, "rate_of_all_cases": round(count / cases, 6)}
            for reason, count in sorted(refused.items())
        },
        "cases_where_engine_raised": dict(sorted(errors.items())),
        "flag_reason_classes": dict(sorted(reasons.items())),
        **features_seen,
        "corpus_sha256": corpus.hexdigest(),
        "condition_coverage_operator_kind_outcome": dict(sorted(coverage.items())),
    }
    return summary, disagreements


def _environment():
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "orrery"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    return {
        "code_commit": commit,
        "orrery_has_uncommitted_changes": bool(dirty),
        "python": platform.python_version(),
        "packages": {name: version(name) for name in PACKAGES},
    }


def _write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--seed", type=int, default=20261126)
    parser.add_argument("--cases", type=int, default=20_000)
    parser.add_argument("--output", default="reports/wp04")
    args = parser.parse_args()
    output = ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)

    started, clock = datetime.now(timezone.utc), time.perf_counter()
    rows = run_s1()
    s1 = {
        "evaluations": len(rows),
        "agree": sum(row["status"] == "agree" for row in rows),
        "disagree": sum(row["status"] == "disagree" for row in rows),
        "refused": sum(row["status"] == "unsupported" for row in rows),
        "refused_by_reason": dict(
            Counter(row["reference"]["unsupported"] for row in rows if row["status"] == "unsupported")
        ),
        "recordings_that_differ_on_replay": sum(not row["recorded_matches_replay"] for row in rows),
        "rows": rows,
    }
    summary, disagreements = run_random(args.seed, args.cases)
    run = {
        "started_utc": started.isoformat(),
        "seconds": round(time.perf_counter() - clock, 1),
        **_environment(),
    }
    _write(output / "parity_s1.json", {"run": run, **s1})
    _write(output / "parity_random.json", {"run": run, **summary})
    failures = [row for row in rows if row["status"] == "disagree"]
    _write(output / "disagreements.json", {"s1": failures, "random_shrunk": disagreements})

    print("S1:", {name: s1[name] for name in ("evaluations", "agree", "disagree", "refused_by_reason")})
    print("random:", {name: summary[name] for name in ("seed", "cases", "compared", "disagree")})
    print("refused:", summary["refused_by_reason"])
    print("engine raised:", summary["cases_where_engine_raised"])
    return 1 if failures or summary["disagree"] else 0


if __name__ == "__main__":
    sys.exit(main())
