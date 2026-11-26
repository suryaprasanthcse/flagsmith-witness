"""Rules, precedence, splits, context paths and scope limits."""

import ast
import hashlib
import math
import re
from pathlib import Path

import pytest

from orrery import reference
from orrery.reference import CompositeKeyDisabled, Reason, Unsupported, evaluate
from orrery.reference.hashing import percentage

from .builders import (
    condition,
    document,
    identity_override,
    one_condition_document,
    rule,
    segment,
    state,
    variant,
)

TRUE = condition("IS_NOT_SET", "", "absent")
FALSE = condition("IS_SET", "", "absent")
BROKEN = condition("REGEX", "[", "t")


def matches(rules, traits=None):
    doc = document([state(1, "f", 100)], [segment(7, rules)])
    return evaluate(doc, "id", traits).segments == ["segment-7"]


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        ([], False),
        ([rule()], True),
        ([rule(type="ANY")], True),
        ([rule(type="NONE")], True),
        ([rule(TRUE, FALSE)], False),
        ([rule(FALSE, TRUE, type="ANY")], True),
        ([rule(FALSE, FALSE, type="NONE")], True),
        ([rule(FALSE, TRUE, type="NONE")], False),
        ([rule(TRUE), rule(FALSE)], False),
        ([rule(TRUE, rules=[rule(FALSE)])], False),
        ([rule(FALSE, type="ANY", rules=[rule(TRUE)])], False),
        ([rule(TRUE, type="NONE", rules=[rule(TRUE)])], False),
    ],
)
def test_rules(rules, expected):
    assert matches(rules) is expected


def test_short_circuit_hides_a_raising_condition_within_one_list():
    assert matches([rule(FALSE, BROKEN)], {"t": "a"}) is False
    assert matches([rule(TRUE, BROKEN, type="ANY")], {"t": "a"}) is True


def test_sub_rules_are_evaluated_after_failing_conditions():
    with pytest.raises(re.error):
        matches([rule(FALSE, rules=[rule(BROKEN)])], {"t": "a"})
    with pytest.raises(re.error):
        matches([rule(BROKEN, rules=[rule(FALSE)])], {"t": "a"})


def test_an_unreached_out_of_range_condition_is_not_refused():
    huge = condition("MODULO", "2|0")
    assert matches([rule(FALSE, huge)], {"t": 10**400}) is False
    with pytest.raises(Unsupported):
        matches([rule(huge)], {"t": 10**400})


def overridden(*priorities):
    """One feature, one matching segment per priority; returns the winning value."""
    segments = [
        segment(index, [rule()], [state(1, "f", 200 + index, value=f"s{index}", priority=priority)])
        for index, priority in enumerate(priorities, start=1)
    ]
    return evaluate(document([state(1, "f", 100, value="control")], segments), "id").flags["f"]


def test_priority_order_and_ties():
    assert overridden(1, 0).value == "s2"
    assert overridden(0, 0).value == "s1"
    assert overridden(None, 5).value == "s2"
    assert overridden(None, None).value == "s1"
    assert overridden(0).reason_class == "TARGETING_MATCH"


def test_reason_without_a_match():
    doc = document(
        [state(1, "f", 100, value="control"), state(2, "g", 101, value="control")],
        [segment(7, [rule(FALSE)], [state(1, "f", 200, priority=0)])],
    )
    flags = evaluate(doc, "id").flags
    assert (flags["f"].reason_class, flags["g"].reason_class) == ("DEFAULT", "STATIC")


def test_identity_override_beats_every_segment():
    doc = document(
        [state(1, "f", 100, value="control")],
        [segment(7, [rule()], [state(1, "f", 200, value="segment", priority=-1000)])],
        [identity_override("me", [state(1, "f", 300, value="identity")])],
    )
    assert evaluate(doc, "me").flags["f"].value == "identity"
    assert evaluate(doc, "you").flags["f"].value == "segment"


@pytest.mark.parametrize(("identifier", "applies"), [("42", True), ("007", False), ("1.50", False)])
def test_identity_override_needs_a_canonical_numeric_identifier(identifier, applies):
    """The identifier is normalized like a trait before IN compares it as a string."""
    doc = document(
        [state(1, "f", 100, value="control")],
        identity_overrides=[identity_override(identifier, [state(1, "f", 300, value="identity")])],
    )
    assert evaluate(doc, identifier).flags["f"].value == ("identity" if applies else "control")


def split_flag(weights, identifier="id", keys=("a", "b", "c")):
    variants = [variant(row, keys[row - 1], keys[row - 1], weight) for row, weight in enumerate(weights, start=1)]
    doc = document([state(1, "f", 100, value="default", variants=variants)])
    return evaluate(doc, identifier).flags["f"]


def test_variant_boundaries_are_half_open():
    bucket = percentage(["100", "env-key_id"])
    assert 0 < bucket < 100
    assert split_flag([bucket, 100]).variant == "b"
    assert split_flag([math.nextafter(bucket, 101), 100]).variant == "a"


def test_unallocated_weight_leaves_control():
    flag = split_flag([0.0])
    assert (flag.variant, flag.value, flag.reason_class) == ("control", "default", "STATIC")
    assert split_flag([100.0]).reason_class == "SPLIT"


def test_variants_are_walked_by_priority_not_list_order():
    variants = [variant(2, "late", "late", 100.0), variant(1, "early", "early", 100.0)]
    doc = document([state(1, "f", 100, variants=variants)])
    assert evaluate(doc, "id").flags["f"].variant == "early"


def test_variant_without_a_key():
    flag = split_flag([100.0], keys=(None,))
    assert (flag.variant, flag.reason_class) == (None, "SPLIT")


