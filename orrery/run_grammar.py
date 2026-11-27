"""Compare the WP05 grammar against the SDK oracles and record coverage."""

import argparse
import hashlib
import itertools
import json
import math
import random
import time
from collections import Counter
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from compiler.canonical import canonicalize
from orrery import grammar
from orrery.reference.tests.parity import compare, disagrees, shrink


class CoverageSchedule:
    def __init__(self):
        self.used = Counter()
        self.reached = {}
        self.divergent = set()

    def pick(self, seed, index, coverage):
        # Draw a small tournament to maintain exploration. Replaying the same
        # prefix with the pinned oracles reproduces the feedback choices.
        rng = random.Random(f"coverage:{grammar.VERSION}:{seed}:{index}")
        candidates = rng.sample(range(len(grammar.PRODUCTIONS)), 5)
        return min(candidates, key=lambda i: (
            i not in self.divergent,
            self.used[i] > 0,
            min((coverage[cell] for cell in self.reached.get(i, ())), default=0) + 10 * self.used[i],
        ))

    def update(self, index, reached, diverged):
        if index is None:
            return
        self.used[index] += 1
        self.reached.setdefault(index, set()).update(reached)
        if diverged:
            self.divergent.add(index)
        else:
            self.divergent.discard(index)


def _rule_shapes(rule, coverage, depth=1):
    empty = not rule["conditions"] and not rule["rules"]
    coverage[f"rule:{rule['type']}:{'empty' if empty else 'nonempty'}"] += 1
    coverage[f"rule-depth:{depth}"] += 1
    for clause in rule["conditions"]:
        if isinstance(clause["value"], str) and clause["value"].endswith(":semver"):
            coverage["semver-suffix"] += 1
        if clause["property_"].startswith("$.flags."):
            coverage["flag-dependency"] += 1
    for child in rule["rules"]:
        _rule_shapes(child, coverage, depth + 1)


def _document_shapes(doc, coverage):
    candidates = {}
    for segment in doc["project"]["segments"]:
        if segment["name"].endswith("-rollout"):
            coverage["experiment-rollout"] += 1
        for rule in segment["rules"]:
            _rule_shapes(rule, coverage)
        for state in segment["feature_states"]:
            placement = state.get("feature_segment") or {}
            candidates.setdefault(state["feature"]["id"], []).append(placement.get("priority"))
    for priorities in candidates.values():
        if len(priorities) > 1:
            coverage["priority:tied" if len(set(priorities)) < len(priorities) else "priority:distinct"] += 1
        coverage["priority:missing"] += sum(priority is None for priority in priorities)
    for state in doc["feature_states"]:
        values = state["multivariate_feature_state_values"]
        if values:
            total = sum(item["percentage_allocation"] for item in values)
            kind = "equal" if math.isclose(total, 100) else "below" if total < 100 else "above"
            coverage[f"variant-weight-sum:{kind}"] += 1
    coverage["identity-overrides"] += len(doc["identity_overrides"])


def _unreachable(operator, kind, outcome):
    if outcome == "true":
        return (
            kind == "missing" and operator != "IS_NOT_SET"
            or operator == "IS_NOT_SET" and kind != "missing"
            or operator in ("CONTAINS", "NOT_CONTAINS") and kind != "str"
            or operator == "IN" and kind in ("float", "bool")
            or operator == "MODULO" and kind not in ("int", "float", "bool")
        )
    if outcome == "false":
        return (operator == "IS_SET" and kind != "missing") or (operator == "IS_NOT_SET" and kind == "missing")
    return operator not in ("IN", "REGEX", "MODULO", "PERCENTAGE_SPLIT") or (
        operator == "MODULO" and kind in ("str", "missing") or operator in ("REGEX", "PERCENTAGE_SPLIT") and kind == "missing"
    )


