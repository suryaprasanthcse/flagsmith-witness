"""Places where engine 11.1.2 differs from, or goes beyond, COMPILER_PIPELINE.md.

Each test asserts what O-E does in-process, and that O-R does the same or
records a specified refusal. See reports/wp04/WP04_REPORT.md for the findings.
These tests exercise the SDK path.
"""

import pytest
from flagsmith import Flagsmith
from flagsmith.offline_handlers import OfflineHandler

from orrery.reference.hashing import percentage

from .builders import condition, document, identity_override, one_condition_document, rule, segment, state, variant
from .parity import compare, engine_outcome, reference_outcome


def engine(doc, identifier="id", traits=None):
    status, _, outcome = compare(doc, identifier, traits or {})
    assert status == "agree"
    return outcome


def enabled(operator, value, prop="t", identifier="id", traits=None):
    outcome = engine(one_condition_document(operator, value, prop), identifier, traits)
    return outcome.get("error") or outcome["flags"]["f"][0]


class Document(OfflineHandler):
    def __init__(self, document):
        self.document = document

    def get_environment(self):
        return self.document


def sdk_value(doc, identifier, traits=None):
    doc = {**doc, "updated_at": "2026-11-26T00:00:00+00:00"}
    client = Flagsmith(offline_mode=True, offline_handler=Document(doc))
    return client.get_identity_flags(identifier, traits or {}).get_flag("f").value


def test_f1_semver_contains_can_be_true():
    traits = {"t": "1.2.3-rc.1+build.5"}
    assert enabled("CONTAINS", "rc.1:semver", traits=traits) is True
    assert enabled("CONTAINS", "build.5:semver", traits=traits) is True
    assert enabled("CONTAINS", "1.2.3:semver", traits=traits) is False


@pytest.mark.parametrize(("identifier", "applied"), [("42", True), ("007", False), ("1.50", False), ("-0", False)])
def test_f2_identity_override_is_dropped_for_non_canonical_numeric_identifiers(identifier, applied):
    doc = document(
        [state(1, "f", 100, value="control")],
        identity_overrides=[identity_override(identifier, [state(1, "f", 300, value="identity")])],
    )
    expected = "identity" if applied else "control"
    assert engine(doc, identifier)["flags"]["f"][1] == ["str", repr(expected)]
    assert sdk_value(doc, identifier) == expected


def test_f2_identifier_is_read_as_a_number():
    assert enabled("REGEX", "^00", "$.identity.identifier", identifier="007") is False
    assert enabled("EQUAL", "7", "$.identity.identifier", identifier="007") is True


@pytest.mark.parametrize("path", ["$.identity.identifier", "$.identity.key", "$.environment.name"])
def test_f3_a_trait_named_like_a_context_path_replaces_it(path):
    assert enabled("EQUAL", "chosen", path, traits={path: "chosen"}) is True
    assert sdk_value(one_condition_document("EQUAL", "chosen", path), "id", {path: "chosen"}) == "targeted"


def test_f3_a_trait_can_remove_the_identity_override():
    doc = document(
        [state(1, "f", 100, value="control")],
        identity_overrides=[identity_override("me", [state(1, "f", 300, value="identity")])],
    )
    assert engine(doc, "me", {"$.identity.identifier": "other"})["flags"]["f"][1] == ["str", "'control'"]


def test_f3_a_trait_can_choose_the_split_input_of_an_identity_key_split():
    bucket = percentage(["7", "env-key_id"])
    chosen = next(f"pick-{n}" for n in range(10_000) if percentage(["7", f"pick-{n}"]) > bucket)
    doc = one_condition_document("PERCENTAGE_SPLIT", repr(bucket), "$.identity.key")
    assert engine(doc)["flags"]["f"][0] is True
    assert engine(doc, traits={"$.identity.key": chosen})["flags"]["f"][0] is False


@pytest.mark.parametrize(
    ("operator", "value", "trait", "error"),
    [("MODULO", "2|0", 10**400, "OverflowError"), ("IS_SET", "", "1" * 5000, "ValueError")],
)
def test_f4_the_engine_raises_and_the_reference_refuses(operator, value, trait, error):
    doc = one_condition_document(operator, value)
    assert engine_outcome(doc, "id", {"t": trait}) == {"error": error}
    assert reference_outcome(doc, "id", {"t": trait}) == {"unsupported": "integer-out-of-range"}


def test_f4_oversized_semver_operand_is_silently_false_in_the_engine_and_refused_by_the_reference():
    doc = one_condition_document("GREATER_THAN", "1.0.0:semver")
    trait = "9" * 4301 + ".0.0"
    assert engine_outcome(doc, "id", {"t": trait})["flags"]["f"][0] is False
    assert reference_outcome(doc, "id", {"t": trait}) == {"unsupported": "integer-out-of-range"}


@pytest.mark.parametrize(
    ("constant", "trait"),
    [
        ("9" * 4301, 10),
        ("9" * 4301 + ".0.0:semver", "1.2.3"),
        ("1.2.3-" + "9" * 4301 + ":semver", "1.2.3-1"),
    ],
)
def test_oversized_configured_constants_are_modelled(constant, trait):
    assert enabled("NOT_EQUAL", constant, traits={"t": trait}) is False


def test_f5_sub_rules_are_evaluated_after_conditions_fail():
    false, broken = condition("IS_SET", "", "absent"), condition("REGEX", "[")
    doc = document([state(1, "f", 100)], [segment(7, [rule(false, rules=[rule(broken)])])])
    assert engine(doc, traits={"t": "a"}) == {"error": "error"}


def test_f6_null_condition_values():
    assert enabled("EQUAL", None, traits={"t": "None"}) is True
    assert enabled("IN", None, traits={"t": "a"}) == "AttributeError"
    assert enabled("PERCENTAGE_SPLIT", None, traits={"t": "a"}) == "TypeError"


def test_f7_control_keeps_the_targeting_reason():
    variants = [variant(1, "a", "a", 0.0)]
    doc = document(
        [state(1, "f", 100, variants=variants)],
        [segment(7, [rule()], [state(1, "f", 200, priority=0, variants=variants)])],
    )
    assert engine(doc)["flags"]["f"][2:] == ["control", "TARGETING_MATCH"]


def test_f8_split_hashes_the_normalized_trait():
    assert percentage(["7", "007"]) != percentage(["7", 7])
    doc = one_condition_document("PERCENTAGE_SPLIT", repr(percentage(["7", 7])), "t")
    assert engine(doc, traits={"t": "007"})["flags"]["f"][0] is True


@pytest.mark.parametrize("wrapper", [{"a": 1}, {}])
def test_f9_a_dict_trait_raises_on_the_sdk_path(wrapper):
    assert enabled("IS_SET", "", traits={"t": wrapper}) == "KeyError"