@pytest.mark.parametrize(
    ("prop", "ids"),
    [("", ["7", "env-key_id"]), ("$.identity.key", ["7", "env-key_id"]), ("t", ["7", 7])],
)
def test_percentage_split_is_inclusive(prop, ids):
    bucket = percentage(ids)
    traits = {"t": "007"}  # normalized to the integer 7 before hashing
    for threshold, expected in ((bucket, True), (math.nextafter(bucket, -1), False)):
        doc = one_condition_document("PERCENTAGE_SPLIT", repr(threshold), prop)
        assert evaluate(doc, "id", traits).flags["f"].enabled is expected


def test_percentage_split_unparsable_or_missing():
    for value, prop in (("abc", ""), ("nan", ""), ("100", "absent")):
        assert evaluate(one_condition_document("PERCENTAGE_SPLIT", value, prop), "id").flags["f"].enabled is False


def test_top_residue_hashes_again():
    for n in range(200_000):
        digest = hashlib.md5(f"seg,{n}".encode()).hexdigest()
        if int(digest, 16) % 9999 == 9998:
            again = int(hashlib.md5(f"seg,{n},seg,{n}".encode()).hexdigest(), 16)
            assert percentage(["seg", n]) == (again % 9999) / 9998 * 100
            return
    pytest.fail("no id with the top residue")


@pytest.mark.parametrize(
    ("prop", "value", "traits", "expected"),
    [
        ("$.identity.identifier", "me", {}, True),
        ("$.identity.key", "env-key_me", {}, True),
        ("$.environment.name", "Probe", {}, True),
        ("$.environment.key", "env-key", {}, True),
        ("$.identity.traits.t", "x", {"t": "x"}, True),
        ("$.nothing", "x", {}, False),
        # A trait named like a path wins over the context value.
        ("$.identity.identifier", "spoof", {"$.identity.identifier": "spoof"}, True),
        # Not valid JSONPath, so only a trait name.
        ("$.not a path", "x", {"$.not a path": "x"}, True),
        ("$.not a path", "x", {}, False),
        ("$.identity.traits.a-b", "x", {"a-b": "x"}, True),
    ],
)
def test_context_paths(prop, value, traits, expected):
    doc = one_condition_document("EQUAL", value, prop)
    assert evaluate(doc, "me", traits).flags["f"].enabled is expected


def test_trait_wrapper_dict():
    assert evaluate(one_condition_document("EQUAL", "x"), "id", {"t": {"value": "x"}}).flags["f"].enabled
    with pytest.raises(KeyError):
        evaluate(one_condition_document("EQUAL", "x"), "id", {"t": {"other": "x"}})


def dependency_document(upstream_value, downstream_prop, expected):
    return document(
        [state(1, "up", 100, enabled=False, value="off"), state(2, "down", 101, value="off")],
        [
            segment(1, [rule(condition("EQUAL", expected, downstream_prop))], [state(2, "down", 200, priority=0)]),
            segment(2, [rule(TRUE)], [state(1, "up", 201, value=upstream_value, priority=0)]),
        ],
    )


@pytest.mark.parametrize(
    ("prop", "expected"),
    [
        ("$.flags.up.enabled", "true"),
        ("$.flags.up.value", "10"),
        ("$.flags.up.reason", "TARGETING_MATCH; segment=segment-2"),
        ("$.flags.up.name", "up"),
    ],
)
def test_flag_dependency_reads_the_resolved_flag(prop, expected):
    assert evaluate(dependency_document("10", prop, expected), "id").flags["down"].enabled
    assert evaluate(dependency_document("10", prop, expected), "id").flags["down"].value == "targeted"


def test_circular_dependency_is_unsupported():
    doc = document(
        [state(1, "f", 100)],
        [segment(1, [rule(condition("EQUAL", "true", "$.flags.f.enabled"))], [state(1, "f", 200, priority=0)])],
    )
    with pytest.raises(Unsupported) as refusal:
        evaluate(doc, "id")
    assert refusal.value.reason == Reason.CIRCULAR_FLAG_DEPENDENCY


@pytest.mark.parametrize(
    ("prop", "reason"),
    [
        ("$.identity['key']", Reason.UNSUPPORTED_JSONPATH),
        ("$.features.f.enabled", Reason.UNMODELLED_CONTEXT_ROOT),
        ("$.segments", Reason.UNMODELLED_CONTEXT_ROOT),
    ],
)
def test_unmodelled_paths_are_refused(prop, reason):
    doc = one_condition_document("EQUAL", "x", prop)
    with pytest.raises(Unsupported) as refusal:
        evaluate(doc, "id")
    assert refusal.value.reason == reason


def test_flag_metadata_is_refused():
    # Read from another feature: reading its own flag would be a cycle first.
    with pytest.raises(Unsupported) as refusal:
        evaluate(dependency_document("on", "$.flags.up.metadata.id", "x"), "id")
    assert refusal.value.reason == Reason.FLAG_METADATA


def test_composite_hashing_disabled_is_refused():
    doc = document([state(1, "f", 100)])
    doc["use_identity_composite_key_for_hashing"] = False
    with pytest.raises(CompositeKeyDisabled) as refusal:
        evaluate(doc, "id")
    assert refusal.value.reason == Reason.COMPOSITE_HASHING_DISABLED


def test_reference_imports_neither_the_engine_nor_the_compiler():
    forbidden = {"flag_engine", "flagsmith", "compiler"}
    for path in Path(reference.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            assert not forbidden & {name.split(".")[0] for name in names}, path.name
