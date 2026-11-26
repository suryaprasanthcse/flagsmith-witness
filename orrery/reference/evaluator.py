"""Rules, segments, override precedence, variants and flag dependencies.

COMPILER_PIPELINE.md sections 7.8 to 7.13 and 7.15, on the SDK path.
"""

import re
from dataclasses import dataclass

import jsonpath_rfc9535

from . import operators
from .errors import Reason, Unsupported
from .hashing import percentage
from .model import load_environment
from .values import is_scalar, kind_of, normalize

# A plain dotted JSONPath. jsonpath-rfc9535 0.2.0 also accepts "-" after the first character.
_NAME_FIRST = "A-Za-z_\u0080-\ud7ff\ue000-\U0010ffff"
_DOTTED_PATH = re.compile(rf"\$(?:\.[{_NAME_FIRST}][{_NAME_FIRST}0-9\-]*)+")
_FLAG_FIELDS = ("name", "enabled", "value", "reason", "variant")
_RULE_TYPES = {"ALL": all, "ANY": any, "NONE": lambda results: not any(results)}


@dataclass(frozen=True)
class Flag:
    name: str
    enabled: bool
    value: object
    variant: str | None
    reason: str

    @property
    def reason_class(self):
        return self.reason.split(";", 1)[0]


@dataclass(frozen=True)
class Result:
    flags: dict
    segments: list


def evaluate(document, identifier, traits=None, *, observer=None):
    """Evaluate every feature of an environment document for one identity.

    `traits` maps trait key to a JSON value, as passed to the Python SDK: a dict
    value is a trait wrapper and its "value" entry is used. `observer`, when
    given, is called with (operator, operand kind, outcome) for each condition.
    """
    return _Evaluation(load_environment(document), identifier, traits, observer).run()


