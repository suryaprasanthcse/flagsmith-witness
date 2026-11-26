"""Does the parity harness notice a wrong reference?

Each mutant plants one plausible misreading in the reference source, in memory
only, then runs the S1 set and the seeded random set. A mutant that survives
the random set shows something the generator does not exercise.

    .venv\\Scripts\\python.exe -m orrery.reference.tests.mutation_check

Exits with status 1 if a mutant survives the random set.
"""

import argparse
import json
import sys

from orrery.reference import evaluator, hashing, model, operators, values

from . import generator
from .parity import ROOT, compare, run_s1

# name: (module, original source text, planted text)
MUTANTS = {
    "tie goes to the last candidate": (evaluator, "payload.priority < held[1].priority", "payload.priority <= held[1].priority"),
    "missing priority ranks first": (model, 'if placement else float("inf")', 'if placement else float("-inf")'),
    "split threshold is exclusive": (evaluator, "<= threshold", "< threshold"),
    "variant interval closed at the top": (evaluator, "lower <= bucket < upper", "lower <= bucket <= upper"),
    "variants walked in list order": (evaluator, "sorted(payload.variants, key=lambda item: item.priority)", "payload.variants"),
    "no second hash on the top residue": (hashing, "if value != 100:", "if True:"),
    "sub-rules skipped after failed conditions": (
        evaluator,
        "conditions = self.group(rule[\"type\"], rule[\"conditions\"], self.matches_condition, segment_key)\n",
        "conditions = self.group(rule[\"type\"], rule[\"conditions\"], self.matches_condition, segment_key)\n"
        "        if not conditions:\n            return False\n",
    ),
    "context path beats a same-named trait": (
        evaluator,
        'if value is None and prop.startswith("$."):',
        'if prop.startswith("$."):',
    ),
    "context values are not normalized": (
        evaluator,
        "return normalize(value)",
        'return value if prop.startswith("$.") and isinstance(value, str) else normalize(value)',
    ),
    "':semver' CONTAINS is always false": (
        operators,
        "return compare(left, right)",
        "return False if compare is operator.contains and kind == 'str' and is_semver_constant(constant) "
        "else compare(left, right)",
    ),
    "':semver' applies to every kind": (operators, 'if kind == "str" and is_semver_constant', "if is_semver_constant"),
    "only 'false' is false": (values, 'constant not in ("False", "false")', 'constant != "false"'),
    "numeric match is a prefix match": (values, "_INTEGER.fullmatch(value)", "_INTEGER.fullmatch(value.strip())"),
    "IN stringifies floats too": (operators, "if type(operand) is int else", "if type(operand) in (int, float) else"),
    "IN trims CSV entries": (values, 'else:\n        items = constant.split(",")', 'else:\n        items = [part.strip() for part in constant.split(",")]'),
    "MODULO excludes booleans": (operators, "not isinstance(operand, (int, float)) or", "type(operand) not in (int, float) or"),
    "MODULO by zero is false": (
        operators,
        "return operand % divisor == remainder",
        "return bool(divisor) and operand % divisor == remainder",
    ),
    "oversized ':semver' part is silently false": (
        operators,
        "if is_digit_limit(error) and",
        "if False and",
    ),
    "refuses MODULO beyond 2**53": (
        operators,
        "return operand % divisor == remainder",
        "if abs(operand) > 2**53:\n            raise OverflowError\n        return operand % divisor == remainder",
    ),
    "REGEX searches anywhere": (operators, ".match(text_of(operand))", ".search(text_of(operand))"),
    "unmatched targeted flag is STATIC": (evaluator, 'reason = "DEFAULT" if default.feature in self.targeted else "STATIC"', 'reason = "STATIC"'),
    "identity override loses to priorities": (model, 'priority=float("-inf"),', "priority=0,"),
    "flag reads see the environment default": (evaluator, "flag = self.flag(default, winners.get(feature))", "flag = self.flag(default, None)"),
}
MODULES = (values, hashing, operators, model, evaluator)


def _load(module, source):
    exec(compile(source, module.__file__, "exec"), module.__dict__)


def _sources():
    return {module: open(module.__file__, encoding="utf-8").read() for module in MODULES}


def _reload(sources):
    # Dependencies first, so later modules rebind the names they import.
    for module in MODULES:
        _load(module, sources[module])


def run(seed, cases):
    originals = _sources()
    corpus = [generator.generate(seed, index) for index in range(cases)]
    results = {}
    try:
        for name, (module, old, new) in MUTANTS.items():
            if originals[module].count(old) != 1:
                raise ValueError(f"mutant {name!r} no longer applies")
            _reload({**originals, module: originals[module].replace(old, new)})
            s1 = sum(row["status"] == "disagree" for row in run_s1())
            random_cases = sum(
                compare(case["document"], case["identifier"], case["traits"])[0] == "disagree" for case in corpus
            )
            results[name] = {"s1_disagreements": s1, "random_disagreements": random_cases}
    finally:
        _reload(originals)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--seed", type=int, default=20261126)
    parser.add_argument("--cases", type=int, default=20_000)
    parser.add_argument("--output", default="reports/wp04")
    args = parser.parse_args()
    results = run(args.seed, args.cases)
    output = ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)
    report = {"generator": generator.VERSION, "seed": args.seed, "cases": args.cases, "mutants": results}
    (output / "mutation_check.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    for name, counts in results.items():
        print(f"{counts['random_disagreements']:6} random  {counts['s1_disagreements']:3} S1  {name}")
    return 1 if any(not counts["random_disagreements"] for counts in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
