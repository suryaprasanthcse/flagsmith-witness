"""Trait values and condition constants (COMPILER_PIPELINE.md sections 6.1, 6.2, 6.5, 6.6).

Written from a reading of flagsmith-flag-engine 11.1.2. Nothing here imports the
engine or the compiler.
"""

import json
import re
from decimal import Decimal

import semver

from .errors import Reason, Unsupported

_INTEGER = re.compile(r"-?[0-9]+")
_DECIMAL = re.compile(r"-?[0-9]+\.[0-9]+")
_SCALARS = (type(None), bool, int, float, str)
_SEMVER_SUFFIX = ":semver"


def is_scalar(value):
    return isinstance(value, _SCALARS)


def is_digit_limit(error):
    """Whether a ValueError came from Python's integer digit limit."""
    return "integer string conversion" in str(error)


def _within_digit_limit(convert, value):
    """convert(value), refusing where Python's integer digit limit makes it raise."""
    try:
        return convert(value)
    except ValueError as error:
        raise Unsupported(Reason.INTEGER_OUT_OF_RANGE, "more digits than Python converts") from error


def text_of(value):
    """str(value) for an operand."""
    return _within_digit_limit(str, value)


def normalize(value):
    """Turn a raw context value into a condition operand."""
    if isinstance(value, str):
        # The engine raises ValueError on a digit string beyond Python's int limit.
        if _INTEGER.fullmatch(value):
            return _within_digit_limit(int, value)
        if _DECIMAL.fullmatch(value):
            return float(value)
        return value
    if isinstance(value, Decimal):
        # Not produced by JSON parsing, but the engine converts it.
        return float(str(value)) if value.as_tuple().exponent else int(value)
    return value if is_scalar(value) else text_of(value)


def kind_of(operand):
    if operand is None:
        return "missing"
    # bool before int: bool is a subclass of int.
    for kind, python_type in (("bool", bool), ("int", int), ("float", float)):
        if isinstance(operand, python_type):
            return kind
    return "str"


def cast_constant(kind, constant):
    """Cast a condition constant to the trait's kind. May raise TypeError or ValueError."""
    if kind == "bool":
        return constant not in ("False", "false")
    if kind == "int":
        return int(constant)
    if kind == "float":
        return float(constant)
    return str(constant)


def is_semver_constant(constant):
    return constant is not None and constant[-len(_SEMVER_SUFFIX) :] == _SEMVER_SUFFIX


def semver_operands(trait, constant):
    """The (left, right) pair for a string trait against a ':semver' constant."""
    return semver.Version.parse(trait), str(constant)[: -len(_SEMVER_SUFFIX)]


def in_members(constant):
    """The set of strings an IN constant denotes."""
    if isinstance(constant, list):
        items = constant
    elif constant.startswith("["):
        try:
            items = json.loads(constant)
        except ValueError:
            items = constant.split(",")
    else:
        items = constant.split(",")
    return frozenset(item if type(item) is str else str(item) for item in items)
