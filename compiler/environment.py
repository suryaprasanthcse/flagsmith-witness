"""Compile a Flagsmith environment into ordered rule and output programs."""

from bisect import bisect_left
from dataclasses import dataclass, replace
from functools import cached_property
from graphlib import CycleError, TopologicalSorter
import json
import re

import jsonpath_rfc9535
import z3

from .conditions import Outcome, _interpret, compile_condition
from .extended_conditions import BUCKETS, residue
from .ir import load_environment
from .operands import Kind, UnsupportedOperand, normalize

_NAME_FIRST = "A-Za-z_\u0080-\ud7ff\ue000-\U0010ffff"
_DOTTED_PATH = re.compile(rf"\$(?:\.[{_NAME_FIRST}][{_NAME_FIRST}0-9\-]*)+")
IDENTITY_SEGMENT = "identity_overrides"
_FLAG_FIELDS = frozenset(("name", "enabled", "value", "reason", "variant"))
CIRCULAR_DEPENDENCY = "circular-flag-dependency"


@dataclass(frozen=True)
class Flag:
    name: str
    enabled: bool
    value: object
    variant: str | None
    reason: str


@dataclass(frozen=True)
class Result:
    flags: dict[str, Flag] | None = None
    segments: tuple[str, ...] = ()
    raises: str | None = None
    unsupported: str | None = None


@dataclass(frozen=True)
class PayloadProgram:
    key: str
    default: Flag
    variants: tuple[tuple[int, int, Flag], ...]

    def select(self, identity_key):
        if not self.variants:
            return self.default
        bucket = residue(self.key, identity_key)
        return next((flag for low, high, flag in self.variants if low <= bucket <= high), self.default)

    def encode(self, choice_indices, bucket):
        result = z3.IntVal(next(choice_indices))
        variants = [(low, high, next(choice_indices)) for low, high, _ in self.variants]
        for low, high, index in reversed(variants):
            result = z3.If(z3.And(bucket >= low, bucket <= high), index, result)
        return result


def compile_payload(name, payload, reason):
    default = Flag(name, payload.enabled, payload.value, "control" if payload.variants else None, reason)
    lower = 0.0
    variants = []
    for item in sorted(payload.variants, key=lambda variant: variant.priority):
        upper = lower + item.weight
        if lower < upper:
            low, high = bisect_left(BUCKETS, lower), bisect_left(BUCKETS, upper) - 1
            if low <= high:
                flag = Flag(name, payload.enabled, item.value, item.key, f"SPLIT; weight={item.weight}")
                variants.append((low, high, flag))
        lower = upper
    return PayloadProgram(payload.hashing_key, default, tuple(variants))


@dataclass(frozen=True)
class RuleProgram:
    type: str
    conditions: tuple
    children: tuple["RuleProgram", ...]


@dataclass(frozen=True)
class SegmentProgram:
    key: str
    name: str
    rules: tuple[RuleProgram, ...]


@dataclass(frozen=True)
class FeatureProgram:
    name: str
    default: PayloadProgram
    overrides: tuple[tuple[str, PayloadProgram], ...]


def _program(rule, compile_leaf):
    return RuleProgram(
        rule.type,
        tuple(compile_leaf(condition) for condition in rule.conditions),
        tuple(_program(child, compile_leaf) for child in rule.rules),
    )


def _ordered(feature):
    return sorted(feature.overrides, key=lambda candidate: (
        float("inf") if candidate.priority is None else candidate.priority, candidate.position,
    ))


class Refusal(ValueError):
    pass


class EvaluationRaises(ValueError):
    pass


def split_path(name):
    if not name.startswith("$."):
        return ()
    if _DOTTED_PATH.fullmatch(name):
        return tuple(name[2:].split("."))
    try:
        jsonpath_rfc9535.compile(name)
    except jsonpath_rfc9535.JSONPathSyntaxError:
        return ()
    raise Refusal("unsupported-jsonpath")


