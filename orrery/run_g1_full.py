"""Run the 1,000,000-case environment differential and write checkpoints."""

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
from itertools import product
import json
import multiprocessing
import os
from pathlib import Path
import time

import z3

from compiler.canonical import canonicalize
from compiler.environment import compile_environment
from orrery import grammar
from orrery.g1_coverage import concretize, plan
from orrery.run_environment_smoke import _minimize, _signature, observe
from orrery.run_grammar import CoverageSchedule, _document_shapes, _unreachable

DOCUMENTS = 50_000
IDENTITIES = 20
BATCH_DOCUMENTS = 100
CASES = DOCUMENTS * IDENTITIES
CELL_TARGET = 1000
BASELINE = "baseline"
DIRECTED = "targeted-coverage-v1"


def batch(job):
    seed, start, stop, directed, mode = job
    stats, coverage, refusals, raised, shapes, boundaries = (Counter() for _ in range(6))
    exceptions = {}
    digest = hashlib.sha256()
    schedule = CoverageSchedule()
    for index in range(start, stop):
        known = directed.get(index)
        selection = known[0] if known else schedule.pick(seed, index, coverage) if index % 10 >= 7 else None
        entry = grammar.generate(seed, index, identities=IDENTITIES, production=selection)
        if known:
            entry = concretize(entry, *known[1:])
        digest.update(canonicalize(entry.document))
        if mode == DIRECTED:
            _document_shapes(entry.document, shapes)
            boundaries.update(grammar.verified_targets(entry))
        try:
            compiled = compile_environment(entry.document)
        except Exception:
            compiled = None  # Observe the concrete compiler failure per case.
        reached = set()
        divergent = False
        for row in entry.identities:
            seen = []
            case = {"document": entry.document, "identifier": row.identifier, "traits": row.traits}
            digest.update(json.dumps([row.identifier, row.traits], sort_keys=True).encode())
            status, outputs = observe(case, compiled, observer=lambda op, kind, outcome: seen.append(
                (op, kind, str(outcome).lower())
            ))
            stats[status] += 1
            if status == "agree" or mode == BASELINE and not (compiled and compiled.refusal):
                coverage.update(seen)
                reached.update(seen)
            if status == "refused":
                refusals[outputs["refusal"]] += 1
            if status == "agree" and (error := outputs["engine"].get("error")):
                raised[error] += 1
            if status == "disagree":
                divergent = True
                signature = _signature(outputs)
                if signature not in exceptions:
                    exceptions[signature] = (index, case, outputs)
        schedule.update(entry.production, reached, divergent)
    return start, stop, digest.hexdigest(), stats, coverage, refusals, raised, shapes, boundaries, exceptions


def _atomic_report(path, report):
    draft = path.with_suffix(".next.json")
    with draft.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps(report, indent=2) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    draft.replace(path)


def _corpus_hash(prefix, digests):
    if prefix and not digests:
        return prefix["sha256"]
    entries = list(digests)
    if prefix:
        entries.insert(0, f"legacy-prefix:{prefix['batches']}:{prefix['sha256']}\n")
    return hashlib.sha256("".join(entries).encode("ascii")).hexdigest()


def _restore(path, settings):
    checkpoint = json.loads(path.read_text(encoding="utf-8"))
    for key, expected in settings.items():
        if checkpoint.get(key, BASELINE if key == "schedule" else None) != expected:
            raise ValueError(f"{path}: checkpoint {key} does not match {expected!r}")
    counts = Counter(agree=checkpoint["agreed"], disagree=checkpoint["disagreements"], refused=checkpoint["refused"])
    batches, remainder = divmod(counts.total(), BATCH_DOCUMENTS * IDENTITIES)
    if remainder or counts.total() != checkpoint["evaluations"] or counts.total() > CASES:
        raise ValueError(f"{path}: invalid checkpoint case counts")
    if "batch_sha256" in checkpoint:
        prefix, digests = checkpoint.get("legacy_prefix"), checkpoint["batch_sha256"]
    else:
        # Old reports only retain the digest for the whole completed prefix.
        prefix = {"batches": batches, "sha256": checkpoint["corpus_sha256"]} if batches else None
        digests = []
    if (len(digests) + (prefix["batches"] if prefix else 0) != batches
            or _corpus_hash(prefix, digests) != checkpoint["corpus_sha256"]):
        raise ValueError(f"{path}: invalid checkpoint corpus digest")
    return checkpoint, counts, prefix, digests, batches


