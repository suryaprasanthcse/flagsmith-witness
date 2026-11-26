"""Compile and interpret individual WP06 condition predicates."""

import json
import operator
import re
from dataclasses import dataclass

import z3

from .ir import Condition
from .operands import MAX_CODE_POINT, Kind, Operand, UnsupportedOperand, float_term, normalize, string_term

_COMPARISONS = {
    "EQUAL": operator.eq, "NOT_EQUAL": operator.ne,
    "GREATER_THAN": operator.gt, "GREATER_THAN_INCLUSIVE": operator.ge,
    "LESS_THAN": operator.lt, "LESS_THAN_INCLUSIVE": operator.le,
}
_FP_COMPARISONS = {
    "EQUAL": z3.fpEQ, "NOT_EQUAL": lambda a, b: z3.Not(z3.fpEQ(a, b)),
    "GREATER_THAN": z3.fpGT, "GREATER_THAN_INCLUSIVE": z3.fpGEQ,
    "LESS_THAN": z3.fpLT, "LESS_THAN_INCLUSIVE": z3.fpLEQ,
}
OPERATORS = (*_COMPARISONS, "CONTAINS", "NOT_CONTAINS", "IN", "IS_SET", "IS_NOT_SET")
_LONG_DIGIT_RUN = re.compile(r"\d{4301}")
_DECIMAL_INTEGER = re.compile(r"0|-?[1-9][0-9]*")


@dataclass(frozen=True)
class Outcome:
    matched: bool | None = None
    raises: str | None = None
    unsupported: str | None = None


def _cast(convert, value):
    try:
        return convert(value)
    except (ValueError, TypeError):
        return None


def _members(constant):
    if isinstance(constant, list):
        parsed = constant
    elif constant.startswith("["):
        try:
            parsed = json.loads(constant)
        except ValueError:
            parsed = constant.split(",")
    else:
        parsed = constant.split(",")
    return frozenset(str(member) for member in parsed)


def _integer_members(members):
    result = []
    for member in sorted(members):
        if _DECIMAL_INTEGER.fullmatch(member) and (value := _cast(int, member)) is not None:
            result.append(value)
    return tuple(result)


@dataclass(frozen=True)
class _Analysis:
    constant: object
    text: str
    integer: int | None
    floating: float | None
    boolean: bool
    members: frozenset
    integers: tuple[int, ...]
    error: str | None
    lints: tuple[str, ...]


def _analyze(condition, path):
    c = "" if path == "api" and condition.value is None else condition.value
    bad_in = condition.operator == "IN" and not isinstance(c, (str, list))
    members = _members(c) if condition.operator == "IN" and not bad_in else frozenset()
    lints = ("L17",) if isinstance(c, str) and _LONG_DIGIT_RUN.search(c) else ()
    return _Analysis(
        c, str(c), _cast(int, c), _cast(float, c), c not in ("false", "False"),
        members, _integer_members(members), "AttributeError" if bad_in else None, lints,
    )


def _interpret(op, analysis, kind, value):
    if op == "IS_SET":
        return kind != Kind.MISSING
    if op == "IS_NOT_SET":
        return kind == Kind.MISSING
    if op == "IN":
        if kind == Kind.STRING:
            return value in analysis.members
        return kind == Kind.INTEGER and value in analysis.integers
    if kind == Kind.MISSING:
        return False
    if op in ("CONTAINS", "NOT_CONTAINS"):
        return kind == Kind.STRING and ((analysis.text in value) == (op == "CONTAINS"))
    constant = {
        Kind.STRING: analysis.text, Kind.INTEGER: analysis.integer,
        Kind.FLOAT: analysis.floating, Kind.BOOL: analysis.boolean,
    }[kind]
    return constant is not None and _COMPARISONS[op](value, constant)


def _string_predicate(op, analysis, variable):
    strings = analysis.members if op == "IN" else (analysis.text,)
    if any(ord(char) >= MAX_CODE_POINT for text in strings for char in text):
        atom = z3.FreshBool("out-of-alphabet")
        return atom, atom
    if op == "IN":
        return z3.Or(*(variable == string_term(member) for member in sorted(strings))), None
    constant = string_term(analysis.text)
    if op in ("CONTAINS", "NOT_CONTAINS"):
        contains = z3.Contains(variable, constant)
        return (contains if op == "CONTAINS" else z3.Not(contains)), None
    return _COMPARISONS[op](variable, constant), None


