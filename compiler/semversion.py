"""SemVer grammar, core extraction and prerelease abstraction."""

import operator
import sys
from functools import lru_cache

import semver
import z3

from .operands import UnsupportedOperand, string_term


_COMPARISONS = {
    "EQUAL": operator.eq, "NOT_EQUAL": operator.ne,
    "GREATER_THAN": operator.gt, "GREATER_THAN_INCLUSIVE": operator.ge,
    "LESS_THAN": operator.lt, "LESS_THAN_INCLUSIVE": operator.le,
}


def _oversized_prerelease(version):
    limit = sys.get_int_max_str_digits()
    return limit and any(
        part.isdigit() and len(part) > limit for part in (version.prerelease or "").split(".")
    )


def parse_constant(text):
    try:
        return semver.Version.parse(text)
    except ValueError:
        return None


def interpret(op, subject, constant, parsed_constant):
    try:
        left = semver.Version.parse(subject)
    except ValueError as error:
        if "integer string conversion" in str(error):
            raise UnsupportedOperand("integer-out-of-range") from None
        return False
    if op == "CONTAINS":
        return constant in (left.prerelease, left.build)
    if parsed_constant is None:
        return False
    try:
        return _COMPARISONS[op](left, parsed_constant)
    except ValueError as error:
        if "integer string conversion" in str(error) and _oversized_prerelease(left):
            raise UnsupportedOperand("integer-out-of-range") from None
        return False


@lru_cache(maxsize=1)
def _language():
    digit = z3.Range("0", "9")
    core = z3.Union(z3.Re("0"), z3.Concat(z3.Range("1", "9"), z3.Star(digit)))
    letters_and_hyphen = z3.Union(z3.Range("a", "z"), z3.Range("A", "Z"), z3.Re("-"))
    item_char = z3.Union(digit, letters_and_hyphen)
    build_item = z3.Plus(item_char)
    alphanumeric = z3.Concat(z3.Star(item_char), letters_and_hyphen, z3.Star(item_char))
    pre_item = z3.Union(core, alphanumeric)
    pre = z3.Option(z3.Concat(z3.Re("-"), pre_item, z3.Star(z3.Concat(z3.Re("."), pre_item))))
    build = z3.Option(z3.Concat(z3.Re("+"), build_item, z3.Star(z3.Concat(z3.Re("."), build_item))))
    return z3.Concat(core, z3.Re("."), core, z3.Re("."), core, pre, build)


def symbolic(op, subject, constant, parsed_constant):
    valid = z3.InRe(subject, _language())
    first_dot = z3.IndexOf(subject, ".", 0)
    second_dot = z3.IndexOf(subject, ".", first_dot + 1)
    end = z3.Length(subject)
    plus = z3.IndexOf(subject, "+", second_dot + 1)
    minus = z3.IndexOf(subject, "-", second_dot + 1)
    has_build = plus >= 0
    has_pre = z3.And(minus >= 0, z3.Or(z3.Not(has_build), minus < plus))
    build_start = z3.If(has_build, plus, end)
    core_end = z3.If(has_pre, minus, build_start)
    pre = z3.SubString(subject, minus + 1, build_start - minus - 1)
    build = z3.SubString(subject, plus + 1, end - plus - 1)
    if op == "CONTAINS":
        text = string_term(constant)
        return z3.And(valid, z3.Or(z3.And(has_pre, pre == text), z3.And(has_build, build == text))), None
    if parsed_constant is None:
        return z3.BoolVal(False), None

    left_core = (
        z3.StrToInt(z3.SubString(subject, 0, first_dot)),
        z3.StrToInt(z3.SubString(subject, first_dot + 1, second_dot - first_dot - 1)),
        z3.StrToInt(z3.SubString(subject, second_dot + 1, core_end - second_dot - 1)),
    )
    right_core = parsed_constant.to_tuple()[:3]
    # The first differing component determines the order.
    comparison = z3.IntVal(0)
    for left, right in reversed(tuple(zip(left_core, right_core))):
        comparison = z3.If(left < right, -1, z3.If(left > right, 1, comparison))
    relation = _COMPARISONS[op]
    unequal_core = z3.And(comparison != 0, relation(comparison, 0))
    if _oversized_prerelease(parsed_constant):
        return z3.And(valid, unequal_core), None
    if parsed_constant.prerelease is None:
        equal_core = relation(z3.If(has_pre, -1, 0), 0)
        return z3.And(valid, z3.Or(unequal_core, z3.And(comparison == 0, equal_core))), None

    prerelease = z3.FreshBool("prerelease-order")
    equal_core = z3.If(
        has_pre,
        z3.If(pre == parsed_constant.prerelease, z3.BoolVal(relation(0, 0)), prerelease),
        z3.BoolVal(relation(1, 0)),
    )
    return z3.And(valid, z3.Or(unequal_core, z3.And(comparison == 0, equal_core))), prerelease
