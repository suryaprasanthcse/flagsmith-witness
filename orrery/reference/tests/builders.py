"""Build environment documents in the shape the SDK endpoint returns (see reports/s1)."""


def condition(operator, value, prop="t"):
    return {"operator": operator, "value": value, "property_": prop}


def rule(*conditions, type="ALL", rules=()):
    return {"type": type, "conditions": list(conditions), "rules": list(rules)}


def variant(row_id, key, value, weight):
    option = {"id": row_id, "value": value}
    if key is not None:
        option["key"] = key
    return {
        "id": row_id,
        "mv_fs_value_uuid": f"00000000-0000-4000-8000-{row_id:012d}",
        "multivariate_feature_option": option,
        "percentage_allocation": weight,
    }


def state(feature_id, name, django_id, *, enabled=True, value="targeted", priority=None, variants=()):
    return {
        "feature": {"id": feature_id, "name": name, "type": "MULTIVARIATE" if variants else "STANDARD"},
        "enabled": enabled,
        "django_id": django_id,
        "featurestate_uuid": f"11111111-1111-4111-8111-{django_id:012d}",
        "feature_segment": None if priority is None else {"priority": priority},
        "feature_state_value": value,
        "multivariate_feature_state_values": list(variants),
    }


def segment(segment_id, rules, overrides=(), name=None):
    return {"id": segment_id, "name": name or f"segment-{segment_id}", "rules": rules, "feature_states": list(overrides)}


def identity_override(identifier, states):
    return {"identifier": identifier, "identity_features": list(states)}


def document(features, segments=(), identity_overrides=(), *, key="env-key", name="Probe"):
    return {
        "api_key": key,
        "name": name,
        "use_identity_composite_key_for_hashing": True,
        "use_identity_overrides_in_local_eval": True,
        "feature_states": list(features),
        "identity_overrides": list(identity_overrides),
        "project": {"segments": list(segments)},
    }


def one_condition_document(operator, value, prop="t", **kwargs):
    """One feature whose single override is guarded by one condition."""
    return document(
        [state(1, "f", 100, enabled=False, value="control")],
        [segment(7, [rule(condition(operator, value, prop))], [state(1, "f", 101, priority=0)])],
        **kwargs,
    )
