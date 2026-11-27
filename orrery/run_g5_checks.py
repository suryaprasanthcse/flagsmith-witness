"""Exercise the dual-confirmation and refinement gate with pinned SDK fixtures."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from orrery.confirmation import Observation, audit, confirm, local_oracle
from orrery.reference.tests.builders import one_condition_document
from orrery.synthesis import Witness


def _proposal(role):
    witness = Witness("g5-fixture", {"role": role}, "sdk", (), None, 1, "1")
    return SimpleNamespace(status="CANDIDATE", reason=None, witness=witness)


def cases():
    document = one_condition_document("EQUAL", "staff", "role")
    local = local_oracle(document)
    allowed_result = local(_proposal("staff").witness)
    false_result = local(_proposal("guest").witness)

    def assert_enabled(observed, witness):
        return bool(observed.flags and observed.flags.get("f", {}).get("enabled"))

    def staff(_):
        return _proposal("staff")

    def rejected_first(rejected):
        return _proposal("staff" if rejected else "guest")

    broken = local_oracle(one_condition_document("REGEX", "[", "role"))
    return {
        "two_confirmations": confirm(staff, local, assert_enabled, oracle_b=lambda _: allowed_result),
        "offline": confirm(staff, local, assert_enabled),
        "pending_admission": confirm(staff, local, assert_enabled, gate=True),
        "divergent": confirm(staff, local, assert_enabled, oracle_b=lambda _: false_result),
        "exact_model_refuted": confirm(lambda _: _proposal("guest"), local, assert_enabled),
        "refined_then_confirmed": confirm(rejected_first, local, assert_enabled, oracle_b=lambda _: allowed_result,
                                          can_refine=lambda *_: True),
        "refinement_exhausted": confirm(lambda _: _proposal("guest"), local, assert_enabled,
                                        can_refine=lambda *_: True),
        "raises_confirmed": confirm(staff, broken, lambda observed, _: observed.raises == "error",
                                    oracle_b=lambda _: Observation(http_status=500)),
        "raises_disagreed": confirm(staff, broken, lambda observed, _: observed.raises == "error",
                                    oracle_b=lambda _: Observation(raises="ValueError")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    decisions = cases()
    outcomes = {name: item.status for name, item in decisions.items()}
    expected = {
        "two_confirmations": "VIOLATED", "offline": "UNKNOWN", "pending_admission": "CANDIDATE",
        "divergent": "DIVERGENT", "exact_model_refuted": "UNKNOWN", "refined_then_confirmed": "VIOLATED",
        "refinement_exhausted": "UNKNOWN", "raises_confirmed": "VIOLATED", "raises_disagreed": "DIVERGENT",
    }
    summary = audit(decisions.values())
    report = {"fixture_cases": len(decisions), "status": outcomes, "oracle_b": "fixture adapter",
              "refinement_rounds": {name: len(item.rejected) for name, item in decisions.items()}, **summary}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"fixtures": len(decisions), **summary}))
    return int(outcomes != expected or summary["missing_confirmation"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
