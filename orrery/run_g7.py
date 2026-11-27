"""Measure the cached proof, synthesis and SDK confirmation path at release size."""

import argparse
from collections import Counter
from importlib.metadata import version
import json
import math
from pathlib import Path
from time import perf_counter_ns

from compiler.environment import compile_environment
from orrery.reference.tests.builders import condition, document, rule, segment, state, variant
from sidecar.verify import _verify_rule

SIZE = (100, 50, 20)
LIMIT_SECONDS = 1.5

BASES = (
    ("BP1", "checkout", "country", "IN", "IN,US,DE", '"IN"'),
    ("BP2", "enterprise_seats", "seat_count", "GREATER_THAN_INCLUSIVE", "50", "60"),
    ("BP3", "mobile_upgrade", "app_version", "GREATER_THAN_INCLUSIVE", "2.14.0:semver", '"3.1.0"'),
    ("BP4", "admin_tools", "email", "REGEX", r"^[^@]+@acme\.com$", '"staff@acme.com"'),
    ("BP5", "eu_consent", "country", "IN", "DE,FR,NL", '"DE"'),
    ("BP6", "experiment", "plan", "EQUAL", "enterprise", '"enterprise"'),
    ("BP7", "rollout", "ring", "EQUAL", "canary", '"canary"'),
    ("BP8", "tenant_shard", "tenant_id", "MODULO", "8|2", "18"),
)


def workload(profile):
    base, domain, trait, operator, constant, value = profile
    feature_count, segment_count, invariant_count = SIZE
    filenames = tuple(f"{domain}_{index:02}" for index in range(feature_count))
    features = [state(index + 1, name, 10_000 + index, enabled=False, value="control")
                for index, name in enumerate(filenames)]
    segments = []
    for index in range(segment_count):
        target = index % invariant_count if index >= 40 else index
        clauses = [condition(operator, constant, trait)]
        if base in ("BP6", "BP7") and index % 3 == 0:
            clauses.append(condition("PERCENTAGE_SPLIT", "50", ""))
        if base == "BP5" and index % 3 == 0:
            clauses.append(condition("EQUAL", "true", "consent"))
        override = state(target + 1, filenames[target], 20_000 + index, enabled=index < 40 and index % 2 == 0,
                         value="treatment", priority=1 if index < 40 else 0,
                         variants=([variant(30_000 + index, "blue", "treatment", 50)]
                                   if base == "BP6" and index < 40 else ()))
        segments.append(segment(index + 1, [rule(*clauses)], [override],
                                name=f"{domain}-{index:02}" + ("-rollout" if base == "BP6" else "")))
    invariants = [
        {"id": f"{base}-{index:02}", "kind": "never",
         "expr": f"enabled({name}) and trait({trait}) == {value}"}
        for index, name in enumerate(filenames[:invariant_count])
    ]
    return document(features, segments, key=f"g7-{base.lower()}", name=base), invariants


def percentile95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def measure(cases, *, path="sdk", second_oracle=None, on_sample=None):
    report_rows = []
    for doc, invariants in cases:
        assert (len(doc["feature_states"]), len(doc["project"]["segments"]), len(invariants)) == SIZE
        before_compile = perf_counter_ns()
        compiled = compile_environment(doc, path=path)
        compiled.theory  # Precompute the reusable environment theory.
        compile_seconds = (perf_counter_ns() - before_compile) / 1e9
        for invariant in invariants:
            started = perf_counter_ns()
            found = _verify_rule(compiled, doc, invariant, path)
            elapsed = (perf_counter_ns() - started) / 1e9
            row = {"invariant": invariant["id"], "seconds": elapsed,
                   "status": found["status"], "reason": found["reason"],
                   "refinement_rounds": found.get("refinement_rounds", 0)}
            if found["status"] == "CANDIDATE" and second_oracle:
                row.update(second_oracle(doc["name"], found))
            report_rows.append(row)
            if on_sample:
                on_sample(report_rows)
        print(json.dumps({"profile": doc["name"], "compile_seconds": compile_seconds,
                          "invariants": len(invariants),
                          "p95_seconds": percentile95([row["seconds"] for row in report_rows[-len(invariants):]])}), flush=True)
    return report_rows


def run(cases, *, path="sdk", second_oracle=None, on_sample=None):
    rows = measure(cases, path=path, second_oracle=second_oracle, on_sample=on_sample)
    times = [row["seconds"] for row in rows]
    oracle_b_times = [row["oracle_b_seconds"] for row in rows if "oracle_b_seconds" in row]
    disagreements = [row for row in rows if row.get("oracle_b_agrees") is False]
    statuses = dict(Counter(row["status"] for row in rows))
    p95 = percentile95(times)
    return {"status": "PASS" if p95 < LIMIT_SECONDS and not disagreements else "FAIL",
            "p95_seconds": p95, "limit_seconds": LIMIT_SECONDS, "samples": len(rows),
            "features": SIZE[0], "segments": SIZE[1], "invariants_per_profile": SIZE[2],
            "profiles": [profile[0] for profile in BASES], "evaluation_path": path,
            "statuses": statuses, "oracle_b_samples": len(oracle_b_times),
            "oracle_b_p95_seconds": percentile95(oracle_b_times) if oracle_b_times else "[unmeasured]",
            "oracle_b_disagreements": disagreements, "sdk": version("flagsmith"),
            "engine": version("flagsmith-flag-engine"), "z3": version("z3-solver"), "samples_detail": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(workload(profile) for profile in BASES)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("status", "samples", "p95_seconds", "statuses")}))
    return int(report["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
