"""Measure bounded correctness for the query layer against the SDK-local engine."""

import argparse
from collections import Counter
from fractions import Fraction
from itertools import product
import json
from pathlib import Path

from flag_engine.engine import get_evaluation_result
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids
from flagsmith.local_evaluation import LocalEvaluation

from compiler.environment import Flag, Result, compile_environment
from compiler.extended_conditions import BUCKETS
from compiler.invariants import evaluate, parse
from compiler.queries import check
from orrery.reference.tests.builders import document, one_condition_document, state, variant

_BUCKET_INDEX = {bucket: index for index, bucket in enumerate(BUCKETS)}
_POOL = 1000


def identifier_pool(environment_key, seed=None):
    if seed is None:
        return tuple(f"g3-{index}" for index in range(_POOL))
    selected = {}
    for index in range(250_000):
        identifier = f"g3-{index}"
        bucket = get_hashed_percentage_for_object_ids([seed, f"{environment_key}_{identifier}"])
        group = _BUCKET_INDEX[bucket] * _POOL // len(BUCKETS)
        selected.setdefault(group, identifier)
        if len(selected) == _POOL:
            return tuple(selected[group] for group in range(_POOL))
    raise RuntimeError("The bounded identifier pool did not cover its required bins")


def evaluate_engine(local, identifier, traits):
    try:
        context, _ = local.get_identity_context(identifier, traits)
        raw = get_evaluation_result(context)
    except Exception as error:
        return Result(raises=type(error).__name__)
    return Result({
        name: Flag(name, flag["enabled"], flag["value"], flag["variant"], flag["reason"])
        for name, flag in raw["flags"].items()
    }, tuple(item["name"] for item in raw["segments"]))


def violated(invariant, evaluation, identifier, traits):
    if not evaluate(parse(invariant.get("within")), evaluation, identifier, traits):
        return False
    if evaluation.raises:
        return invariant["kind"] == "always"
    matches = evaluate(parse(invariant["expr"]), evaluation, identifier, traits)
    return not matches if invariant["kind"] == "always" else matches


def _fixtures():
    domain = (None, "staff", "guest", "pro", "007", 7, 1.5, True)
    gate = one_condition_document("EQUAL", "staff", "role")
    rows = (
        ("staff-only", gate, ("role", domain), {"kind": "always", "expr": 'enabled(f) implies trait(role) == "staff"',
                                               "within": "trait(role) is string"}),
        ("returns-disabled", gate, ("role", domain), {"kind": "always", "expr": "not enabled(f)",
                                                      "within": "trait(role) is string"}),
        ("guest-exclusion", gate, ("role", domain), {"kind": "never", "expr": 'enabled(f) and trait(role) == "guest"'}),
        ("staff-exclusion", gate, ("role", domain), {"kind": "never", "expr": 'enabled(f) and trait(role) == "staff"'}),
        ("raises-always", one_condition_document("REGEX", "[", "role"), ("role", domain),
         {"kind": "always", "expr": "true"}),
        ("raises-lint", one_condition_document("REGEX", "[", "role"), ("role", domain),
         {"kind": "never", "expr": "enabled(f)"}),
    )
    return rows


def run():
    findings = []
    failures = []
    observed = 0
    for name, configuration, (key, tokens), invariant in _fixtures():
        theory = compile_environment(configuration).theory
        local = LocalEvaluation.from_environment_document(configuration)
        finding = check(theory, invariant, timeout=3)
        count = 0
        for identifier, token in product(identifier_pool(configuration["api_key"]), tokens):
            traits = {} if token is None else {key: token}
            result = evaluate_engine(local, identifier, traits)
            observed += 1
            count += violated(invariant, result, identifier, traits)
        candidate_verified = None
        if finding.status == "CANDIDATE":
            witness = finding.witness
            candidate_verified = witness is not None and violated(
                invariant, evaluate_engine(local, witness.identifier, witness.traits), witness.identifier, witness.traits,
            )
        if finding.status == "PROVED" and count or finding.status == "CANDIDATE" and not candidate_verified:
            failures.append(name)
        findings.append({"fixture": name, "evaluations": _POOL * len(tokens), "enumerated_violations": count,
                         "status": finding.status, "reason": finding.reason, "candidate_replays": candidate_verified,
                         "lint_count": len(finding.lints)})
    distribution = document([state(1, "f", 101, variants=[variant(1, "blue", 5, 50.0)])])
    theory = compile_environment(distribution).theory
    local = LocalEvaluation.from_environment_document(distribution)
    identifiers = identifier_pool(distribution["api_key"], "101")
    counts = Counter(evaluate_engine(local, identifier, {}).flags["f"].variant for identifier in identifiers)
    observed += len(identifiers)
    measured = {key: Fraction(count * 100, _POOL) for key, count in counts.items()}
    target = {"blue": 50, "control": 50}
    finding = check(theory, {"kind": "split", "split": {"feature": "f", "weights": target, "tolerance": 0}})
    if finding.status == "PROVED" and measured != target:
        failures.append("50-50-split")
    findings.append({"fixture": "50-50-split", "evaluations": len(identifiers), "bins": len(identifiers),
                     "status": finding.status, "observed_variant_counts": dict(counts)})
    return {"evaluations": observed, "fixtures": findings, "contradictions": failures, "identifier_pool": _POOL}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"evaluations": report["evaluations"], "fixtures": len(report["fixtures"]),
                      "contradictions": len(report["contradictions"])}))
    return int(bool(report["contradictions"]))


if __name__ == "__main__":
    raise SystemExit(main())