def run(seed, documents, identities, *, feedback=True):
    start = time.perf_counter()
    coverage, shapes, boundaries, statuses, modes, errors, refusals = (Counter() for _ in range(7))
    digest = hashlib.sha256()
    regressions = {}
    scheduler = CoverageSchedule()
    for index in range(documents):
        target = scheduler.pick(seed, index, coverage) if feedback and index % 10 >= 7 else None
        case = grammar.generate(seed, index, identities=identities, production=target)
        digest.update(canonicalize(case.document))
        digest.update(b"\n")
        digest.update(json.dumps([asdict(identity) for identity in case.identities], sort_keys=True).encode())
        digest.update(b"\n")
        modes[case.mode] += 1
        _document_shapes(case.document, shapes)
        boundaries.update(grammar.verified_targets(case))
        reached = set()
        divergent = False

        def observe(op, kind, outcome):
            cell = (op, kind, str(outcome).lower())
            reached.add(cell)
            coverage[cell] += 1

        for identity in case.identities:
            status, reference, engine = compare(
                case.document, identity.identifier, identity.traits, observer=observe,
            )
            statuses[status] += 1
            if code := engine.get("error"):
                errors[code] += 1
            if status == "unsupported":
                refusals[reference["unsupported"]] += 1
            if status == "disagree":
                divergent = True
                def outcome_kind(outcome):
                    return outcome.get("error") or outcome.get("unsupported") or (
                        "flags" if "flags" in outcome else "unknown"
                    )
                signature = (case.production, outcome_kind(reference), outcome_kind(engine))
                if signature not in regressions:
                    example = {"document": case.document, **asdict(identity)}
                    minimal = shrink(example, disagrees)
                    _, ref, eng = compare(minimal["document"], minimal["identifier"], minimal["traits"])
                    regressions[signature] = {"index": index, "minimal": minimal, "reference": ref, "engine": eng}
        scheduler.update(case.production, reached, divergent)

    cells = tuple(itertools.product(grammar.OPERATORS, grammar.KINDS, grammar.OUTCOMES))
    total = documents * identities
    return {
        "generator": grammar.VERSION,
        "seed": seed,
        "coverage_feedback": feedback,
        "documents": documents,
        "identities_per_document": identities,
        "evaluations": total,
        "compared": statuses["agree"] + statuses["disagree"],
        "agree": statuses["agree"],
        "disagree": statuses["disagree"],
        "refused": statuses["unsupported"],
        "refused_by_reason": {
            reason: {"count": count, "rate": count / total} for reason, count in refusals.items()
        },
        "engine_raises": errors,
        "reports_scope": "SDK environment documents; API and full G1 [unmeasured]",
        "mode_documents": modes,
        "conditions_observed": sum(coverage.values()),
        "cells_hit": sum(bool(coverage[cell]) for cell in cells),
        "cells_total": len(cells),
        "cells_unreachable_by_truth_table": [" ".join(cell) for cell in cells if _unreachable(*cell)],
        "remaining_unobserved_cells": [" ".join(cell) for cell in cells if not coverage[cell] and not _unreachable(*cell)],
        "cells": {" ".join(cell): coverage[cell] for cell in cells},
        "shape_coverage": shapes,
        "verified_boundary_hits": boundaries,
        "adversarial_production_documents": scheduler.used,
        "corpus_sha256": digest.hexdigest(),
        "version": {
            "flagsmith_image": "2.295.2 (WP05 runs in-process)",
            "flagsmith-engine": version("flagsmith-flag-engine"),
            "flagsmith-sdk": version("flagsmith"),
            "z3": "[unmeasured] (not used)",
        },
        "seconds": round(time.perf_counter() - start, 3),
        "regressions": list(regressions.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261127)
    parser.add_argument("--documents", type=int, default=5_200)
    parser.add_argument("--identities", type=int, default=grammar.DEFAULT_IDENTITIES)
    parser.add_argument("--no-feedback", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.documents < 1 or args.identities < 1:
        parser.error("Document and identity counts must be positive")
    report = run(args.seed, args.documents, args.identities, feedback=not args.no_feedback)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in (
        "documents", "evaluations", "compared", "disagree", "refused", "cells_hit", "cells_total", "seconds",
    )}))
    return bool(report["disagree"])


if __name__ == "__main__":
    raise SystemExit(main())