class _Evaluation:
    def __init__(self, environment, identifier, traits, observer):
        self.environment = environment
        self.identifier = identifier
        self.identity_key = f"{environment.key}_{identifier}"
        self.traits = {
            key: (value["value"] if isinstance(value, dict) else value) for key, value in (traits or {}).items()
        }
        self.observer = observer
        self.segments = dict(environment.segments)
        own = environment.identity_overrides.get(identifier)
        if own is not None:
            self.segments[own.key] = own
        self.targeted = {payload.feature for segment in self.segments.values() for payload in segment.overrides}
        self.resolving = []
        self.resolved = {}
        self.segment_memo = {}

    def run(self):
        # Every segment is evaluated, in context order, whether or not it overrides anything.
        matched = [segment for segment in self.segments.values() if self.in_segment(segment)]
        winners = {}
        for segment in matched:
            for payload in segment.overrides:
                self.contend(winners, segment, payload)
        flags = {name: self.flag(default, winners.get(name)) for name, default in self.environment.features.items()}
        return Result(flags=flags, segments=[segment.name for segment in matched])

    @staticmethod
    def contend(winners, segment, payload):
        """The lower priority number wins; on a tie the first one seen stays."""
        held = winners.get(payload.feature)
        if held is None or payload.priority < held[1].priority:
            winners[payload.feature] = (segment, payload)

    def flag(self, default, winner):
        if winner is not None:
            segment, payload = winner
            reason = f"TARGETING_MATCH; segment={segment.name}"
        else:
            payload = default
            reason = "DEFAULT" if default.feature in self.targeted else "STATIC"
        value, variant = payload.value, None
        if payload.variants:
            variant = "control"
            bucket = percentage([payload.hashing_key, self.identity_key])
            lower = 0.0
            for candidate in sorted(payload.variants, key=lambda item: item.priority):
                upper = candidate.weight + lower
                if lower <= bucket < upper:
                    value, variant = candidate.value, candidate.key
                    reason = f"SPLIT; weight={candidate.weight}"
                    break
                lower = upper
        return Flag(name=payload.feature, enabled=payload.enabled, value=value, variant=variant, reason=reason)

    def in_segment(self, segment):
        return bool(segment.rules) and all(self.matches_rule(rule, segment.key) for rule in segment.rules)

    def matches_rule(self, rule, segment_key):
        # Conditions are decided first, then sub-rules. Sub-rules are evaluated even
        # when the conditions already failed; each list short-circuits on its own.
        conditions = self.group(rule["type"], rule["conditions"], self.matches_condition, segment_key)
        children = self.group(rule["type"], rule["rules"], self.matches_rule, segment_key)
        return conditions and children

    @staticmethod
    def group(rule_type, items, matches, segment_key):
        if not items:
            return True
        return _RULE_TYPES[rule_type](matches(item, segment_key) for item in items)

    def matches_condition(self, condition, segment_key):
        name, prop, constant = condition["operator"], condition["property"], condition["value"]
        if name == "PERCENTAGE_SPLIT" and not prop:
            operand = self.identity_key
        else:
            operand = self.operand(prop)
        outcome = "error"
        try:
            if name == "PERCENTAGE_SPLIT":
                outcome = self.in_split(segment_key, operand, constant)
            else:
                outcome = operators.apply(name, constant, operand)
        finally:
            if self.observer is not None:
                self.observer(name, kind_of(operand), outcome)
        return outcome

    @staticmethod
    def in_split(segment_key, operand, constant):
        if operand is None:
            return False
        try:
            threshold = float(constant)
        except ValueError:
            return False
        return percentage([segment_key, operand]) <= threshold

    def operand(self, prop):
        # A trait with the property's exact name wins, even when the name is a "$." path.
        value = self.traits.get(prop)
        if value is None and prop.startswith("$."):
            value = self.context_value(prop)
        return normalize(value)

    def context_value(self, path):
        if not _DOTTED_PATH.fullmatch(path):
            try:
                jsonpath_rfc9535.compile(path)
            except jsonpath_rfc9535.JSONPathSyntaxError:
                return None  # Not JSONPath, so only a trait name, which was already looked up.
            raise Unsupported(Reason.UNSUPPORTED_JSONPATH, f"syntax beyond dotted names: {path!r}")
        root, *names = path[2:].split(".")
        if root == "flags":
            return self.flag_field(names)
        if root in ("features", "segments"):
            raise Unsupported(Reason.UNMODELLED_CONTEXT_ROOT, f"$.{root}")
        node = {
            "environment": {"key": self.environment.key, "name": self.environment.name},
            "identity": {"identifier": self.identifier, "key": self.identity_key, "traits": self.traits},
        }.get(root)
        for name in names:
            node = node.get(name) if isinstance(node, dict) else None
        return node if is_scalar(node) else None

    def flag_field(self, names):
        if not names:
            return None
        flag = self.resolve(names[0])
        if flag is None or len(names) == 1:
            return None
        if names[1] == "metadata":
            raise Unsupported(Reason.FLAG_METADATA, ".".join(["$.flags", *names]))
        if len(names) > 2 or names[1] not in _FLAG_FIELDS:
            return None
        value = getattr(flag, names[1])
        return value if is_scalar(value) else None

    def resolve(self, feature):
        """A flag read by a segment condition, resolved from the segments that override it."""
        if feature in self.resolved:
            return self.resolved[feature]
        if feature in self.resolving:
            # The engine reports CIRCULAR_DEPENDENCY. Not modelled (section 7.13).
            raise Unsupported(Reason.CIRCULAR_FLAG_DEPENDENCY, f"through {feature!r}")
        default = self.environment.features.get(feature)
        if default is None:
            return None
        self.resolving.append(feature)
        try:
            winners = {}
            for segment in self.segments.values():
                own = [payload for payload in segment.overrides if payload.feature == feature]
                if own and self.memoized_match(segment):
                    for payload in own:
                        self.contend(winners, segment, payload)
            flag = self.flag(default, winners.get(feature))
        finally:
            self.resolving.pop()
        self.resolved[feature] = flag
        return flag

    def memoized_match(self, segment):
        if segment.key not in self.segment_memo:
            self.segment_memo[segment.key] = self.in_segment(segment)
        return self.segment_memo[segment.key]
