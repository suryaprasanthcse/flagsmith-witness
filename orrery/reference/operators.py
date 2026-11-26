"""The condition operators (COMPILER_PIPELINE.md section 6.3).

PERCENTAGE_SPLIT and the choice of operand live in evaluator.py because they
need the segment key and the context.
"""

import operator
import re

import sys

import semver

from .errors import Reason, Unsupported
from .values import (
    cast_constant,
    in_members,
    is_digit_limit,
    is_semver_constant,
    kind_of,
    text_of,
)

_COMPARISONS = {
    "EQUAL": operator.eq,
    "NOT_EQUAL": operator.ne,
    "GREATER_THAN": operator.gt,
    "GREATER_THAN_INCLUSIVE": operator.ge,
    "LESS_THAN": operator.lt,
    "LESS_THAN_INCLUSIVE": operator.le,
    # contains(left, right) asks whether right is in left. On a number it raises
    # TypeError. On a semver Version it searches the version's parts.
    "CONTAINS": operator.contains,
}


def apply(name, constant, operand):
    """Whether `operand <name> constant` holds. Covers every operator but PERCENTAGE_SPLIT."""
    if name == "IN":
        members = in_members(constant)
        # Only an exact int is stringified; float and bool operands miss the set.
        return (text_of(operand) if type(operand) is int else operand) in members
    if name == "IS_SET":
        return operand is not None
    if name == "IS_NOT_SET":
        return operand is None
    if operand is None:
        return False
    if name == "NOT_CONTAINS":
        return isinstance(operand, str) and str(constant) not in operand
    if name == "REGEX":
        # Not guarded: an invalid pattern raises re.error.
        return re.compile(str(constant)).match(text_of(operand)) is not None
    if name == "MODULO":
        return _modulo(constant, operand)
    if name in _COMPARISONS:
        return _compare(_COMPARISONS[name], constant, operand)
    return False


def _compare(compare, constant, operand):
    kind = kind_of(operand)
    if kind == "str" and is_semver_constant(constant):
        return _compare_and_parse_semver(compare, constant[:-7], operand)
    try:
        return compare(operand, cast_constant(kind, constant))
    except (TypeError, ValueError):
        return False


def _compare_and_parse_semver(compare, constant, operand):
    try:
        left = semver.Version.parse(operand)
    except ValueError as error:
        if is_digit_limit(error):
            raise Unsupported(Reason.INTEGER_OUT_OF_RANGE, "':semver' operand beyond the digit limit") from error
        return False

    if compare is operator.contains:
        return compare(left, constant)

    try:
        right = semver.Version.parse(constant)
    except ValueError:
        return False

    try:
        return compare(left, right)
    except ValueError as error:
        # Semver converts the operand's prerelease identifiers first, and only
        # compares prereleases when the core versions are equal.
        limit = sys.get_int_max_str_digits()
        identifiers = (left.prerelease or "").split(".")
        if is_digit_limit(error) and limit and any(part.isdigit() and len(part) > limit for part in identifiers):
            raise Unsupported(Reason.INTEGER_OUT_OF_RANGE, "':semver' operand beyond the digit limit") from error
        return False


def _modulo(constant, operand):
    if not isinstance(operand, (int, float)) or not constant:
        return False
    try:
        divisor_text, remainder_text = constant.split("|")
        divisor, remainder = float(divisor_text), float(remainder_text)
    except ValueError:
        return False
    try:
        # Not guarded: a zero divisor raises ZeroDivisionError.
        return operand % divisor == remainder
    except OverflowError as error:
        raise Unsupported(Reason.INTEGER_OUT_OF_RANGE, "MODULO operand too large for a float") from error
