"""Condition operators against the spec truth tables and the S1 measurements."""

import re
from decimal import Decimal

import pytest
from flag_engine.context.mappers import map_any_value_to_context_value

from orrery.reference import Reason, Unsupported, operators
from orrery.reference.hashing import percentage
from orrery.reference.values import normalize

ALL_OPERATORS = (
    "EQUAL", "NOT_EQUAL", "GREATER_THAN", "GREATER_THAN_INCLUSIVE", "LESS_THAN", "LESS_THAN_INCLUSIVE",
    "CONTAINS", "NOT_CONTAINS", "REGEX", "IN", "IS_SET", "IS_NOT_SET", "MODULO",
)


def holds(operator, constant, trait):
    return operators.apply(operator, constant, normalize(trait))


@pytest.mark.parametrize(
    ("trait", "operand"),
    [
        ("10", 10), ("007", 7), ("-0", 0), ("1.50", 1.5), ("10\n", "10\n"), (" 10", " 10"), ("+10", "+10"),
        ("1_000", "1_000"), ("1e5", "1e5"), (chr(0x663), chr(0x663)), (None, None), (True, True), (["a"], "['a']"),
        ({"a": 1}, "{'a': 1}"),
    ],
)
def test_normalization(trait, operand):
    result = normalize(trait)
    assert (type(result), result) == (type(operand), operand)


@pytest.mark.parametrize("value", [Decimal("10"), Decimal("1.50"), Decimal("-0.0"), Decimal("1E+2")])
def test_decimal_normalization_matches_the_engine(value):
    result, expected = normalize(value), map_any_value_to_context_value(value)
    assert (type(result), result) == (type(expected), expected)


@pytest.mark.parametrize(
    "refused",
    [
        lambda: normalize("1" * 4301),
        lambda: normalize("-" + "0" * 4301),
        lambda: normalize([10**4300]),
        lambda: operators.apply("IN", "1", 10**4300),
        lambda: operators.apply("REGEX", "1", 10**4300),
        lambda: percentage(["7", 10**4300]),
        lambda: operators.apply("MODULO", "2|0", 10**400),
        lambda: operators.apply("MODULO", "0|0", 10**400),
    ],
)
def test_integers_out_of_range_are_refused(refused):
    with pytest.raises(Unsupported) as refusal:
        refused()
    assert refusal.value.reason == Reason.INTEGER_OUT_OF_RANGE


@pytest.mark.parametrize(
    ("operator", "constant", "trait"),
    [
        ("EQUAL", "1.0.0:semver", "9" * 4301 + ".0.0"),
        ("CONTAINS", "rc:semver", "1.0." + "9" * 4301),
        ("GREATER_THAN", "9" * 4301 + ".0.0:semver", "1.2.3"),
        ("GREATER_THAN", "1.2.3-1:semver", "1.2.3-" + "9" * 4301),
    ],
)
def test_oversized_semver_parts_are_refused(operator, constant, trait):
    with pytest.raises(Unsupported) as refusal:
        holds(operator, constant, trait)
    assert refusal.value.reason == Reason.INTEGER_OUT_OF_RANGE


def test_a_long_semver_part_that_is_never_converted_is_still_modelled():
    # The core versions already differ, so the pre-release is not compared.
    assert holds("GREATER_THAN", "1.0.0:semver", "2.0.0-" + "9" * 4301) is True


def test_the_digit_limit_boundary_is_still_modelled():
    assert normalize("1" * 4300) == int("1" * 4300)
    # A float conversion has no digit limit.
    assert normalize("1" * 5000 + ".5") == float("inf")


@pytest.mark.parametrize(
    ("operator", "constant", "trait", "expected"),
    [
        # String ordering and the semver suffix (P-01, P-14).
        ("GREATER_THAN", "9.0.0", "10.2.1", False),
        ("GREATER_THAN", "9.0.0:semver", "10.2.1", True),
        ("NOT_EQUAL", "bad:semver", "1.0.0", False),
        ("GREATER_THAN", "1.0.0-alpha.2:semver", "1.0.0-alpha.10", True),
        ("EQUAL", "1.0.0:semver", "1.0.0+build", True),
        ("EQUAL", "1.0.0:semver", "not-a-version", False),
        ("EQUAL", "1.2.3:semver", True, True),
        ("EQUAL", "1.2.3:semver", 1, False),
        # Boolean casting (P-02).
        ("EQUAL", "FALSE", True, True),
        ("EQUAL", "0", True, True),
        ("EQUAL", "", True, True),
        ("EQUAL", "False", False, True),
        ("EQUAL", "false", False, True),
        ("GREATER_THAN", "False", True, True),
        # Cast failures (P-06).
        ("NOT_EQUAL", "abc", 10, False),
        ("GREATER_THAN", "7.5", 10, False),
        ("EQUAL", " 10\n", 10, True),
        ("EQUAL", "1_0", 10, True),
        # Number-like strings (P-07).
        ("GREATER_THAN", "9", "10", True),
        ("GREATER_THAN", "9", " 10", False),
        # Containment.
        ("CONTAINS", "b", "abc", True),
        ("CONTAINS", "1", 100, False),
        ("NOT_CONTAINS", "z", "abc", True),
        ("NOT_CONTAINS", "z", 100, False),
        # REGEX anchors at the start only (P-03).
        ("REGEX", r".*@acme\.com", "x@acme.com.evil.io", True),
        ("REGEX", "b", "abc", False),
        ("REGEX", "abc$", "abc\n", True),
        ("REGEX", "^1", 10, True),
        ("REGEX", "^True$", True, True),
        # IN (P-04).
        ("IN", "US, UK", "UK", False),
        ("IN", "US, UK", " UK", True),
        ("IN", '["UK"]', "UK", True),
        ("IN", "[1]", 1, True),
        ("IN", "[1]", 1.0, False),
        ("IN", "[1]", True, False),
        ("IN", "[[1]]", "[1]", True),
        ("IN", "", "", True),
        ("IN", "[UK", "[UK", True),
        ("IN", ["a", 2], 2, True),
        # MODULO (P-13).
        ("MODULO", "2|1", True, True),
        ("MODULO", "2|1.5", 3.5, True),
        ("MODULO", "-2|-1", 3, True),
        ("MODULO", "a|b", 3, False),
        ("MODULO", "2", 3, False),
        ("MODULO", "1|2|3", 3, False),
        ("MODULO", "", 3, False),
        ("MODULO", "2|1", "abc", False),
    ],
)
def test_operator(operator, constant, trait, expected):
    assert holds(operator, constant, trait) is expected


@pytest.mark.parametrize("operator", ALL_OPERATORS)
def test_missing_trait_matches_only_is_not_set(operator):
    assert operators.apply(operator, "a", None) is (operator == "IS_NOT_SET")


def test_unknown_operator_does_not_match():
    assert holds("STARTS_WITH", "a", "abc") is False


@pytest.mark.parametrize(
    ("operator", "constant", "trait", "error"),
    [
        ("REGEX", "[", "a", re.error),
        ("MODULO", "0|0", 3, ZeroDivisionError),
    ],
)
def test_unguarded_errors_propagate(operator, constant, trait, error):
    with pytest.raises(error):
        holds(operator, constant, trait)


@pytest.mark.parametrize(
    ("constant", "expected"), [("rc.1:semver", True), ("build.5:semver", True), ("1.2.3:semver", False)]
)
def test_semver_contains_searches_version_parts(constant, expected):
    """The spec says CONTAINS is false for ':semver'; engine 11.1.2 can answer true."""
    assert holds("CONTAINS", constant, "1.2.3-rc.1+build.5") is expected
