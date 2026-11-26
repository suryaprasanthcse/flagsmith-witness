"""WP07 condition encodings and their concrete auxiliary bindings."""

import bisect
import hashlib
import math
import re
from dataclasses import dataclass
from typing import Callable

import z3

from . import regular_expressions, semversion
from .operands import MAX_CODE_POINT, Kind, UnsupportedOperand, string_term

OPERATORS = ("REGEX", "MODULO", "PERCENTAGE_SPLIT")
BUCKETS = tuple((n / 9998) * 100 for n in range(9998))
_EXACT_MODULO_LIMIT = 2**53
_FLOAT_OVERFLOW_LIMIT = 2**1024 - 2**970


@dataclass(frozen=True)
class Extension:
    matched: z3.BoolRef
    raises: z3.SeqRef
    domain: z3.BoolRef
    evaluate: Callable
    bindings: Callable


def _default_bindings(*_):
    return ()


def _encode(match, evaluate, bindings=_default_bindings, *, error=None, domain=None):
    return Extension(
        match, z3.StringVal("") if error is None else error,
        z3.BoolVal(True) if domain is None else domain, evaluate, bindings,
    )


def _conditional_error(predicate, name):
    return z3.If(predicate, z3.StringVal(name), z3.StringVal(""))


def integer_text(number):
    return z3.If(number < 0, z3.Concat("-", z3.IntToStr(-number)), z3.IntToStr(number))


def _regex(pattern, operand):
    present = operand.tag != Kind.MISSING
    try:
        compiled = re.compile(pattern)
    except (re.error, OverflowError) as error:
        code = type(error).__name__

        def raises(kind, value):
            if kind != Kind.MISSING:
                re.compile(pattern)
            return False

        return _encode(z3.BoolVal(False), raises, error=_conditional_error(present, code))

    def evaluate(kind, value):
        return kind != Kind.MISSING and compiled.match(str(value)) is not None

    atom = z3.FreshBool("regex-result")
    try:
        regex = regular_expressions.translate(pattern)
    except regular_expressions.UnsupportedPattern:
        def bind_abstract(kind, value, match, identity_source):
            return ((atom, z3.BoolVal(bool(match))),)

        return _encode(z3.And(present, atom), evaluate, bind_abstract)

    string_match = z3.InRe(operand.string, regex.language)
    if regex.uses_unicode_category:
        sentinel = string_term(chr(MAX_CODE_POINT))
        string_match = z3.If(z3.Contains(operand.string, sentinel), atom, string_match)
    integer_match = z3.InRe(integer_text(operand.integer), regex.language)
    bool_match = z3.If(operand.boolean, bool(compiled.match("True")), bool(compiled.match("False")))
    match = z3.Or(
        z3.And(operand.tag == Kind.STRING, string_match),
        z3.And(operand.tag == Kind.INTEGER, integer_match),
        z3.And(operand.tag == Kind.BOOL, bool_match),
        z3.And(operand.tag == Kind.FLOAT, atom),
    )

    def bind_auxiliary(kind, value, match, identity_source):
        return ((atom, z3.BoolVal(bool(match))),)

    return _encode(match, evaluate, bind_auxiliary)


def _modulo(constant, operand):
    try:
        divisor, remainder = map(float, constant.split("|"))
    except (AttributeError, ValueError):
        return _encode(z3.BoolVal(False), lambda *_: False)

    def evaluate(kind, value):
        if kind not in (Kind.INTEGER, Kind.FLOAT, Kind.BOOL):
            return False
        try:
            return value % divisor == remainder
        except OverflowError:
            raise UnsupportedOperand("integer-out-of-range") from None

    is_int = operand.tag == Kind.INTEGER
    is_float = operand.tag == Kind.FLOAT
    is_bool = operand.tag == Kind.BOOL
    convertible = z3.Implies(
        is_int, z3.And(operand.integer > -_FLOAT_OVERFLOW_LIMIT, operand.integer < _FLOAT_OVERFLOW_LIMIT),
    )
    if divisor == 0:
        error = _conditional_error(z3.Or(is_int, is_float, is_bool), "ZeroDivisionError")
        return _encode(z3.BoolVal(False), evaluate, error=error, domain=convertible)

    atom = z3.FreshBool("modulo-result")
    int_match = atom
    if all(part.is_integer() and abs(part) <= _EXACT_MODULO_LIMIT for part in (divisor, remainder)):
        n = operand.integer
        d, m = int(divisor), int(remainder)
        py_mod = n % d if d > 0 else -((-n) % -d)
        int_match = z3.If(z3.And(n >= -_EXACT_MODULO_LIMIT, n <= _EXACT_MODULO_LIMIT), py_mod == m, atom)

    def bind_auxiliary(kind, value, match, identity_source):
        return ((atom, z3.BoolVal(bool(match))),)

    return _encode(
        z3.Or(z3.And(is_int, int_match), z3.And(is_float, atom),
              z3.And(is_bool, z3.If(operand.boolean, evaluate(Kind.BOOL, True), evaluate(Kind.BOOL, False)))),
        evaluate, bind_auxiliary, domain=convertible,
    )


