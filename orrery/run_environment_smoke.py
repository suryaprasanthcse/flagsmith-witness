"""Run the SDK environment-compiler differential against O-R and O-E."""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import time

import z3

from compiler.canonical import canonicalize
from compiler.environment import compile_environment
from orrery.grammar import VERSION, generate
from orrery.reference.tests.parity import compare, s1_cases, shrink

SMOKE_CASES = 10_000


def outcome(result):
    if result.raises:
        return {"error": result.raises}
    if result.unsupported:
        return {"unsupported": result.unsupported}
    return {
        "flags": {
            name: [
                flag.enabled, [type(flag.value).__name__, repr(flag.value)], flag.variant, flag.reason.split(";", 1)[0],
            ]
            for name, flag in result.flags.items()
        },
        "segments": list(result.segments),
    }


def observe(case, compiled=None, *, observer=None):
    document, identifier, traits = (case[key] for key in ("document", "identifier", "traits"))
    comparison, reference, engine = compare(document, identifier, traits, observer=observer)
    observations = {"reference": reference, "engine": engine}
    try:
        compiled = compiled or compile_environment(document)
    except Exception as error:
        observations["compile"] = {"compiler_exception": type(error).__name__}
        return "disagree", observations
    for name, evaluate in (("interpreter", compiled.evaluate), ("z3", compiled.evaluate_z3)):
        try:
            observations[name] = outcome(evaluate(identifier, traits))
        except Exception as error:
            observations[name] = {"compiler_exception": type(error).__name__}
    if compiled.refusal and comparison != "disagree" and (
        observations["interpreter"] == observations["z3"] == {"unsupported": compiled.refusal}
    ):
        observations["refusal"] = compiled.refusal
        return "refused", observations
    both = observations["interpreter"] == observations["z3"] == reference
    if comparison == "unsupported" and both:
        observations["refusal"] = reference["unsupported"]
        return "refused", observations
    if comparison == "agree" and both:
        return "agree", observations
    return "disagree", observations


def _signature(items):
    signature = []
    keys = tuple(items)
    for i, left in enumerate(keys):
        for right in keys[i + 1:]:
            if items[left] != items[right]:
                signature.append((left, right))
    return tuple(signature)


def _minimize(case, results):
    original = _signature(results)

    def same_disagreement(candidate):
        status, observed = observe(candidate)
        return status == "disagree" and _signature(observed) == original

    minimal = shrink(case, same_disagreement)
    _, observed = observe(minimal)
    return {"case": minimal, "observations": observed, "signature": original}


def run(seed, documents):
    start = time.perf_counter()
    counts, refusals, regressions, raised = Counter(), Counter(), {}, Counter()
    s1_counts = Counter()
    corpus = hashlib.sha256()

    def check(case, compiled, stats, origin):
        status, observations = observe(case, compiled)
        stats[status] += 1
        if status == "refused":
            refusals[observations["refusal"]] += 1
        if status == "agree" and (error := observations["engine"].get("error")):
            raised[error] += 1
        if status == "disagree":
            signature = _signature(observations)
            if signature not in regressions:
                regressions[signature] = {"source": origin, **_minimize(case, observations)}

    evaluations = 0
    for index in range(documents):
        entry = generate(seed, index)
        corpus.update(canonicalize(entry.document))
        compiled = compile_environment(entry.document)
        for identity in entry.identities:
            evaluations += 1
            case = {"document": entry.document, "identifier": identity.identifier, "traits": identity.traits}
            corpus.update(json.dumps([identity.identifier, identity.traits], sort_keys=True).encode())
            check(case, compiled, counts, f"grammar:{index}")

    for entry in s1_cases():
        document = entry["document"]
        if entry["reverse_segments"]:
            document = deepcopy(document)
            document["project"]["segments"].reverse()
        case = {"document": document, "identifier": entry["identifier"], "traits": entry["traits"]}
        check(case, None, s1_counts, f"S1:{entry['id']}:{entry['stage']}")

    return {
        "scope": "SDK rules, segments, precedence, variants, identity overrides, dependencies",
        "generator": VERSION,
        "seed": seed,
        "documents": documents,
        "evaluations": evaluations,
        "compared": counts["agree"] + counts["disagree"],
        "agree": counts["agree"],
        "refused": counts["refused"],
        "disagree": counts["disagree"],
        "s1": dict(s1_counts),
        "refusal_reasons": dict(refusals),
        "engine_raises": dict(raised),
        "corpus_sha256": corpus.hexdigest(),
        "versions": {
            "flagsmith-engine": version("flagsmith-flag-engine"),
            "flagsmith": version("flagsmith"),
            "z3": z3.get_version_string(),
        },
        "seconds": round(time.perf_counter() - start, 3),
        "regressions": list(regressions.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261127)
    parser.add_argument("--documents", type=int, default=520)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = run(args.seed, args.documents)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("evaluations", "compared", "disagree", "refused", "s1", "seconds")}))
    return int(report["compared"] < SMOKE_CASES or bool(report["disagree"] or report["s1"].get("disagree", 0)))


if __name__ == "__main__":
    raise SystemExit(main())
