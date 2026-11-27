"""Label the planted-fault corpus in bounded domains and measure Oracle A."""

import argparse
from collections import Counter
from fractions import Fraction
from importlib.metadata import version
from itertools import product
import json
from pathlib import Path
from time import perf_counter

from flagsmith.local_evaluation import LocalEvaluation

from compiler.canonical import canonical_hash
from compiler.environment import compile_environment
from compiler.invariants import evaluate, parse
from orrery.reference.tests.builders import condition, document, identity_override, rule, segment, state, variant
from orrery.run_g3_fixtures import evaluate_engine, identifier_pool
from orrery.run_g1_full import _atomic_report
from sidecar.verify import _verify_rule

COUNTS = (16, 16, 12, 16, 12, 16, 16, 12, 12, 8, 12, 8, 12, 8, 6, 8, 4, 6)


def targeted(*clauses, key, name, rules=None, priority=0):
    return document(
        [state(1, "f", 101, enabled=False, value="control")],
        [segment(7, rules if rules is not None else [rule(*clauses)],
                 [state(1, "f", 710, priority=priority, value="treatment")])],
        key=key, name=name,
    )


def fault(number, serial, mutant):
    suffix = f"f{number:02}-{serial:02}-{'fault' if mutant else 'clean'}"
    kwargs = {"key": "g4-" + suffix, "name": suffix}
    feature = {"kind": "always", "expr": "enabled(f)"}
    never = {"kind": "never", "expr": "enabled(f)"}
    obj = {"t": (None, "other")}
    anchor = None
    if number == 1:
        company = f"acme{serial}"
        operator = r"^analyst@" + company + r"\.example"
        clean = operator + r"\Z"
        doc = targeted(condition("REGEX", operator if mutant else clean), **kwargs)
        feature = {**never, "within": f'trait(t) == "analyst@{company}.example.test"'}
        obj = {"t": (None, f"analyst@{company}.example", f"analyst@{company}.example.test")}
    elif number == 2:
        pair = ("US", "UK") if serial % 2 else ("FR", "DE")
        constant = (", " if mutant else ",").join(pair)
        doc = targeted(condition("IN", constant), **kwargs)
        feature["within"] = f'trait(t) == "{pair[1]}"'
        obj = {"t": (None, *pair, " " + pair[1])}
    elif number == 3:
        doc = targeted(condition("EQUAL", "FALSE" if mutant else "false"), **kwargs)
        feature["within"] = "trait(t) == false"
        obj = {"t": (None, True, False, "FALSE", "false", 0, 1)}
    elif number == 4:
        minimum = f"2.{serial}.0"
        later = f"10.{serial}.0"
        doc = targeted(condition("GREATER_THAN_INCLUSIVE", minimum if mutant else minimum + ":semver"), **kwargs)
        feature["within"] = f'trait(t) == "{later}"'
        obj = {"t": (None, minimum, later, "1.99.99", "not-a-version")}
    elif number == 5:
        excluded = f"trial-{serial}"
        guard = condition("NOT_EQUAL" if serial % 2 else "NOT_CONTAINS", excluded)
        doc = targeted(guard, **kwargs) if mutant else targeted(condition("IS_SET", ""), guard, **kwargs)
        feature = {**never, "within": "not set(t)"}
        obj = {"t": (None, excluded, "staff", "", 5)}
    elif number == 6:
        limit = 15 + serial
        doc = targeted(condition("GREATER_THAN" if mutant else "GREATER_THAN_INCLUSIVE", str(limit)), **kwargs)
        feature["within"] = f"trait(t) == {limit}"
        obj = {"t": (None, limit - 1, limit, limit + 1, str(limit))}
    elif number == 7:
        doc = targeted(condition("EQUAL", f"staff-{serial}"), priority=1, **kwargs)
        doc["project"]["segments"].insert(0, segment(8, [rule(condition("EQUAL", f"staff-{serial}"))], [
            state(1, "f", 811, priority=0 if mutant else 2, value="restricted"),
        ]))
        feature = {"kind": "never", "expr": 'value(f) == "restricted"'}
        obj = {"t": (None, f"staff-{serial}", f"visitor-{serial}")}
    elif number in (8, 18):
        weights = ((60 + serial, 50) if number == 8 else (70 + serial, 0)) if mutant else (
            (50, 50) if number == 8 else (100, 0)
        )
        doc = document([state(1, "f", 101, value="control",
                              variants=[variant(1, "blue", "blue", weights[0]),
                                        variant(2, "green", "green", weights[1])])], **kwargs)
        target = {"blue": 50, "green": 50} if number == 8 else {"blue": 100}
        feature = {"kind": "split", "split": {"feature": "f", "weights": target, "tolerance": 0.5}}
        obj = {}
        anchor = "101"
    elif number == 9:
        doc = targeted(condition("PERCENTAGE_SPLIT", str(35 + serial) if mutant else "100", ""), **kwargs)
        anchor = "7"
        obj = {}
    elif number == 10:
        doc = targeted(condition("EQUAL", f"staff-{serial}"), **kwargs)
        if mutant:
            doc["project"]["segments"][0]["rules"] = [rule(type="NONE" if serial % 2 else "ALL")]
        feature = {**never, "within": f'trait(t) == "visitor-{serial}"'}
        obj = {"t": (None, f"staff-{serial}", f"visitor-{serial}")}
    elif number == 11:
        constant = str(20 + serial)
        doc = targeted(condition("EQUAL", constant if mutant else "registered"), **kwargs)
        feature = {**never, "within": f'trait(t) == "000{constant}"'}
        obj = {"t": (None, "registered", constant, "000" + constant, int(constant))}
    elif number == 12:
        doc = document([state(1, "f", 101, enabled=False)], **kwargs)
        if mutant:
            doc["identity_overrides"] = [identity_override(f"g3-{serial}", [state(1, "f", 622)])]
        feature = never
        obj = {}
    elif number == 13:
        doc = targeted(condition("EQUAL", f"pro-{serial}"), priority=1, **kwargs)
        doc["project"]["segments"][0]["name"] = f"checkout-{serial}-rollout"
        doc["project"]["segments"][0]["rules"][0]["conditions"].append(condition("PERCENTAGE_SPLIT", "100", ""))
        if mutant:
            doc["project"]["segments"].insert(0, segment(8, [rule(condition("EQUAL", f"pro-{serial}"))], [
                state(1, "f", 811, priority=0, enabled=False, value="control"),
            ]))
        feature["within"] = f'trait(t) == "pro-{serial}"'
        obj = {"t": (None, f"pro-{serial}", f"free-{serial}")}
        anchor = "7"
    elif number == 14:
        guard = condition("EQUAL", f"tenant-{serial}")
        doc = targeted(guard, condition("EQUAL", "other") if mutant else guard, **kwargs)
        feature["within"] = f'trait(t) == "tenant-{serial}"'
        obj = {"t": (None, f"tenant-{serial}", "other")}
    elif number == 15:
        doc = targeted(condition("IS_SET", "", "$.flags.g.enabled") if mutant else
                       condition("EQUAL", f"staff-{serial}"), **kwargs)
        doc["feature_states"].append(state(2, "g", 102, enabled=False))
        doc["project"]["segments"].append(segment(8, [rule(condition("IS_SET", "", "$.flags.f.enabled"))], [
            state(2, "g", 803, priority=0),
        ]))
        feature["within"] = f'trait(t) == "staff-{serial}"'
        obj = {"t": (None, f"staff-{serial}", f"other-{serial}")}
    elif number == 16:
        divisor = serial + 2
        doc = targeted(condition("MODULO", "0|0" if mutant else f"{divisor}|0"), **kwargs)
        feature = {"kind": "always", "expr": "true"}
        obj = {"t": (None, divisor, -divisor, divisor / 2, str(divisor), True)}
    elif number == 17:
        token = str(serial + 5)
        doc = targeted(condition("CONTAINS", token) if mutant else condition("EQUAL", "example"), **kwargs)
        feature = {**never, "within": f'trait(t) == {token}'}
        obj = {"t": (None, int(token), token, token + "00", "example")}
    else:
        raise ValueError(number)
    return doc, {"id": suffix, **feature}, obj, anchor