def residue(segment_key, value):
    # Rehash by appending one more copy of the entire input tuple.
    pair = f"{segment_key},{value}"
    text = pair
    while True:
        bucket = int.from_bytes(hashlib.md5(text.encode("utf-8")).digest(), "big") % 9999
        if bucket < 9998:
            return bucket
        text += "," + pair


def _split(constant, operand, prop, segment_key, identity_residue, identity_source):
    present = operand.tag != Kind.MISSING
    try:
        threshold = float(constant)
    except ValueError:
        return _encode(z3.BoolVal(False), lambda *_: False)
    except TypeError:
        def evaluate(kind, value):
            if kind != Kind.MISSING:
                float(constant)
            return False

        return _encode(z3.BoolVal(False), evaluate, error=_conditional_error(present, "TypeError"))
    limit = -1 if math.isnan(threshold) else bisect.bisect_right(BUCKETS, threshold) - 1
    identity_bucket = z3.FreshInt("identity-residue") if identity_residue is None else identity_residue
    if prop == "$.identity.key":
        use_identity = z3.FreshBool("identity-key-source") if identity_source is None else identity_source
    else:
        use_identity = z3.BoolVal(not prop)
    float_repr = z3.FreshConst(z3.StringSort(), "float-repr")
    hash_subject = z3.If(
        operand.tag == Kind.STRING, operand.string,
        z3.If(operand.tag == Kind.INTEGER, integer_text(operand.integer),
              z3.If(operand.tag == Kind.BOOL, z3.If(operand.boolean, "True", "False"), float_repr)),
    )
    as_trait = z3.Function(f"trait-residue.{segment_key}", z3.StringSort(), z3.IntSort())(hash_subject)
    bucket = z3.If(use_identity, identity_bucket, as_trait)
    bounds = z3.Implies(present, z3.And(bucket >= 0, bucket < len(BUCKETS)))

    def evaluate(kind, value):
        return kind != Kind.MISSING and residue(segment_key, value) <= limit

    def bind_hash(kind, value, match, identity_source):
        concrete = z3.IntVal(residue(segment_key, value) if kind != Kind.MISSING else 0)
        bindings = [(identity_bucket if identity_source else as_trait, concrete)]
        if prop == "$.identity.key" and not (z3.is_true(use_identity) or z3.is_false(use_identity)):
            bindings.append((use_identity, z3.BoolVal(identity_source)))
        return bindings

    return _encode(z3.And(present, bucket <= limit), evaluate, bind_hash, domain=bounds)


def encode(operator, constant, prop, operand, segment_key, identity_residue, identity_source):
    if operator == "REGEX":
        return _regex(str(constant), operand)
    if operator == "MODULO":
        return _modulo(constant, operand)
    if segment_key is None:
        raise ValueError("PERCENTAGE_SPLIT requires a segment key")
    return _split(constant, operand, prop, segment_key, identity_residue, identity_source)


def encode_semver(operator, text, operand, non_string_formula, non_string_evaluate):
    constant = text[:-7]
    parsed = semversion.parse_constant(constant) if operator != "CONTAINS" else None
    expression, atom = semversion.symbolic(operator, operand.string, constant, parsed)
    match = z3.If(operand.tag == Kind.STRING, expression, non_string_formula)

    def evaluate(kind, value):
        if kind == Kind.STRING:
            return semversion.interpret(operator, value, constant, parsed)
        return non_string_evaluate(kind, value)

    def bind(kind, value, matched, identity_source):
        return ((atom, z3.BoolVal(bool(matched))),) if atom is not None else ()

    return _encode(match, evaluate, bind)
