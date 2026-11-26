import z3
import pytest

from compiler.conditions import Outcome, compile_condition
from compiler.ir import Condition
from compiler.operands import Kind


@pytest.mark.parametrize(("op", "constant", "trait", "expected"), [
    ("EQUAL", "7", "007", True),
    ("NOT_EQUAL", "bad", 1, False),
    ("NOT_EQUAL", "nan", float("nan"), True),
    ("EQUAL", "-0.0", 0.0, True),
    ("LESS_THAN", "5e-324", 0.0, True),
    ("GREATER_THAN", "False", True, True),
    ("GREATER_THAN", "", "\U0010ffff", True),
    ("EQUAL", r"\u{61}", "a", False),
    ("EQUAL", r"\u{61}", r"\u{61}", True),
    ("CONTAINS", "\x00", "a\x00b", True),
    ("NOT_CONTAINS", "", 2, False),
    ("IN", "[1, true]", 1.0, False),
    ("IN", "[1, true]", "001", True),
    ("IN", "US, UK", "UK", False),
    ("IS_NOT_SET", "", None, True),
])
def test_ground_condition(op, constant, trait, expected):
    bundle = compile_condition(Condition(op, "t", constant))
    assert bundle.evaluate(trait) == bundle.evaluate_z3(trait) == Outcome(matched=expected)


def test_null_path_difference_and_raising_outcome():
    condition = Condition("IN", "t", None)
    sdk = compile_condition(condition)
    api = compile_condition(condition, path="api")
    assert sdk.evaluate_z3(None) == Outcome(raises="AttributeError")
    assert api.evaluate_z3("") == Outcome(matched=True)
    assert sdk.evaluate_z3({}) == Outcome(raises="KeyError")


def test_long_constant_lints_and_remains_modelled():
    bundle = compile_condition(Condition("NOT_EQUAL", "t", "9" * 4301))
    assert bundle.lints == ("L17",)
    assert bundle.evaluate_z3(42) == Outcome(matched=False)
    assert bundle.evaluate_z3("9" * 4301) == Outcome(unsupported="integer-out-of-range")
    assert compile_condition(Condition("EQUAL", "t", "9" * 4300)).lints == ()


def test_typed_string_domain_excludes_number_like_lexemes():
    bundle = compile_condition(Condition("IS_SET", "t", ""))
    solver = z3.Solver()
    v = bundle.operand
    solver.add(v.domain(), v.tag == Kind.STRING, v.string == "007")
    assert solver.check() == z3.unsat