def label(doc, invariant, domains, anchor):
    local = LocalEvaluation.from_environment_document(doc)
    identities = identifier_pool(doc["api_key"], anchor)
    scope = parse(invariant.get("within"))
    split = invariant.get("split")
    expression = parse(invariant.get("expr"))
    truth = Counter({"violations": 0})
    for identifier, tokens in product(identities, product(*domains.values())):
        traits = {key: item for key, item in zip(domains, tokens, strict=True) if item is not None}
        result = evaluate_engine(local, identifier, traits)
        truth["evaluations"] += 1
        if not evaluate(scope, result, identifier, traits):
            continue
        if result.raises:
            truth["violations"] += invariant["kind"] == "always"
            continue
        if split:
            item = result.flags[split["feature"]].variant or "control"
            truth["denominator"] += 1
            truth["variant:" + item] += 1
        else:
            matches = evaluate(expression, result, identifier, traits)
            truth["violations"] += matches == (invariant["kind"] == "never")
    if split:
        tolerance = Fraction(str(split["tolerance"]))
        observed = {key.split(":", 1)[1] for key in truth if key.startswith("variant:")}
        expected = split["weights"]
        truth["violations"] = sum(
            abs(Fraction(100 * truth["variant:" + key], truth["denominator"]) - expected.get(key, 0)) > tolerance
            for key in observed | expected.keys()
        )
    return dict(truth)


