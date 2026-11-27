"""Measure G1 for individual SDK-path conditions."""

import argparse
import hashlib
import json
import math
import random
import time
from collections import Counter
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

import z3

from compiler.conditions import OPERATORS, compile_condition
from compiler.extended_conditions import BUCKETS, residue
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
def _fixture(operator, constant, property_name="t"):
    document = one_condition_document(operator, constant, property_name)
    segment = load_environment(document).segments[0]
    condition = segment.rules[0].conditions[0]
    return document, compile_condition(condition, segment_key=segment.key)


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


_PATTERNS = (
    "", "a", "a$", r"\Aa\Z", "^.$", r"\d{1,4}$", r"[^x]+", r"(?:abc|xy){2,3}?",
    r"[1-5\s]?foo", r"(-?\d+)(?:\.\d+)?", r"\D+\S?", r"\w+", r"\W+",
    r"\S{2,}", r"(?P<team>[A-Z]{2})\s", r"(?i)^abc\b", r"a(?=b)",
    r"(a)\1", r"a++", r"^a|b$", r"foo\$bar", "[", "*", r"^\u0301", "🙂", chr(0x30000), None,
)
_REGEX_TRAITS = _TRAITS + (
    "abab", "xyxy", "a\n", "a\n\n", "1234", "abcabcbc", "afoo", " foo", "-12.5", "AA ", "aBc",
    "ab", "aa", "b", "foo$bar", chr(0x30000), "é", "🙂", "a a", "¡", "",
)
_MODULO_CONSTANTS = (
    None, "", "2", "2.5|0.5", "2|0", "3|1", "-3|-1", "-3|2", "-0|0", "0|-1", "inf|1",
    "-inf|-1", "1|nan", "nan|0", "1e20|0", "1|inf", "0.1|0.1", " 7 | 5 ",
    "9007199254740992|-1", "9007199254740992|9007199254740991", "a|b", "1|2|3",
)
_VERSIONS = (
    "1.2.3", "1.2.3\n", "0.0.0", "1.2.1", "1.2.3-1", "1.2.3-10", "1.2.3-alpha.2", "1.2.3-alpha.10",
    "1.2.3-rc.1", "1.2.3-foo-bar", "1.2.3+build.5", "1.2.3+build-with-hyphens", "1.2.3-rc.1+build.5",
    "1.2", "v1.2.3", "01.2.3", "1.2.3-01", "1.2.3-01a", "1.2.3+01", "1.2.3-",
    "1.10.0", "0.10.0", "10.2.3", "1.٢.3",
)
_SEMVER_CONSTANTS = _VERSIONS + (
    "", "rc.1", "build.5", "build-with-hyphens", r"\u{61}", "a",
    "9" * 4301 + ".0.0", "1.2.3-" + "9" * 4301,
)
_EXTENDED_OPERATORS = ("REGEX", "MODULO", "PERCENTAGE_SPLIT", *OPERATORS[:7])


def _extended_case(seed, index):
    rng = random.Random(f"wp07-conditions-1:{seed}:{index}")
    op = _EXTENDED_OPERATORS[index % len(_EXTENDED_OPERATORS)]
    prop = "t"
    identifier = f"smoke-{index}"
    if op == "REGEX":
        constant, value = rng.choice(_PATTERNS), rng.choice(_REGEX_TRAITS)
    elif op == "MODULO":
        constant, value = rng.choice(_MODULO_CONSTANTS), rng.choice(_TRAITS)
        if index % 3 == 0 and type(value) in (int, float) and abs(value) < 2**54:
            divisor = rng.choice((-5, -2, 2, 5, 2**53, -(2**53)))
            constant = f"{divisor}|{value % divisor}"
    elif op == "PERCENTAGE_SPLIT":
        prop = rng.choice(("t", "t", "", "$.identity.key"))
        value = rng.choice(_TRAITS)
        if prop != "t":
            value = None
        constant = rng.choice((None, "", "-1", "0", "50", "100", "NaN", "inf", "-inf", "33.333"))
        if index % 3 == 0 and not prop:
            actual = BUCKETS[residue("7", f"env-key_{identifier}")]
            constant = repr(rng.choice((actual, math.nextafter(actual, -1))))
        if index == 2:
            # First MD5 residue 9998 on the legacy site.
            identifier = next(
                f"rehash-{i}" for i in range(300_000)
                if int(hashlib.md5(f"7,env-key_rehash-{i}".encode()).hexdigest(), 16) % 9999 == 9998
            )
            prop, value = "", None
            constant = repr(BUCKETS[residue("7", f"env-key_{identifier}")])
    else:
        constant = rng.choice(_SEMVER_CONSTANTS) + ":semver"
        value = rng.choice(_VERSIONS if index % 4 else _TRAITS)
    return op, constant, value, prop, identifier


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
    op, constant, value, *context = case
    prop, identifier = context or ("t", "smoke")
    document, compiled = _fixture(op, constant, prop)
    traits = {} if value is None or not prop else {prop: value}
    reference_status, reference, engine = compare(document, identifier, traits)

    def observe(evaluate):
        try:
            return _as_document_result(evaluate(value, identity_key=f"{document['api_key']}_{identifier}"))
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
    op, constant, value, *context = case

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
        candidates = [(op, c, value, *context) for c in smaller(constant) if size(c) < size(constant)]
        candidates += [(op, constant, v, *context) for v in smaller(value) if size(v) < size(value)]
        for candidate in candidates:
            status, outcomes = _trials(candidate)
            if status == "disagree" and _signature(outcomes) == signature:
                op, constant, value, *context = candidate
                break
        else:
            return op, constant, value, *context


def run(seed, count, *, extended=False):
    start = time.perf_counter()
    stats, per_operator, errors, refusals = Counter(), Counter(), Counter(), Counter()
    digest = hashlib.sha256()
    regressions = {}
    for index in range(count):
        case = _extended_case(seed, index) if extended else _case(seed, index)
        op, constant, value, *context = case
        digest.update(repr(case).encode("utf-8", "backslashreplace"))
        status, observed = _trials(case)
        stats[status] += 1
        per_operator[op] += 1
        _, compiled = _fixture(op, constant, context[0] if context else "t")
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
                    "trait_repr": repr(shrunk[2]), "context": list(shrunk[3:]), "outputs": outcomes,
                }
    return {
        "generator": "wp07-conditions-1" if extended else VERSION,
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
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run(args.seed, args.cases, extended=args.extended)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("cases", "compared", "agree", "disagree", "refused", "seconds")}))
    return bool(report["disagree"] or report["compared"] < args.cases)


if __name__ == "__main__":
    raise SystemExit(main())