def _identity_variations(env, path):
    return {
        row.identifier: {
            name: compile_payload(
                name, replace(payload, variants=()) if path == "sdk" else payload,
                f"TARGETING_MATCH; segment={IDENTITY_SEGMENT}",
            )
            for name, payload in row.features.items()
        }
        for row in env.identity_overrides if row.features
    }


class CompiledEnvironment:
    def __init__(self, environment, path):
        if path not in ("sdk", "api"):
            raise ValueError("Unknown evaluation path")
        self.environment = environment
        self.path = path
        self.identities = _identity_variations(environment, path)
        self.leaves = {}
        self.segments = {
            segment.key: SegmentProgram(
                segment.key, segment.name,
                tuple(_program(rule, lambda condition: self.leaf(segment.key, condition)) for rule in segment.rules),
            )
            for segment in environment.segments
        }
        names = {segment.key: segment.name for segment in environment.segments}
        self.features = {
            feature.name: FeatureProgram(
                feature.name,
                compile_payload(feature.name, feature.default, "STATIC"),
                tuple(
                    (override.segment, compile_payload(
                        feature.name, override.payload, f"TARGETING_MATCH; segment={names[override.segment]}",
                    ))
                    for override in _ordered(feature)
                ),
            )
            for feature in environment.features
        }
        self._theory = None

    @cached_property
    def refusal(self):
        references = {}
        for segment, _, prop, _ in self.leaves:
            if not prop.startswith("$.flags."):
                continue
            try:
                fields = split_path(prop)
            except Refusal:
                continue
            if len(fields) >= 2 and fields[1] in self.features:
                references.setdefault(segment, set()).add(fields[1])
        if not references:
            return None
        graph = {name: set().union(*(references.get(key, ()) for key, _ in feature.overrides))
                 for name, feature in self.features.items()}
        try:
            TopologicalSorter(graph).prepare()
        except CycleError:
            return CIRCULAR_DEPENDENCY
        return None

    def leaf(self, segment, condition):
        # Some SDK IN constants can be lists. Store their JSON encoding in the cache key.
        key = (segment, condition.operator, condition.property, json.dumps(condition.value, sort_keys=True))
        if key not in self.leaves:
            self.leaves[key] = compile_condition(condition, path=self.path, segment_key=segment)
        return self.leaves[key]

    @property
    def theory(self):
        from .environment_theory import EnvironmentTheory

        if self._theory is None:
            self._theory = EnvironmentTheory(self)
        return self._theory

    def evaluate(self, identifier, traits=None):
        if self.refusal:
            return Result(unsupported=self.refusal)
        try:
            return _Evaluation(self, identifier, traits or {}).run()
        except Refusal as error:
            return Result(unsupported=str(error))
        except UnsupportedOperand as error:
            return Result(unsupported=str(error))
        except EvaluationRaises as error:
            return Result(raises=str(error))

    def evaluate_z3(self, identifier, traits=None):
        if self.refusal:
            return Result(unsupported=self.refusal)
        if not self.environment.use_identity_composite_key_for_hashing:
            return Result(unsupported="composite-hashing-disabled")
        return self.theory.evaluate(identifier, traits or {})


def compile_environment(document, *, path="sdk"):
    return CompiledEnvironment(load_environment(document), path)


def prepare_traits(traits, path):
    if path == "api":
        return traits
    try:
        return {key: raw["value"] if isinstance(raw, dict) else raw for key, raw in traits.items()}
    except KeyError:
        raise EvaluationRaises("KeyError") from None


def _group(kind, items, evaluate):
    if not items:
        return True
    decisions = (evaluate(item) for item in items)
    if kind == "ALL":
        return all(decisions)
    return any(decisions) if kind == "ANY" else not any(decisions)