def run(output):
    start = perf_counter()
    entries = [(i, n) for i, count in enumerate(COUNTS, 1) for n in range(count)]
    controls = [(i, n) for n in range(3) for i in range(1, 19)][:50]
    fixtures = [(number, serial, mutant) for mutant, cases in ((False, controls), (True, entries))
                for number, serial in cases]
    versions = {"engine": version("flagsmith-flag-engine"), "sdk": version("flagsmith"), "z3": version("z3-solver")}
    elapsed = 0.0
    rows = []
    if output.exists():
        saved = json.loads(output.read_bytes())
        if any(saved.get(key) != value for key, value in versions.items()):
            raise ValueError("G4 checkpoint versions must match")
        rows, elapsed = saved["rows"], saved["seconds"]
        for item, args in zip(rows, fixtures, strict=False):
            doc, invariant, _, _ = fault(*args)
            if item["id"] != invariant["id"] or item["document_sha256"] != canonical_hash(doc):
                raise ValueError("G4 checkpoint has a different fixture prefix")
        if len(rows) > len(fixtures):
            raise ValueError("G4 checkpoint has too many cases")

    def save(done):
        contradictions = [row["id"] for row in rows
                          if row["status"] == "PROVED" and row["bounded_engine"]["violations"]]
        proved = sum(row["status"] == "PROVED" for row in rows if not row["mutant"])
        report = {"scope": "bounded truth labels and Oracle A",
                  "status": "FAIL" if done and (contradictions or proved != len(controls)) else "[unmeasured]",
                  "faulted_configurations": sum(row["mutant"] for row in rows),
                  "clean_controls": sum(not row["mutant"] for row in rows),
                  "required_faults": len(entries), "required_controls": len(controls),
                  "oracle_b_confirmations": 0, "recall": "[unmeasured]", "false_violated": "[unmeasured]",
                  "controls_proved": proved,
                  "violating_faults": sum(bool(row["bounded_engine"]["violations"]) for row in rows if row["mutant"]),
                  "refusals": dict(Counter(row["reason"] for row in rows if row["reason"] == "circular-flag-dependency")),
                  "bounded_engine_evaluations": sum(row["bounded_engine"]["evaluations"] for row in rows),
                  "contradictions": contradictions, "seconds": round(elapsed + perf_counter() - start, 3),
                  **versions, "rows": rows}
        _atomic_report(output, report)
        return report

    output.parent.mkdir(parents=True, exist_ok=True)
    for number, serial, mutant in fixtures[len(rows):]:
        doc, invariant, domains, anchor = fault(number, serial, mutant)
        truth = label(doc, invariant, domains, anchor)
        compiled = compile_environment(doc)
        result = _verify_rule(compiled, doc, invariant, "sdk")
        rows.append({"id": invariant["id"], "mutant": mutant, "bounded_engine": truth,
                     "status": result["status"], "reason": result.get("reason"),
                     "document_sha256": canonical_hash(doc)})
        save(False)
        if len(rows) % 25 == 0:
            print(json.dumps({"configurations_complete": len(rows), "configurations_required": len(fixtures)}), flush=True)
    return save(True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.output)
    print(json.dumps({key: report[key] for key in ("status", "bounded_engine_evaluations", "contradictions", "seconds")}))


if __name__ == "__main__":
    main()
