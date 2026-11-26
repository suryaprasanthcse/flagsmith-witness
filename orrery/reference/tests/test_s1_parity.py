"""O-R against O-E on every S1 capture."""

from collections import Counter

from .builders import one_condition_document
from .parity import compare, run_s1, shrink


def test_s1_cases():
    rows = run_s1()
    statuses = Counter(row["status"] for row in rows)
    assert statuses == {"agree": 65, "unsupported": 2}
    # Only the composite-key-off fixture (lint L10) is refused.
    refused = [row for row in rows if row["status"] == "unsupported"]
    assert all("composite_off" in row["id"] for row in refused)
    assert {row["reference"]["unsupported"] for row in refused} == {"composite-hashing-disabled"}
    # A replay may differ from its recording only because the captures redact the environment key.
    changed = [row for row in rows if not row["recorded_matches_replay"]]
    assert all(row["stand_in_key"] for row in changed)
    assert all(row.get("reference_matches_recording_with_stand_in", True) for row in changed)


def test_a_wrong_reference_is_reported(monkeypatch):
    from orrery.reference import evaluator

    # Break the tie rule: let the last candidate win instead of the first.
    monkeypatch.setattr(
        evaluator._Evaluation,
        "contend",
        staticmethod(lambda winners, segment, payload: winners.__setitem__(payload.feature, (segment, payload))),
    )
    assert any(row["status"] == "disagree" for row in run_s1())


def test_shrink_keeps_only_what_the_failure_needs():
    case = {"document": {"items": [1, 2, 3, [4, 5]]}, "identifier": "id", "traits": {"a": 1, "b": 2}}
    smallest = shrink(case, lambda c: "b" in c["traits"] and 3 in c["document"]["items"])
    assert smallest == {"document": {"items": [3]}, "identifier": "id", "traits": {"b": 2}}


def test_an_unjustified_range_refusal_is_a_disagreement(monkeypatch):
    from orrery.reference import Reason, Unsupported, operators

    def refuse(constant, operand):
        raise Unsupported(Reason.INTEGER_OUT_OF_RANGE, "planted")

    monkeypatch.setattr(operators, "_modulo", refuse)
    document = one_condition_document("MODULO", "2|1")
    assert compare(document, "id", {"t": 3})[0] == "disagree"


def test_modelling_the_silent_semver_false_is_a_disagreement(monkeypatch):
    from orrery.reference import operators

    monkeypatch.setattr(operators, "is_digit_limit", lambda error: False)
    document = one_condition_document("EQUAL", "1.0.0:semver")
    assert compare(document, "id", {"t": "9" * 4301 + ".0.0"})[0] == "disagree"


def test_compare_marks_refusals():
    document = {"use_identity_composite_key_for_hashing": False, "api_key": "k", "name": "n"}
    document.update(feature_states=[], project={"segments": []})
    assert compare(document, "id", {})[0] == "unsupported"