class _Evaluation:
    def __init__(self, compiled, identifier, traits):
        if not compiled.environment.use_identity_composite_key_for_hashing:
            raise Refusal("composite-hashing-disabled")
        self.compiled = compiled
        self.identifier = identifier
        self.identity_key = f"{compiled.environment.key}_{identifier}"
        self.traits = prepare_traits(traits, compiled.path)
        self.identity = compiled.identities.get(identifier)
        self.matched_segments = {}
        self.flags = {}
        self.resolving = set()
        self.trace = {}

    def run(self):
        matched = [segment.name for key, segment in self.compiled.segments.items() if self.match_segment(key)]
        if self.identity is not None and self.match_identity():
            matched.append(IDENTITY_SEGMENT)
        for name in self.compiled.features:
            self.flag(name)
        return Result(self.flags, tuple(matched))

    def match_segment(self, key):
        if key not in self.matched_segments:
            rules = self.compiled.segments[key].rules
            self.matched_segments[key] = bool(rules) and all(self.match_rule(rule) for rule in rules)
        return self.matched_segments[key]

    def match_rule(self, rule):
        conditions = _group(rule.type, rule.conditions, self.match_condition)
        children = _group(rule.type, rule.children, self.match_rule)
        return conditions and children

    def match_condition(self, leaf):
        prop = leaf.condition.property
        operator = leaf.condition.operator
        value = self.traits.get(prop)
        context = value is None
        if operator == "PERCENTAGE_SPLIT" and not prop:
            value, context = self.identity_key, True
        elif context:
            value = self.context_value(prop)
        # Trait wrappers were removed once at ingestion, even for unread keys.
        kind, operand = normalize(value, "api")
        if leaf.extension is None:
            outcome = Outcome(raises=leaf.analysis.error) if leaf.analysis.error else Outcome(
                matched=_interpret(operator, leaf.analysis, kind, operand),
            )
        else:
            outcome = leaf._extended_outcome(kind, operand)
        identity_source = context and prop in ("", "$.identity.key")
        self.trace[id(leaf)] = (kind, operand, outcome, identity_source)
        if outcome.unsupported:
            raise Refusal(outcome.unsupported)
        if outcome.raises:
            raise EvaluationRaises(outcome.raises)
        return outcome.matched

    def match_identity(self):
        if self.compiled.path == "api":
            return True
        value = self.traits.get("$.identity.identifier")
        kind, operand = normalize(self.identifier if value is None else value, "api")
        return (kind in (Kind.STRING, Kind.INTEGER)) and str(operand) == self.identifier

    def flag(self, name):
        if name in self.flags:
            return self.flags[name]
        if name in self.resolving:
            raise Refusal(CIRCULAR_DEPENDENCY)
        feature = self.compiled.features.get(name)
        if feature is None:
            return None
        self.resolving.add(name)
        try:
            # Resolve every candidate in context order before choosing the winner.
            keys = {key for key, _ in feature.overrides}
            for key in self.compiled.segments:
                if key in keys:
                    self.match_segment(key)
            identity = self.identity.get(name) if self.identity else None
            if identity is not None and self.match_identity():
                result = identity.select(self.identity_key)
            else:
                payload = next((payload for key, payload in feature.overrides if self.matched_segments[key]), None)
                if payload is None:
                    default = feature.default
                    if feature.overrides or identity is not None:
                        default = replace(default, default=replace(default.default, reason="DEFAULT"))
                    payload = default
                result = payload.select(self.identity_key)
            self.flags[name] = result
            return result
        finally:
            self.resolving.remove(name)

    def context_value(self, name):
        path = split_path(name)
        if not path:
            return None
        root, *fields = path
        if root in ("features", "segments"):
            raise Refusal("unmodelled-context-root")
        if root == "flags" and fields:
            flag = self.flag(fields[0])
            if flag is None or len(fields) < 2:
                return None
            if fields[1] == "metadata":
                raise Refusal("flag-metadata")
            if len(fields) == 2 and fields[1] in _FLAG_FIELDS:
                value = getattr(flag, fields[1])
                return value if value is None or isinstance(value, (str, bool, int, float)) else None
            return None
        node = {
            "environment": {"key": self.compiled.environment.key, "name": self.compiled.environment.name},
            "identity": {"identifier": self.identifier, "key": self.identity_key, "traits": self.traits},
        }.get(root)
        for field in fields:
            node = node.get(field) if isinstance(node, dict) else None
        return node if node is None or isinstance(node, (str, bool, int, float)) else None