def _formula(op, analysis, operand):
    if analysis.error:
        return z3.BoolVal(False), None
    if op == "IS_SET":
        return operand.tag != Kind.MISSING, None
    if op == "IS_NOT_SET":
        return operand.tag == Kind.MISSING, None
    text, abstraction = _string_predicate(op, analysis, operand.string)
    cases = [z3.And(operand.tag == Kind.STRING, text)]
    if op == "IN":
        in_int = z3.Or(*(operand.integer == value for value in analysis.integers))
        cases.append(z3.And(operand.tag == Kind.INTEGER, in_int))
    if op in _COMPARISONS:
        compare = _COMPARISONS[op]
        if analysis.integer is not None:
            cases.append(z3.And(operand.tag == Kind.INTEGER, compare(operand.integer, analysis.integer)))
        if analysis.floating is not None:
            match = _FP_COMPARISONS[op](operand.floating, float_term(analysis.floating))
            cases.append(z3.And(operand.tag == Kind.FLOAT, match))
        boolean_as_int = z3.If(operand.boolean, 1, 0)
        cases.append(z3.And(operand.tag == Kind.BOOL, compare(boolean_as_int, int(analysis.boolean))))
    return z3.Or(*cases), abstraction


def concrete_bool(term):
    if z3.is_true(term) or z3.is_false(term):
        return z3.is_true(term)
    solver = z3.Solver()
    yes = solver.check(term)
    no = solver.check(z3.Not(term))
    if yes == z3.sat and no == z3.unsat:
        return True
    if yes == z3.unsat and no == z3.sat:
        return False
    raise RuntimeError("Concrete condition did not determine a Boolean output")


@dataclass(frozen=True)
class CompiledCondition:
    condition: Condition
    path: str
    operand: Operand
    analysis: _Analysis
    matched: z3.BoolRef
    raises: z3.SeqRef
    text_abstraction: z3.BoolRef | None

    @property
    def lints(self):
        return self.analysis.lints

    def evaluate(self, value):
        try:
            kind, value = normalize(value, self.path)
        except UnsupportedOperand as error:
            return Outcome(unsupported=str(error))
        except KeyError:
            return Outcome(raises="KeyError")
        if self.analysis.error:
            return Outcome(raises=self.analysis.error)
        return Outcome(matched=_interpret(self.condition.operator, self.analysis, kind, value))

    def evaluate_z3(self, value):
        try:
            kind, value = normalize(value, self.path)
            bindings = self.operand.bind(kind, value)
        except UnsupportedOperand as error:
            return Outcome(unsupported=str(error))
        except KeyError:
            return Outcome(raises="KeyError")
        if self.text_abstraction is not None and kind == Kind.STRING:
            observed = _interpret(self.condition.operator, self.analysis, kind, value)
            bindings.append((self.text_abstraction, z3.BoolVal(observed)))
        domain, match, error = (
            z3.simplify(z3.substitute(term, *bindings))
            for term in (self.operand.domain(), self.matched, self.raises)
        )
        if not concrete_bool(domain) or not z3.is_string_value(error):
            raise RuntimeError("Concrete condition did not reduce to a single outcome")
        if code := error.as_string():
            return Outcome(raises=code)
        return Outcome(matched=concrete_bool(match))


def compile_condition(condition, *, path="sdk", operand=None):
    if path not in ("sdk", "api"):
        raise ValueError("Unknown evaluation path")
    if condition.operator not in OPERATORS:
        raise NotImplementedError("Condition operator is outside WP06")
    if (
        condition.operator in (*_COMPARISONS, "CONTAINS")
        and isinstance(condition.value, str) and condition.value.endswith(":semver")
    ):
        raise NotImplementedError("SemVer comparisons are outside WP06")
    operand = operand or Operand.fresh()
    analysis = _analyze(condition, path)
    matched, abstraction = _formula(condition.operator, analysis, operand)
    return CompiledCondition(
        condition, path, operand, analysis, matched, z3.StringVal(analysis.error or ""), abstraction,
    )
