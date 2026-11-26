"""Gate adapters and discrepancy triage for the Orrery."""

import argparse
import json
import platform
from dataclasses import asdict, dataclass
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from orrery.reference.tests.parity import shrink

GATES = {
    "G1": "Compiler differential",
    "G2": "Live API differential",
    "G3": "Bounded contradiction check",
    "G4": "Planted-fault benchmark",
    "G7": "Proof latency",
}
G1_COUNTS = {"smoke": 10_000, "full": 1_000_000}


@dataclass(frozen=True)
class GateRequest:
    gate: str
    mode: str


@dataclass(frozen=True)
class Measurement:
    compared: int
    failures: int
    passed: bool
    details: dict


def _version(package):
    try:
        return version(package)
    except PackageNotFoundError:
        return "[unmeasured]"


def run_gate(request, runner=None):
    if request.gate not in GATES or request.mode not in G1_COUNTS:
        raise ValueError("Unknown Orrery gate or mode")
    result = {
        **asdict(request),
        "purpose": GATES[request.gate],
        "versions": {
            "python": platform.python_version(),
            "flagsmith-engine": _version("flagsmith-flag-engine"),
            "flagsmith-sdk": _version("flagsmith"),
            "z3-solver": _version("z3-solver"),
        },
    }
    if runner is None:
        return {**result, "status": "[unmeasured]", "reason": "No gate adapter was supplied"}
    measured = runner(request)
    if not isinstance(measured, Measurement) or min(measured.compared, measured.failures) < 0:
        raise ValueError("Gate adapter returned an invalid measurement")
    passes = measured.passed and measured.failures == 0
    if request.gate == "G1":
        minimum = G1_COUNTS[request.mode]
        passes &= measured.compared >= minimum
        result["required_comparisons"] = minimum
    return {**result, **asdict(measured), "passed": passes, "status": "pass" if passes else "fail"}


def discrepancies(results):
    """Return all observed disagreements in the normalized oracle records."""
    pairs = (
        ("interpreter", "z3", "compiler-internal"),
        ("z3", "engine", "compiler"),
        ("interpreter", "engine", "compiler"),
        ("reference", "engine", "reference-or-version"),
        ("api", "engine", "platform"),
    )

    def comparable(record):
        return record is not None and record.state in ("returned", "raises")

    findings = []
    for left, right, reason in pairs:
        a, b = results.get(left), results.get(right)
        if comparable(a) and comparable(b):
            if json.dumps(asdict(a), sort_keys=True) != json.dumps(asdict(b), sort_keys=True):
                findings.append((reason, left, right))
    return tuple(findings)


def minimize(case, observe):
    signature = discrepancies(observe(case))
    if not signature:
        raise ValueError("Minimization needs an observed disagreement")
    return shrink(case, lambda candidate: discrepancies(observe(candidate)) == signature)


def _adapter(reference):
    module, separator, function = reference.partition(":")
    if not separator or not module or not function:
        raise ValueError("Adapter must be module:function")
    return getattr(import_module(module), function)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", choices=GATES)
    parser.add_argument("--mode", choices=G1_COUNTS, default="smoke")
    parser.add_argument("--adapter", help="Importable module:function returning a Measurement")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    runner = _adapter(args.adapter) if args.adapter else None
    report = run_gate(GateRequest(args.gate, args.mode), runner)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return {"pass": 0, "fail": 1, "[unmeasured]": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
