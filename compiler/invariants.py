"""Parse and evaluate the WITNESS invariant DSL independently of targeting."""

from dataclasses import dataclass
import json
import math
import operator
import re

import semver
import z3

from . import regular_expressions, semversion
from .operands import MAX_CODE_POINT, Kind, normalize, string_term

_TOKEN = re.compile(r'\s*("(?:[^"\\]|\\.)*"|[<>=!]=|[<>()\[\],]|-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?(?![\w.\-])|[^\s"\[\](),<>=!]+)')
_CMP = {"==": operator.eq, "!=": operator.ne, "<": operator.lt,
        "<=": operator.le, ">": operator.gt, ">=": operator.ge}
_SEMVER_OP = {"==": "EQUAL", "!=": "NOT_EQUAL", "<": "LESS_THAN", "<=": "LESS_THAN_INCLUSIVE",
              ">": "GREATER_THAN", ">=": "GREATER_THAN_INCLUSIVE"}
_STRING_OPS = ("startswith", "endswith", "contains", "matches")
_KINDS = {"string": Kind.STRING, "int": Kind.INTEGER, "float": Kind.FLOAT, "bool": Kind.BOOL}


@dataclass(frozen=True)
class Atom:
    subject: str
    name: str
    operation: str = ""
    value: object = None


class Parser:
    def __init__(self, text):
        self.tokens = []
        index = 0
        while index < len(text) and text[index:].strip():
            found = _TOKEN.match(text, index)
            if not found:
                raise ValueError(f"Invalid invariant token at column {index + 1}")
            self.tokens.append(found[1])
            index = found.end()
        self.index = 0

    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self, expected=None):
        token = self.peek()
        if token is None or (expected is not None and expected != token):
            raise ValueError(f"Expected {expected or 'expression token'} at token {self.index + 1}")
        self.index += 1
        return token

    def literal(self, *, string=False):
        token = self.take()
        try:
            value = json.loads(token)
        except ValueError:
            raise ValueError("Expected a JSON literal") from None
        if string and not isinstance(value, str):
            raise ValueError("Expected a string literal")
        if type(value) not in (str, int, float, bool) or (type(value) is float and not math.isfinite(value)):
            raise ValueError("Unsupported invariant literal")
        return value

    def name(self):
        if self.peek() and self.peek().startswith('"'):
            return self.literal(string=True)
        name = self.take()
        if not re.fullmatch(r"[\w$.\-]+", name):
            raise ValueError("Invalid invariant name")
        return name

    def atom(self):
        subject = self.take()
        if subject == "(":
            expression = self.expression()
            self.take(")")
            return expression
        if subject in ("true", "false"):
            return subject == "true"
        if subject == "identifier":
            action = self.take()
            if action not in _STRING_OPS:
                raise ValueError("Identifier requires a string predicate")
            return Atom(subject, "", action, self.literal(string=True))
        if subject not in ("enabled", "value", "variant", "set", "trait", "segment"):
            raise ValueError("Unknown invariant atom")
        self.take("(")
        name = self.name()
        self.take(")")
        if subject in ("enabled", "set", "segment"):
            return Atom(subject, name)
        action = self.take()
        if subject == "trait" and action == "is":
            kind = self.take()
            if kind not in _KINDS:
                raise ValueError("Unknown trait kind")
            return Atom(subject, name, "is", kind)
        if subject == "trait" and action == "semver":
            compare = self.take()
            if compare not in _CMP:
                raise ValueError("Expected a SemVer comparison")
            return Atom(subject, name, "semver " + compare, self.literal(string=True))
        if (subject == "variant" and action not in ("==", "!=", "in")) or (
            subject == "value" and action not in _CMP
        ):
            raise ValueError("Invalid predicate for this flag field")
        if action in _CMP or action in _STRING_OPS:
            value = self.literal(string=action in _STRING_OPS or subject == "variant")
        elif action == "in":
            self.take("[")
            values = [self.literal(string=subject == "variant")]
            while self.peek() == ",":
                self.take()
                values.append(self.literal(string=subject == "variant"))
            self.take("]")
            value = tuple(values)
        else:
            raise ValueError("Unknown invariant predicate")
        return Atom(subject, name, action, value)

    def negation(self):
        if self.peek() == "not":
            self.take()
            return ("not", self.negation())
        return self.atom()

    def _chain(self, action, term):
        values = [term()]
        while self.peek() == action:
            self.take()
            values.append(term())
        return (action, *values) if len(values) > 1 else values[0]

    def expression(self):
        left = self._chain("or", lambda: self._chain("and", self.negation))
        if self.peek() == "implies":
            self.take()
            return ("implies", left, self.expression())
        return left


def parse(text):
    if text is None:
        return True
    parser = Parser(text)
    expression = parser.expression()
    if parser.peek() is not None:
        raise ValueError("Unexpected trailing tokens in invariant")
    return expression


def _logic(expression, atom, symbolic):
    if type(expression) is bool:
        return z3.BoolVal(expression) if symbolic else expression
    if isinstance(expression, Atom):
        return atom(expression)
    action, *operands = expression
    results = [_logic(value, atom, symbolic) for value in operands]
    if symbolic:
        return {"not": z3.Not, "or": z3.Or, "and": z3.And, "implies": z3.Implies}[action](*results)
    if action == "not":
        return not results[0]
    if action == "implies":
        return not results[0] or results[1]
    return (all if action == "and" else any)(results)


