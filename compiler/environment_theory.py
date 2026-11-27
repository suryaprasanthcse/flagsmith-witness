"""Symbolic composition of conditions, ordered rules, and flag outputs."""

from dataclasses import dataclass, replace
from functools import cached_property

import z3

from .conditions import compile_condition, concrete_bool
from .environment import IDENTITY_SEGMENT, EvaluationRaises, Refusal, Result, _Evaluation, split_path
from .extended_conditions import BUCKETS, integer_text, residue
from .operands import Kind, Operand, UnsupportedOperand, float_term, normalize, string_term

_EMPTY = z3.StringVal("")
_MISSING = Operand(
    z3.IntVal(Kind.MISSING), _EMPTY, z3.IntVal(0), float_term(0.0), z3.BoolVal(False),
)


def _if_operand(guard, a, b):
    return Operand(*(z3.If(guard, x, y) for x, y in zip(
        (a.tag, a.string, a.integer, a.floating, a.boolean),
        (b.tag, b.string, b.integer, b.floating, b.boolean),
    )))


def _literal_operand(value):
    kind, value = normalize(value, "api")
    return Operand(
        z3.IntVal(kind), string_term(value) if kind == Kind.STRING else _EMPTY,
        z3.IntVal(value if kind == Kind.INTEGER else 0), float_term(value if kind == Kind.FLOAT else 0.0),
        z3.BoolVal(value if kind == Kind.BOOL else False),
    )


def _issue(code, *, refusal=False):
    return z3.StringVal(("unsupported/" if refusal else "raises/") + code)


def _first(left, right):
    return z3.If(left == _EMPTY, right, left)


def _first_issue(values):
    result = _EMPTY
    for value in reversed(tuple(values)):
        result = _first(value, result)
    return result


@dataclass(frozen=True)
class _Scalar:
    value: Operand
    issue: z3.SeqRef = _EMPTY


@dataclass(frozen=True)
class Match:
    matched: z3.BoolRef
    issue: z3.SeqRef = _EMPTY


def _group(kind, items, *, empty=True):
    if not items:
        return Match(z3.BoolVal(empty))
    is_all = kind == "ALL"
    aggregate = z3.BoolVal(is_all)
    issue = _EMPTY
    for item in reversed(items):
        continues = item.matched if is_all else z3.Not(item.matched)
        issue = _first(item.issue, z3.If(continues, issue, _EMPTY))
        aggregate = z3.If(item.matched, aggregate, False) if is_all else z3.If(item.matched, True, aggregate)
    return Match(z3.Not(aggregate) if kind == "NONE" else aggregate, issue)


@dataclass(frozen=True)
class FlagFormula:
    choices: tuple
    selected: z3.ArithRef
    issue: z3.SeqRef
    sources: tuple[str | None, ...]

    @cached_property
    def enabled(self):
        return z3.Or(*(self.selected == i for i, row in enumerate(self.choices) if row.enabled))

    def field(self, name):
        if name == "enabled":
            return replace(_MISSING, tag=z3.IntVal(Kind.BOOL), boolean=self.enabled)
        answer = _MISSING
        for index, choice in reversed(list(enumerate(self.choices))):
            value = getattr(choice, name)
            if value is None or isinstance(value, (str, bool, int, float)):
                answer = _if_operand(self.selected == index, _literal_operand(value), answer)
        return answer


class Symbols:
    """Inputs shared by formulas that compare two documents."""

    def __init__(self):
        self.identifier = z3.FreshConst(z3.StringSort(), "identifier")
        self.traits = {}
        self.hash_sites = {}
        self.prefix = str(self.identifier)

    def trait(self, name):
        if name not in self.traits:
            self.traits[name] = Operand.fresh(f"{self.prefix}.trait.{len(self.traits)}")
        return self.traits[name]

    def bucket(self, key):
        if key not in self.hash_sites:
            self.hash_sites[key] = z3.FreshInt("bucket")
        return self.hash_sites[key]


