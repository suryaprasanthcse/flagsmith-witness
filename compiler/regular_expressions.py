"""Translate the approved Python re.match subset to Z3 regexes."""

import re
from dataclasses import dataclass
from functools import lru_cache
from re import _constants as tokens, _parser

import z3

from .operands import MAX_CODE_POINT, string_term


class UnsupportedPattern(ValueError):
    pass


def _one_character():
    return z3.AllChar(z3.ReSort(z3.StringSort()))


def _concat(parts):
    return z3.Concat(*parts) if len(parts) > 1 else parts[0] if parts else z3.Re("")


def _union(parts):
    if not parts:
        return z3.Empty(z3.ReSort(z3.StringSort()))
    return z3.Union(*parts) if len(parts) > 1 else parts[0]


def _range(first, last):
    if last >= MAX_CODE_POINT:
        raise UnsupportedPattern("Literal or range exceeds the Z3 alphabet")
    a = string_term(chr(first))
    return z3.Re(a) if first == last else z3.Range(a, string_term(chr(last)))


def _negate_class(pattern):
    return z3.Intersect(_one_character(), z3.Complement(pattern))


_UNICODE_CATEGORIES = {
    tokens.CATEGORY_DIGIT: str.isdecimal,
    tokens.CATEGORY_SPACE: str.isspace,
    tokens.CATEGORY_WORD: lambda char: char == "_" or char.isalnum(),
}
_COMPLEMENTARY_CATEGORIES = {
    tokens.CATEGORY_NOT_DIGIT: tokens.CATEGORY_DIGIT,
    tokens.CATEGORY_NOT_SPACE: tokens.CATEGORY_SPACE,
    tokens.CATEGORY_NOT_WORD: tokens.CATEGORY_WORD,
}


@lru_cache(maxsize=None)
def _category(kind):
    if kind in _COMPLEMENTARY_CATEGORIES:
        return _negate_class(_category(_COMPLEMENTARY_CATEGORIES[kind]))
    predicate = _UNICODE_CATEGORIES.get(kind)
    if predicate is None:
        raise UnsupportedPattern("Unsupported character category")
    start = None
    chunks = []
    for index in range(MAX_CODE_POINT + 1):
        if index < MAX_CODE_POINT and predicate(chr(index)):
            if start is None:
                start = index
        elif start is not None:
            chunks.append(_range(start, index - 1))
            start = None
    return _union(chunks)


def _class(parts):
    negate = parts[0][0] == tokens.NEGATE
    choices = []
    for kind, data in parts[negate:]:
        if kind == tokens.LITERAL:
            choices.append(_range(data, data))
        elif kind == tokens.RANGE:
            choices.append(_range(*data))
        elif kind == tokens.CATEGORY:
            choices.append(_category(data))
        else:
            raise UnsupportedPattern("Unsupported character class")
    expression = _union(choices)
    return _negate_class(expression) if negate else expression


def _repeat(expr, lower, upper):
    if upper == tokens.MAXREPEAT:
        if lower == 0:
            return z3.Star(expr)
        return z3.Concat(z3.Loop(expr, lower, lower), z3.Star(expr))
    return z3.Loop(expr, lower, upper) if upper else z3.Re("")


def _translate(parts):
    translated = []
    for kind, data in parts:
        if kind == tokens.LITERAL:
            expr = _range(data, data)
        elif kind == tokens.NOT_LITERAL:
            expr = _negate_class(_range(data, data))
        elif kind == tokens.ANY:
            expr = _negate_class(z3.Re("\n"))
        elif kind == tokens.IN:
            expr = _class(data)
        elif kind == tokens.BRANCH:
            expr = _union([_translate(choice) for choice in data[1]])
        elif kind == tokens.SUBPATTERN:
            _, add_flags, drop_flags, child = data
            if add_flags or drop_flags:
                raise UnsupportedPattern("Inline regex flags")
            expr = _translate(child)
        elif kind in (tokens.MAX_REPEAT, tokens.MIN_REPEAT):
            lower, upper, child = data
            expr = _repeat(_translate(child), lower, upper)
        else:
            raise UnsupportedPattern("Unsupported Python regex operation")
        translated.append(expr)
    return _concat(translated)


def _uses_unicode_category(parts):
    for kind, data in parts:
        if kind == tokens.IN and any(item == tokens.CATEGORY for item, _ in data):
            return True
        if kind == tokens.SUBPATTERN and _uses_unicode_category(data[3]):
            return True
        if kind in (tokens.MAX_REPEAT, tokens.MIN_REPEAT) and _uses_unicode_category(data[2]):
            return True
        if kind == tokens.BRANCH and any(_uses_unicode_category(choice) for choice in data[1]):
            return True
    return False


@dataclass(frozen=True)
class Translation:
    language: z3.ReRef
    uses_unicode_category: bool


@lru_cache(maxsize=256)
def translate(pattern):
    parsed = _parser.parse(pattern, 0)
    if parsed.state.flags != re.UNICODE or "(?u)" in pattern:
        raise UnsupportedPattern("Inline regex flags")
    parts = list(parsed)
    if parts and parts[0] in ((tokens.AT, tokens.AT_BEGINNING), (tokens.AT, tokens.AT_BEGINNING_STRING)):
        parts.pop(0)
    ending = None
    if parts and parts[-1][0] == tokens.AT and parts[-1][1] in (tokens.AT_END, tokens.AT_END_STRING):
        _, ending = parts.pop()
    expr = _translate(parts)
    if ending is None:
        expr = z3.Concat(expr, z3.Star(_one_character()))
    elif ending == tokens.AT_END:
        expr = z3.Concat(expr, z3.Option(z3.Re("\n")))
    return Translation(expr, _uses_unicode_category(parts))
