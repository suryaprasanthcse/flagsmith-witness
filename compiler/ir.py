"""Ordered compiler records for the SDK environment-document shape."""

import re
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from .canonical import canonicalize
from .extractor import decode_document

type JSON = str | int | float | bool | None | list[JSON] | dict[str, JSON]
type RuleType = Literal["ALL", "ANY", "NONE"]

_FLAG_ENABLED = re.compile(r"\$\.flags\.((?:[^\W\d]|_)[\w-]*)\.enabled")


@dataclass(frozen=True)
class Condition:
    operator: str
    property: str
    value: JSON


@dataclass(frozen=True)
class Rule:
    type: RuleType
    conditions: tuple[Condition, ...]
    rules: tuple["Rule", ...]


@dataclass(frozen=True)
class Variant:
    key: str | None
    value: JSON
    weight: float
    priority: int


@dataclass(frozen=True)
class Payload:
    enabled: bool
    value: JSON
    variants: tuple[Variant, ...]
    hashing_key: str


@dataclass(frozen=True)
class Override:
    segment: str
    priority: int | float | None
    position: int
    payload: Payload


@dataclass(frozen=True)
class Feature:
    name: str
    id: int
    type: str
    default: Payload
    overrides: tuple[Override, ...]


@dataclass(frozen=True)
class Segment:
    key: str
    name: str
    rules: tuple[Rule, ...]
    is_system_segment: bool
    managed_by: str | None


@dataclass(frozen=True)
class IdentityOverride:
    identifier: str
    features: dict[str, Payload]


@dataclass(frozen=True)
class Dependency:
    feature: str
    referenced_feature: str


@dataclass(frozen=True)
class Experiment:
    id: int
    feature: str
    rollout_segment: str
    rollout_percentage: str
    frozen_audience: tuple[Rule, ...]
    override: Override


@dataclass(frozen=True)
class Environment:
    key: str
    name: str
    use_identity_composite_key_for_hashing: bool
    identity_overrides_in_local_eval: bool
    features: tuple[Feature, ...]
    segments: tuple[Segment, ...]
    identity_overrides: tuple[IdentityOverride, ...]
    dependencies: tuple[Dependency, ...]
    experiments: tuple[Experiment, ...]


def _payload(state):
    variants = tuple(
        Variant(
            key=entry["multivariate_feature_option"].get("key"),
            value=entry["multivariate_feature_option"]["value"],
            weight=entry["percentage_allocation"],
            priority=entry.get("id") or UUID(entry["mv_fs_value_uuid"]).int,
        )
        for entry in state.get("multivariate_feature_state_values") or ()
    )
    return Payload(
        enabled=state["enabled"],
        value=state["feature_state_value"],
        variants=variants,
        hashing_key=str(state.get("django_id") or state["featurestate_uuid"]),
    )


def _rule(raw):
    kind = raw["type"]
    if kind not in ("ALL", "ANY", "NONE"):
        raise ValueError("Unknown segment rule type")
    return Rule(
        kind,
        tuple(Condition(c["operator"], c.get("property_") or "", c["value"]) for c in raw.get("conditions") or ()),
        tuple(_rule(child) for child in raw.get("rules") or ()),
    )


def _referenced_features(rules):
    for rule in rules:
        for condition in rule.conditions:
            if match := _FLAG_ENABLED.fullmatch(condition.property):
                yield match[1]
        yield from _referenced_features(rule.rules)


def _experiment(segment, state, override):
    metadata = (state.get("metadata") or {}).get("experiment") or {}
    experiment_id = metadata.get("id")
    if not metadata.get("in_experiment") or segment.name != f"experiment-{experiment_id}-rollout":
        return None
    conditions = [
        (index, condition)
        for index, rule in enumerate(segment.rules)
        for condition in rule.conditions
        if condition.operator == "PERCENTAGE_SPLIT" and condition.property == "$.identity.key"
    ]
    if len(conditions) != 1:
        return None
    index, rollout = conditions[0]
    rule = segment.rules[index]
    if rule.type != "ALL" or not isinstance(rollout.value, str) or not isinstance(experiment_id, int):
        return None
    remainder = Rule(rule.type, tuple(c for c in rule.conditions if c is not rollout), rule.rules)
    audience = segment.rules[:index]
    if remainder.conditions or remainder.rules:
        audience += (remainder,)
    audience += segment.rules[index + 1 :]
    return Experiment(experiment_id, state["feature"]["name"], segment.key, rollout.value, audience, override)


def load_environment(source):
    """Build IR from an extracted document, retaining the SDK's observable order."""
    doc = decode_document(canonicalize(source))
    segments = []
    overrides = {}
    dependencies = {}
    experiments = []
    position = 0
    for raw in doc["project"].get("segments") or ():
        states = raw.get("feature_states") or ()
        system = raw.get("is_system_segment", False)
        managed_by = raw.get("managed_by")
        rules = tuple(_rule(rule) for rule in raw.get("rules") or ())
        segment = Segment(str(raw["id"]), raw["name"], rules, system, managed_by)
        reads = tuple(dict.fromkeys(_referenced_features(rules)))
        first_experiment = len(experiments)
        for state in states:
            name = state["feature"]["name"]
            priority = (state.get("feature_segment") or {}).get("priority")
            override = Override(segment.key, priority, position, _payload(state))
            position += 1
            overrides.setdefault(name, []).append(override)
            dependencies.update((Dependency(name, read), None) for read in reads)
            if experiment := _experiment(segment, state, override):
                experiments.append(experiment)
        if len(experiments) != first_experiment:
            segment = replace(segment, is_system_segment=True, managed_by=managed_by or "experiment")
        segments.append(segment)

    features = tuple(
        Feature(
            state["feature"]["name"], state["feature"]["id"], state["feature"]["type"],
            _payload(state), tuple(overrides.get(state["feature"]["name"], ())),
        )
        for state in doc["feature_states"]
    )
    identities = tuple(
        IdentityOverride(
            entry["identifier"],
            {state["feature"]["name"]: _payload(state) for state in entry["identity_features"]},
        )
        for entry in doc.get("identity_overrides") or ()
    )
    return Environment(
        doc["api_key"], doc["name"], doc.get("use_identity_composite_key_for_hashing", True),
        doc.get("use_identity_overrides_in_local_eval", True), features, tuple(segments), identities,
        tuple(dependencies), tuple(experiments),
    )
