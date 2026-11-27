from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids
import pytest
import z3

from compiler.conditions import Outcome, compile_condition
from compiler.extended_conditions import BUCKETS, residue
from compiler.ir import Condition
from compiler.operands import Kind


@pytest.mark.parametrize(("pattern", "operand", "expected"), [
    ("a", "ab", True),
    ("^a", "ba", False),
    ("a$", "a\n", True),
    (r"a\Z", "a\n", False),
    ("^.$", "\n", False),
    (r"\d$", "٣", True),
    (r"\w+$", "\U00030000", True),
    (r"^\D+\s$", "word\t", True),
    (r"(?:xy|ab){2,3}?", "xyabZ", True),
    (r"\A[1-3]{2}\Z", 23, True),
    (r"^Tru.$", True, True),
    (r"^nan$", float("nan"), True),
    (r"(a)\1", "aa", True),
    ("[", None, False),
])
def test_regex_subset_and_concrete_abstract_cases(pattern, operand, expected):
    compiled = compile_condition(Condition("REGEX", "t", pattern))
    assert compiled.evaluate(operand) == compiled.evaluate_z3(operand) == Outcome(matched=expected)


def test_regex_invalid_pattern_raises_only_on_a_present_operand():
    compiled = compile_condition(Condition("REGEX", "t", "["))
    assert compiled.evaluate_z3("present") == Outcome(raises="error")
    assert compiled.evaluate_z3(None) == Outcome(matched=False)


@pytest.mark.parametrize(("constant", "operand", "expected"), [
    ("-3|-1", 2, Outcome(matched=True)),
    ("3|1", -2, Outcome(matched=True)),
    ("2|0", False, Outcome(matched=True)),
    ("-0|0", True, Outcome(raises="ZeroDivisionError")),
    ("2.5|0.5", 3.0, Outcome(matched=True)),
    ("2|0", 10**400, Outcome(unsupported="integer-out-of-range")),
    ("2|0", "a", Outcome(matched=False)),
    ("bad|b", 2, Outcome(matched=False)),
])
def test_modulo_matches_python_with_explicit_errors_and_refusals(constant, operand, expected):
    compiled = compile_condition(Condition("MODULO", "t", constant))
    assert compiled.evaluate(operand) == compiled.evaluate_z3(operand) == expected


def test_split_threshold_is_inclusive_for_legacy_context_and_normalized_trait_sources():
    ident = "env-key_witness"
    for property_name, raw, subject in [("", None, ident), ("$.identity.key", None, ident), ("t", "007", 7)]:
        threshold = BUCKETS[residue("7", subject)]
        assert threshold == get_hashed_percentage_for_object_ids(["7", subject])
        compiled = compile_condition(Condition("PERCENTAGE_SPLIT", property_name, repr(threshold)), segment_key="7")
        assert compiled.evaluate_z3(raw, identity_key=ident) == Outcome(matched=True)


def test_split_uses_supplied_identity_site_and_residue():
    bucket = z3.Int("test-residue")
    bundle = compile_condition(
        Condition("PERCENTAGE_SPLIT", "$.identity.key", repr(BUCKETS[4999])),
        segment_key="7", identity_residue=bucket, identity_source=z3.BoolVal(True),
    )
    solver = z3.Solver()
    solver.add(bundle.domain, bundle.operand.tag == Kind.STRING, bucket == 4999, z3.Not(bundle.matched))
    assert solver.check() == z3.unsat
    solver = z3.Solver()
    solver.add(bundle.domain, bundle.operand.tag == Kind.STRING, bucket == 5000, bundle.matched)
    assert solver.check() == z3.unsat


@pytest.mark.parametrize(("operator", "constant", "operand", "matches"), [
    ("GREATER_THAN", "1.2.3:semver", "1.10.0", True),
    ("LESS_THAN", "1.2.3:semver", "1.2.3-rc.1", True),
    ("LESS_THAN", "1.2.3-alpha.10:semver", "1.2.3-alpha.2", True),
    ("EQUAL", "1.2.3:semver", "1.2.3+build-9", True),
    ("EQUAL", "1.2.3:semver", "01.2.3", False),
    ("EQUAL", "1.2.3:semver", True, True),
    ("CONTAINS", "rc.1:semver", "1.2.3-rc.1", True),
    ("CONTAINS", "build-9:semver", "1.2.3+build-9", True),
    ("CONTAINS", r"\u{61}:semver", "1.2.3-a", False),
    ("NOT_CONTAINS", "rc.1:semver", "1.2.3-rc.1", True),
])
def test_typed_semver_matches(operator, constant, operand, matches):
    compiled = compile_condition(Condition(operator, "t", constant))
    assert compiled.evaluate(operand) == compiled.evaluate_z3(operand) == Outcome(matched=matches)


def test_semver_keeps_long_configuration_constants_and_refuses_long_input_when_read():
    long_part = "9" * 4301
    configured = compile_condition(Condition("NOT_EQUAL", "t", f"1.2.3-{long_part}:semver"))
    assert configured.lints == ("L17",)
    assert configured.evaluate_z3("1.2.3-a") == Outcome(matched=False)
    assert configured.evaluate_z3("1.2.4-a") == Outcome(matched=True)
    input_dependent = compile_condition(Condition("EQUAL", "t", "1.2.3-1:semver"))
    assert input_dependent.evaluate_z3(f"1.2.3-{long_part}") == Outcome(unsupported="integer-out-of-range")
