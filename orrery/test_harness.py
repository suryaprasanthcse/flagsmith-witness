import json
import math
import time

import pytest

from orrery.harness import GATES, GateRequest, Measurement, discrepancies, main, minimize, run_gate
from orrery.worker import Observation, OracleWorker


def test_worker_returns_values_and_exception_classes_and_exits():
    with OracleWorker(math.sqrt) as evaluate:
        assert evaluate(9) == Observation("returned", 3.0)
        assert evaluate(-1) == Observation("raises", "ValueError")
        assert evaluate(16) == Observation("returned", 4.0)
        worker = evaluate.process
    assert evaluate.process is None
    with pytest.raises(ValueError, match="closed"):
        worker.is_alive()


def test_timed_out_worker_is_stopped_and_replaced():
    with OracleWorker(time.sleep, timeout=0.2) as evaluate:
        assert evaluate(2) == Observation("engine-timeout")
        assert evaluate.process is None
        assert evaluate(0) == Observation("returned")


@pytest.mark.parametrize("gate", GATES)
def test_absent_gate_adapter_marks_measurement_missing(gate):
    assert run_gate(GateRequest(gate, "smoke"))["status"] == "[unmeasured]"


@pytest.mark.parametrize(("mode", "required"), [("smoke", 10_000), ("full", 1_000_000)])
def test_g1_requires_the_existing_case_threshold_and_no_failures(mode, required):
    request = GateRequest("G1", mode)
    assert run_gate(request, lambda _: Measurement(required - 1, 0, True, {}))["status"] == "fail"
    assert run_gate(request, lambda _: Measurement(required, 0, True, {}))["status"] == "pass"
    assert run_gate(request, lambda _: Measurement(required, 1, True, {}))["status"] == "fail"


def test_triage_records_all_available_disagreements_and_preserves_json_types():
    observations = {
        "engine": Observation("returned", {"f": 1}),
        "reference": Observation("returned", {"f": 1.0}),
        "interpreter": Observation("raises", "TypeError"),
        "z3": Observation("returned", {"f": 1}),
        "api": Observation("engine-timeout"),
    }
    assert discrepancies(observations) == (
        ("compiler-internal", "interpreter", "z3"),
        ("compiler", "interpreter", "engine"),
        ("reference-or-version", "reference", "engine"),
    )


def test_minimizer_preserves_the_discrepancy_signature():
    noisy = {"document": {"items": [1, 2, 3]}, "traits": {"wanted": True, "noise": False}}

    def observe(case):
        return {
            "engine": Observation("returned", False),
            "z3": Observation("returned", case["traits"].get("wanted", False)),
        }

    smaller = minimize(noisy, observe)
    assert smaller == {"document": {"items": []}, "traits": {"wanted": True}}
    assert discrepancies(observe(smaller)) == discrepancies(observe(noisy))


def test_cli_writes_missing_adapter_evidence(tmp_path):
    output = tmp_path / "gate.json"
    assert main(["G2", "--output", str(output)]) == 2
    assert json.loads(output.read_bytes())["status"] == "[unmeasured]"