def _matches(value, operation, literal, *, numeric_coercion=False):
    if operation == "in":
        return any(_matches(value, "==", item, numeric_coercion=numeric_coercion) for item in literal)
    if operation in _CMP:
        numeric = numeric_coercion and type(value) in (int, float) and type(literal) in (int, float)
        return (type(value) is type(literal) or numeric) and _CMP[operation](value, literal)
    if operation.startswith("semver "):
        if not isinstance(value, str):
            return False
        try:
            return _CMP[operation.split()[1]](semver.Version.parse(value), semver.Version.parse(literal))
        except ValueError:
            return False
    if not isinstance(value, str):
        return False
    if operation == "matches":
        return re.fullmatch(literal, value) is not None
    if operation == "contains":
        return literal in value
    return getattr(value, operation)(literal)


def evaluate(expression, result, identifier, traits, *, path="sdk"):
    def atom(match):
        subject, name, action, value = match.subject, match.name, match.operation, match.value
        if subject in ("enabled", "value", "variant"):
            if not result.flags or name not in result.flags:
                return False
            flag = result.flags[name]
            if subject == "enabled":
                return flag.enabled
            return _matches(getattr(flag, subject), action, value)
        if subject == "segment":
            return name in result.segments
        if subject == "identifier":
            return _matches(identifier, action, value)
        kind, operand = normalize(traits.get(name), path)
        if subject == "set":
            return kind != Kind.MISSING
        if action == "is":
            return kind == _KINDS[value]
        return kind != Kind.MISSING and _matches(operand, action, value, numeric_coercion=True)

    return _logic(expression, atom, False)


def _numeric(operand, action, literal):
    compare = _CMP[action]
    num, denom = literal.as_integer_ratio()
    constant = z3.RealVal(f"{num}/{denom}")
    x = operand.floating
    float_predicate = z3.If(
        z3.fpIsNaN(x), action == "!=",
        z3.If(z3.fpIsInf(x),
              z3.If(z3.fpIsNegative(x), compare(-math.inf, literal), compare(math.inf, literal)),
              compare(z3.fpToReal(x), constant)),
    )
    return z3.Or(
        z3.And(operand.tag == Kind.INTEGER, compare(z3.ToReal(operand.integer), constant)),
        z3.And(operand.tag == Kind.FLOAT, float_predicate),
    )


def _string(operation, value, literal):
    if operation.startswith("semver "):
        return semversion.symbolic(_SEMVER_OP[operation.split()[1]], value, literal, semversion.parse_constant(literal))[0]
    if operation == "matches":
        # Use the Python parser to preserve fullmatch semantics. Abstract the
        # unsupported syntax and Unicode categories that distinguish the sentinel.
        re.compile(literal)
        try:
            regex = regular_expressions.translate(r"\A(?:" + literal + r")\Z")
        except regular_expressions.UnsupportedPattern:
            return z3.FreshBool("invariant-regex")
        result = z3.InRe(value, regex.language)
        if regex.uses_unicode_category:
            result = z3.If(z3.Contains(value, string_term(chr(MAX_CODE_POINT))), z3.FreshBool("invariant-unicode"), result)
        return result
    if any(ord(char) >= MAX_CODE_POINT for char in literal):
        return z3.FreshBool("invariant-unicode")
    other = string_term(literal)
    if operation in _CMP:
        return _CMP[operation](value, other)
    comparisons = {"startswith": lambda: z3.PrefixOf(other, value),
                   "endswith": lambda: z3.SuffixOf(other, value), "contains": lambda: z3.Contains(value, other)}
    return comparisons[operation]()


def _trait(operand, action, literal):
    if action == "is":
        return operand.tag == _KINDS[literal]
    if action == "in":
        return z3.Or(*(_trait(operand, "==", item) for item in literal))
    if type(literal) in (int, float):
        return _numeric(operand, action, literal)
    if type(literal) is bool:
        return z3.And(operand.tag == Kind.BOOL, _CMP[action](z3.If(operand.boolean, 1, 0), int(literal)))
    return z3.And(operand.tag == Kind.STRING, _string(action, operand.string, literal))


def encode(expression, theory):
    def atom(item):
        subject, name, action, value = item.subject, item.name, item.operation, item.value
        if subject in ("enabled", "value", "variant"):
            output = theory.flags[name]
            if subject == "enabled":
                return output.enabled
            return z3.Or(*(
                output.selected == index for index, flag in enumerate(output.choices)
                if _matches(getattr(flag, subject), action, value)
            ))
        if subject == "segment":
            return z3.Or(*(theory.segments[key].matched for key, piece in theory.compiled.segments.items()
                           if piece.name == name))
        if subject == "identifier":
            return _string(action, theory.symbols.identifier, value)
        operand = theory._trait(name).value
        return operand.tag != Kind.MISSING if subject == "set" else _trait(operand, action, value)

    return _logic(expression, atom, True)
