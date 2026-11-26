"""Measure G1 for the individual SDK-path conditions implemented by WP06."""

import argparse
import hashlib
import json
import random
import time
from collections import Counter
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

import z3

from compiler.conditions import OPERATORS, compile_condition
from compiler.ir import load_environment
from orrery.reference.tests.builders import one_condition_document
from orrery.reference.tests.parity import compare

VERSION = "wp06-conditions-1"
CASE_COUNT = 10_000
_STRINGS = (
    "", "a", "A", "US", " UK", "true", "FALSE", "False", "None", "1_000", " 5", "+5", "٣",
    "5\n", "007", "-0", "1.50", "café", "café", "🙂", "\x00", r"\u{61}", "a\U0010ffff",
)
_TRAITS = (
    None, False, True, 0, -1, 7, 2**53, 2**53 + 1, -(2**63), 10**200,
    0.0, -0.0, 1.5, 1e16, 5e-324, 1e308, float("nan"), float("inf"), -float("inf"),
    {"value": "007"}, {"value": False}, {}, ["a"], *_STRINGS,
)
_CONSTANTS = (
    None, "", "1", "0", "-1", "007", "-0", "1.50", "5e-324", "1e308", "nan", "inf", "-inf",
    str(2**53 + 1), str(-(2**63)), "TRUE", "False", "false", " ٣ ", "1_000",
    "US, UK", "US,", ",", "[]", "[", "[1,1.0,true,null]", '["a",["a"],{"a":1}]',
    "9" * 4301, *_STRINGS,
)


@lru_cache(maxsize=1024)
def _fixture(operator, constant):
    document = one_condition_document(operator, constant)
    condition = load_environment(document).segments[0].rules[0].conditions[0]
    return document, compile_condition(condition)


def _case(seed, index):
    rng = random.Random(f"{VERSION}:{seed}:{index}")
    op = OPERATORS[index % len(OPERATORS)]
    constant = rng.choice(_CONSTANTS)
    value = rng.choice(_TRAITS)
    # Paired values exercise equality and inclusive thresholds, in addition to
    # independent draws that exercise order and negative cases.
    if index % 7 == 0 and isinstance(constant, str) and len(constant) <= 4300:
        value = constant
    if index % 13 == 0 and constant is not None and len(constant) < 64:
        value = {"value": constant}
    return op, constant, value


def _as_document_result(outcome):
    if outcome.raises:
        return {"error": outcome.raises}
    if outcome.unsupported:
        return {"unsupported": outcome.unsupported}
    matched = outcome.matched
    return {
        "flags": {"f": [
            matched, ["str", repr("targeted" if matched else "control")], None,
            "TARGETING_MATCH" if matched else "DEFAULT",
        ]},
        "segments": ["segment-7"] if matched else [],
    }


def _trials(case):
    op, constant, value = case
    document, compiled = _fixture(op, constant)
    traits = {} if value is None else {"t": value}
    reference_status, reference, engine = compare(document, "smoke", traits)
    def observe(evaluate):
        try:
            return _as_document_result(evaluate(value))
        except Exception as error:
            return {"compiler_exception": type(error).__name__}

    interpreter = observe(compiled.evaluate)
    substitution = observe(compiled.evaluate_z3)
    observations = {
        "reference": reference, "engine": engine, "interpreter": interpreter, "z3": substitution,
    }
    refused = (
        reference_status == "unsupported" and interpreter == substitution == reference
    )
    if refused:
        return "refused", observations
    valid = reference_status == "agree" and all(item == engine for item in observations.values())
    return "agree" if valid else "disagree", observations


def _signature(observations):
    def category(outcome):
        if "compiler_exception" in outcome:
            return "compiler-exception/" + outcome["compiler_exception"]
        if "error" in outcome or "unsupported" in outcome:
            return outcome.get("error", outcome.get("unsupported"))
        return "match" if outcome["flags"]["f"][0] else "miss"
    return tuple((name, category(outcome)) for name, outcome in observations.items())


def _shrink(case, initial):
    signature = _signature(initial)
    op, constant, value = case

    def smaller(item):
        if isinstance(item, str):
            return [None, "", "0", item[:1], item[:len(item) // 2]]
        if isinstance(item, dict) and "value" in item:
            return [None, item["value"]]
        if type(item) in (int, float):
            return [None, 0, 1] if item not in (0, 1) else [None]
        return [None]

    def size(item):
        return len(repr(item)) if item is not None else 0

    while True:
        candidates = [(op, c, value) for c in smaller(constant) if size(c) < size(constant)]
        candidates += [(op, constant, v) for v in smaller(value) if size(v) < size(value)]
        for candidate in candidates:
            status, outcomes = _trials(candidate)
            if status == "disagree" and _signature(outcomes) == signature:
                op, constant, value = candidate
                break
        else:
            return op, constant, value


def run(seed, count):
    start = time.perf_counter()
    stats, per_operator, errors, refusals = Counter(), Counter(), Counter(), Counter()
    digest = hashlib.sha256()
    regressions = {}
    for index in range(count):
        case = _case(seed, index)
        op, constant, value = case
        digest.update(repr(case).encode("utf-8", "backslashreplace"))
        status, observed = _trials(case)
        stats[status] += 1
        per_operator[op] += 1
        _, compiled = _fixture(op, constant)
        stats["abstract_string_constant"] += compiled.text_abstraction is not None
        stats["L17_cases"] += "L17" in compiled.lints
        if code := observed["engine"].get("error"):
            errors[code] += 1
        if status == "refused":
            refusals[observed["reference"]["unsupported"]] += 1
        if status == "disagree":
            signature = (op, _signature(observed))
            if signature not in regressions:
                shrunk = _shrink(case, observed)
                _, outcomes = _trials(shrunk)
                regressions[signature] = {
                    "index": index, "operator": op, "constant": shrunk[1],
                    "trait_repr": repr(shrunk[2]), "outputs": outcomes,
                }
    return {
        "generator": VERSION,
        "seed": seed,
        "cases": count,
        "compared": stats["agree"] + stats["disagree"],
        "agree": stats["agree"],
        "disagree": stats["disagree"],
        "refused": stats["refused"],
        "refusals": dict(refusals),
        "engine_raises": dict(errors),
        "operator_counts": dict(per_operator),
        "abstract_string_constant_cases": stats["abstract_string_constant"],
        "L17_cases": stats["L17_cases"],
        "corpus_sha256": digest.hexdigest(),
        "engine_version": version("flagsmith-flag-engine"),
        "sdk_version": version("flagsmith"),
        "z3_version": z3.get_version_string(),
        "seconds": round(time.perf_counter() - start, 3),
        "regressions": list(regressions.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261127)
    parser.add_argument("--cases", type=int, default=CASE_COUNT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run(args.seed, args.cases)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("cases", "compared", "agree", "disagree", "refused", "seconds")}))
    return bool(report["disagree"] or report["compared"] < args.cases)


if __name__ == "__main__":
    raise SystemExit(main())