def run(seed, workers, output, mode=DIRECTED, resume=None):
    start_time = time.perf_counter()
    counts, cells, refusals, raised, shapes, boundaries = (Counter() for _ in range(6))
    known = {}
    digests = []
    prefix = None
    batches = 0
    elapsed = 0.0
    settings = {
        "seed": seed, "generator": grammar.VERSION, "schedule": mode, "batch_documents": BATCH_DOCUMENTS,
        "cases_required": CASES, "coverage_target_per_reachable_cell": CELL_TARGET,
        "versions": {"flagsmith-engine": version("flagsmith-flag-engine"), "sdk": version("flagsmith"),
                     "z3": z3.get_version_string()},
    }
    if mode == DIRECTED:
        directed = plan(seed, DOCUMENTS)
        settings["directed_adversarial_documents"] = len(directed)
    else:
        directed = {}
    if resume is None and output.exists():
        resume = output
    if resume is not None:
        saved, counts, prefix, digests, batches = _restore(resume, settings)
        cells.update({tuple(cell.split(" ")): count for cell, count in saved["coverage"].items()})
        refusals.update(saved["refusals"])
        raised.update(saved["engine_raises"])
        shapes.update(saved.get("shape_coverage", {}))
        boundaries.update(saved.get("verified_boundaries", {}))
        known.update({tuple(map(tuple, row["signature"])): row for row in saved["regressions"]})
        elapsed = saved["elapsed_seconds"]
    job_list = []
    for start in range(batches * BATCH_DOCUMENTS, DOCUMENTS, BATCH_DOCUMENTS):
        stop = min(start + BATCH_DOCUMENTS, DOCUMENTS)
        job_list.append((seed, start, stop, {index: directed[index] for index in range(start, stop)
                                             if index in directed}, mode))
    targets = tuple(cell for cell in product(grammar.OPERATORS, grammar.KINDS, grammar.OUTCOMES) if not _unreachable(*cell))

    def report(done):
        total = counts.total()
        below = {" ".join(cell): cells[cell] for cell in targets if cells[cell] < CELL_TARGET}
        status = "RUNNING"
        if done:
            status = "PASS" if total == CASES and not counts["disagree"] and not below else "FAIL"
        return {
            **settings, "status": status, "workers": workers, "evaluations": total,
            "compared": counts["agree"] + counts["disagree"], "agreed": counts["agree"], "disagreements": counts["disagree"],
            "refused": counts["refused"], "refusals": dict(refusals), "engine_raises": dict(raised),
            "coverage": {" ".join(cell): cells[cell] for cell in product(grammar.OPERATORS, grammar.KINDS, grammar.OUTCOMES)},
            **({"shape_coverage": dict(shapes), "verified_boundaries": dict(boundaries)} if mode == DIRECTED else {}),
            "below_coverage_target": below,
            "corpus_sha256": _corpus_hash(prefix, digests),
            "legacy_prefix": prefix, "batch_sha256": digests,
            "elapsed_seconds": round(elapsed + time.perf_counter() - start_time, 3),
            "regressions": list(known.values()),
        }

    output.parent.mkdir(parents=True, exist_ok=True)
    _atomic_report(output, report(False))
    # The parent commits results in document order so worker count can change.
    with multiprocessing.get_context("spawn").Pool(workers) as pool:
        for number, (start, _, digest, stats, coverage, batch_refusals, batch_raised, batch_shapes,
                     batch_boundaries, exceptions) in enumerate(
            pool.imap(batch, job_list), start=batches + 1,
        ):
            assert start == (number - 1) * BATCH_DOCUMENTS
            counts.update(stats)
            cells.update(coverage)
            refusals.update(batch_refusals)
            raised.update(batch_raised)
            shapes.update(batch_shapes)
            boundaries.update(batch_boundaries)
            digests.append(digest)
            new_disagreement = False
            for signature, (index, case, observed) in exceptions.items():
                if signature not in known:
                    known[signature] = {"document_index": index, **_minimize(case, observed)}
                    new_disagreement = True
            checkpoint = report(False)
            _atomic_report(output, checkpoint)
            if number % 5 == 0 or new_disagreement:
                print(json.dumps({key: checkpoint[key] for key in ("evaluations", "disagreements", "refused", "elapsed_seconds")}), flush=True)
    final = report(True)
    _atomic_report(output, final)
    print(json.dumps({key: final[key] for key in ("status", "evaluations", "disagreements", "refused", "elapsed_seconds")}), flush=True)
    return final["status"] == "PASS"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261128)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=min(os.cpu_count() or 1, 8))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--schedule", choices=(BASELINE, DIRECTED), default=DIRECTED)
    parser.add_argument("--resume", type=Path, help="import a checkpoint when the output does not yet exist")
    args = parser.parse_args()
    if args.resume and args.output.exists() and args.resume.resolve() != args.output.resolve():
        parser.error("resume from the existing output or choose a new output path")
    return int(not run(args.seed, args.workers, args.output, args.schedule, args.resume))


if __name__ == "__main__":
    raise SystemExit(main())
