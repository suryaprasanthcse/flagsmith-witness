"""Environment document to reference model, with SDK-style mapping (the SDK path).

Order is kept wherever evaluation can observe it: segments, rules, conditions,
overrides and variants.
"""

import uuid
from dataclasses import dataclass

from .errors import CompositeKeyDisabled

_IDENTITY_OVERRIDES = "identity_overrides"


@dataclass(frozen=True)
class Variant:
    key: str | None
    value: object
    weight: float
    priority: int


@dataclass(frozen=True)
class Payload:
    """One feature state: an environment default, a segment override or an identity override."""

    feature: str
    hashing_key: str
    enabled: bool
    value: object
    variants: tuple = ()
    priority: float = float("inf")


@dataclass(frozen=True)
class Segment:
    key: str
    name: str
    rules: list
    overrides: tuple


@dataclass(frozen=True)
class Environment:
    key: str
    name: str
    features: dict
    segments: dict
    identity_overrides: dict


def _payload(state):
    variants = []
    for entry in state.get("multivariate_feature_state_values") or ():
        option = entry["multivariate_feature_option"]
        variants.append(
            Variant(
                key=option.get("key"),
                value=option["value"],
                weight=entry["percentage_allocation"],
                priority=entry.get("id") or uuid.UUID(entry["mv_fs_value_uuid"]).int,
            )
        )
    placement = state.get("feature_segment")
    return Payload(
        feature=state["feature"]["name"],
        hashing_key=str(state.get("django_id") or state["featurestate_uuid"]),
        enabled=state["enabled"],
        value=state["feature_state_value"],
        variants=tuple(variants),
        priority=placement["priority"] if placement else float("inf"),
    )


def _rule(rule):
    return {
        "type": rule["type"],
        "conditions": [
            {
                "property": condition.get("property_") or "",
                "operator": condition["operator"],
                "value": condition["value"],
            }
            for condition in rule.get("conditions", [])
        ],
        "rules": [_rule(child) for child in rule.get("rules", [])],
    }


def _identity_segment(identifier, states):
    """Identity overrides behave as a segment for one identifier that beats every priority."""
    condition = {"property": "$.identity.identifier", "operator": "IN", "value": [identifier]}
    return Segment(
        key=_IDENTITY_OVERRIDES,
        name=_IDENTITY_OVERRIDES,
        rules=[{"type": "ALL", "conditions": [condition], "rules": []}],
        overrides=tuple(
            Payload(
                feature=state["feature"]["name"],
                hashing_key="",
                enabled=state["enabled"],
                value=state["feature_state_value"],
                priority=float("-inf"),
            )
            for state in states
        ),
    )


def load_environment(document):
    if not document.get("use_identity_composite_key_for_hashing", True):
        raise CompositeKeyDisabled("use_identity_composite_key_for_hashing is disabled")
    features = {payload.feature: payload for payload in map(_payload, document["feature_states"])}
    segments = {}
    for segment in document["project"]["segments"]:
        key = str(segment["id"])
        segments[key] = Segment(
            key=key,
            name=segment["name"],
            rules=[_rule(rule) for rule in segment["rules"]],
            overrides=tuple(_payload(state) for state in segment.get("feature_states") or ()),
        )
    identity_overrides = {
        entry["identifier"]: _identity_segment(entry["identifier"], entry["identity_features"])
        for entry in document.get("identity_overrides") or ()
        if entry["identity_features"]
    }
    return Environment(
        key=document["api_key"],
        name=document["name"],
        features=features,
        segments=segments,
        identity_overrides=identity_overrides,
    )