class EnvironmentTheory:
    def __init__(self, compiled, symbols=None):
        self.compiled = compiled
        self.symbols = symbols or Symbols()
        self.abstract_leaves = {}
        self.trait_overflow = {}
        self.segments = {}
        self.flags = {}
        self._stack = set()
        if compiled.refusal:
            self.issue = _issue(compiled.refusal, refusal=True)
            return
        self.identity_key = z3.Concat(string_term(compiled.environment.key + "_"), self.symbols.identifier)
        self.id_float = z3.FreshConst(z3.Float64(), "normalized-identifier")
        self.identity = self._identify()
        for key in compiled.segments:
            self._segment(key)
        for name in compiled.features:
            self._flag(name)
        self.issue = _first_issue([*(self.segments[key].issue for key in compiled.segments), self.identity.issue])

    @property
    def constraints(self):
        return (
            *(value.domain() for value in self.symbols.traits.values()),
            *(z3.And(bucket >= 0, bucket < len(BUCKETS)) for bucket in self.symbols.hash_sites.values()),
            *(z3.Not(overflows) for overflows in self.trait_overflow.values()),
        )

    @cached_property
    def _identifier(self):
        text = self.symbols.identifier
        digits = z3.Plus(z3.Range("0", "9"))
        integer = z3.Concat(z3.Option(z3.Re("-")), digits)
        decimal = z3.Concat(integer, z3.Re("."), digits)
        signed = z3.If(z3.PrefixOf("-", text), -z3.StrToInt(z3.SubString(text, 1, z3.Length(text))), z3.StrToInt(text))
        return _Scalar(Operand(
            z3.If(z3.InRe(text, integer), Kind.INTEGER, z3.If(z3.InRe(text, decimal), Kind.FLOAT, Kind.STRING)),
            text, signed, self.id_float, z3.BoolVal(False),
        ), z3.If(
            z3.And(z3.InRe(text, integer), z3.Length(text) > z3.If(z3.PrefixOf("-", text), 4301, 4300)),
            _issue("integer-out-of-range", refusal=True), _EMPTY,
        ))

    def _trait(self, name):
        operand = self.symbols.trait(name)
        overflow = self.trait_overflow.get(name)
        if overflow is None:
            overflow = self.trait_overflow[name] = z3.FreshBool("trait-normalization-overflow")
        return _Scalar(operand, z3.If(overflow, _issue("integer-out-of-range", refusal=True), _EMPTY))

    def _identify(self):
        attached = z3.Or(*(self.symbols.identifier == string_term(name) for name in self.compiled.identities))
        if self.compiled.path == "api" or not self.compiled.identities:
            return Match(attached)
        text = self._scalar("$.identity.identifier")
        value = text.value
        matches = z3.Or(
            z3.And(value.tag == Kind.STRING, value.string == self.symbols.identifier),
            z3.And(value.tag == Kind.INTEGER, integer_text(value.integer) == self.symbols.identifier),
        )
        return Match(z3.And(attached, matches), z3.If(attached, text.issue, _EMPTY))

    def _context(self, prop):
        try:
            path = split_path(prop)
        except Refusal as error:
            return _Scalar(_MISSING, _issue(str(error), refusal=True))
        if not path:
            return _Scalar(_MISSING)
        root, *fields = path
        if root in ("features", "segments"):
            return _Scalar(_MISSING, _issue("unmodelled-context-root", refusal=True))
        if root == "flags" and fields and fields[0] in self.compiled.features:
            if fields[0] in self._stack:
                return _Scalar(_MISSING, _issue("circular-flag-dependency", refusal=True))
            result = self._flag(fields[0])
            if len(fields) > 1 and fields[1] == "metadata":
                return _Scalar(_MISSING, _first(result.issue, _issue("flag-metadata", refusal=True)))
            if len(fields) == 2 and fields[1] in ("enabled", "name", "value", "variant", "reason"):
                return _Scalar(result.field(fields[1]), result.issue)
            return _Scalar(_MISSING, result.issue)
        if prop == "$.identity.identifier":
            return self._identifier
        if prop == "$.identity.key":
            return _Scalar(replace(_MISSING, tag=z3.IntVal(Kind.STRING), string=self.identity_key))
        if prop == "$.environment.key":
            return _Scalar(_literal_operand(self.compiled.environment.key))
        if prop == "$.environment.name":
            return _Scalar(_literal_operand(self.compiled.environment.name))
        if root == "identity" and len(fields) == 2 and fields[0] == "traits":
            return self._trait(fields[1])
        return _Scalar(_MISSING)

    def _scalar(self, prop):
        trait = self._trait(prop)
        if not prop.startswith("$."):
            return trait
        fallback = self._context(prop)
        absent = trait.value.tag == Kind.MISSING
        return _Scalar(
            _if_operand(absent, fallback.value, trait.value),
            z3.If(absent, fallback.issue, trait.issue),
        )

    def _condition(self, leaf, segment):
        if id(leaf) in self.abstract_leaves:
            return self.abstract_leaves[id(leaf)][1]
        condition = leaf.condition
        prop = condition.property
        is_split = condition.operator == "PERCENTAGE_SPLIT"
        source = None
        if is_split and not prop:
            operand = self._context("$.identity.key")
        else:
            operand = self._scalar(prop)
            if is_split and prop == "$.identity.key":
                source = self.symbols.trait(prop).tag == Kind.MISSING
        encoded = compile_condition(
            condition, path=self.compiled.path, operand=operand.value, segment_key=segment,
            identity_residue=self.symbols.bucket(segment) if is_split else None,
            identity_source=source,
        )
        issue = _first(operand.issue, z3.If(
            z3.Not(encoded.domain), _issue("integer-out-of-range", refusal=True),
            z3.If(encoded.raises == _EMPTY, _EMPTY, z3.Concat("raises/", encoded.raises)),
        ))
        match = Match(encoded.matched, issue)
        self.abstract_leaves[id(leaf)] = (encoded, match)
        return match

    def _rule(self, rule, segment):
        conditions = _group(rule.type, tuple(self._condition(leaf, segment) for leaf in rule.conditions))
        children = _group(rule.type, tuple(self._rule(child, segment) for child in rule.children))
        return Match(z3.And(conditions.matched, children.matched), _first(conditions.issue, children.issue))

    def _segment(self, key):
        result = self.segments.get(key)
        if result is None:
            program = self.compiled.segments[key]
            result = _group("ALL", tuple(self._rule(rule, key) for rule in program.rules), empty=False)
            self.segments[key] = result
        return result

    def _flag(self, name):
        if name in self.flags:
            return self.flags[name]
        self._stack.add(name)
        try:
            return self._encode_flag(name)
        finally:
            self._stack.remove(name)

    def _encode_flag(self, name):
        feature = self.compiled.features[name]
        choices = []
        sources = []

        def payload(program, source=None):
            start = len(choices)
            choices.append(program.default)
            choices.extend(flag for _, _, flag in program.variants)
            sources.extend([source] * (len(choices) - start))
            bucket = self.symbols.bucket(program.key) if program.variants else z3.IntVal(0)
            return program.encode(iter(range(start, len(choices))), bucket)

        default = feature.default
        ordinary = payload(default)
        overrides = {key for key, _ in feature.overrides}
        issues = [self._segment(key).issue for key in self.compiled.segments if key in overrides]
        identity_payloads = [(identifier, items[name]) for identifier, items in self.compiled.identities.items() if name in items]
        if feature.overrides:
            ordinary = payload(replace(default, default=replace(default.default, reason="DEFAULT")))
        elif identity_payloads:
            has_target = z3.Or(*(self.symbols.identifier == string_term(identifier) for identifier, _ in identity_payloads))
            ordinary = z3.If(has_target, payload(replace(default, default=replace(default.default, reason="DEFAULT"))), ordinary)
        for key, candidate in reversed(feature.overrides):
            ordinary = z3.If(self._segment(key).matched, payload(candidate, key), ordinary)
        for identifier, candidate in identity_payloads:
            applies = z3.And(self.symbols.identifier == string_term(identifier), self.identity.matched)
            ordinary = z3.If(applies, payload(candidate, IDENTITY_SEGMENT), ordinary)
        if identity_payloads:
            issues.append(self.identity.issue)
        result = FlagFormula(tuple(choices), ordinary, _first_issue(issues), tuple(sources))
        self.flags[name] = result
        return result

    def _bindings(self, runtime):
        bindings = [(self.symbols.identifier, string_term(runtime.identifier))]
        try:
            kind, value = normalize(runtime.identifier, "api")
            if kind == Kind.FLOAT:
                bindings.append((self.id_float, float_term(value)))
        except UnsupportedOperand:
            pass  # The identifier's length guard encodes this refusal.
        for name, overflow in self.trait_overflow.items():
            slot = self.symbols.traits[name]
            try:
                kind, value = normalize(runtime.traits.get(name), "api")
                bindings.extend(slot.bind(kind, value))
                bindings.append((overflow, z3.BoolVal(False)))
            except UnsupportedOperand:
                bindings.extend(slot.bind(Kind.INTEGER, 0))
                bindings.append((overflow, z3.BoolVal(True)))
        for key, site in self.symbols.hash_sites.items():
            bindings.append((site, z3.IntVal(residue(key, runtime.identity_key))))
        for key, (kind, operand, outcome, identity_source) in runtime.trace.items():
            encoded, _ = self.abstract_leaves[key]
            if encoded.extension is not None:
                if outcome.unsupported:
                    continue
                bindings.extend(encoded.extension.bindings(kind, operand, outcome.matched, identity_source))
            elif encoded.text_abstraction is not None and kind == Kind.STRING:
                bindings.append((encoded.text_abstraction, z3.BoolVal(bool(outcome.matched))))
        return tuple(bindings)

    def evaluate(self, identifier, traits):
        if self.compiled.refusal:
            return Result(unsupported=self.compiled.refusal)
        try:
            runtime = _Evaluation(self.compiled, identifier, traits)
        except EvaluationRaises as error:
            return Result(raises=str(error))
        refusal = None
        try:
            runtime.run()
        except (Refusal, UnsupportedOperand) as error:
            refusal = str(error)
        except EvaluationRaises:
            pass

        bindings = self._bindings(runtime)

        def evaluate(term):
            return z3.simplify(z3.substitute(term, *bindings))

        issue = evaluate(self.issue)
        if z3.is_string_value(issue):
            text = issue.as_string()
            if text.startswith("unsupported/"):
                return Result(unsupported=text.split("/", 1)[1])
            if text.startswith("raises/"):
                return Result(raises=text.split("/", 1)[1])
        if refusal == "integer-out-of-range":
            return Result(unsupported=refusal)
        if not z3.is_string_value(issue) or issue.as_string():
            raise RuntimeError("The environment issue did not reduce to a concrete outcome")
        matches = [
            self.compiled.segments[key].name
            for key in self.compiled.segments if concrete_bool(evaluate(self.segments[key].matched))
        ]
        if concrete_bool(evaluate(self.identity.matched)):
            matches.append(IDENTITY_SEGMENT)
        flags = {}
        for name, row in self.flags.items():
            selected = evaluate(row.selected)
            if not z3.is_int_value(selected):
                solver = z3.Solver()
                if solver.check() != z3.sat:
                    raise RuntimeError("The flag formula was inconsistent")
                fixed = solver.model().eval(selected, model_completion=True)
                if not z3.is_int_value(fixed) or solver.check(selected != fixed) != z3.unsat:
                    raise RuntimeError("The flag formula did not determine a unique output")
                selected = fixed
            flags[name] = row.choices[selected.as_long()]
        return Result(flags, tuple(matches))
