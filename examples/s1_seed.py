"""Load synthetic S1 fixtures in the pinned API container through standard input."""

import copy
import json
import math
import platform
from datetime import timedelta
from importlib.metadata import version

import django

django.setup()

from django.db import transaction
from django.utils import timezone
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids as bucket

from api_keys.models import MasterAPIKey
from environments.identities.models import Identity
from environments.identities.traits.models import Trait
from environments.models import Environment, EnvironmentAPIKey
from features.models import Feature, FeatureSegment, FeatureState
from features.multivariate.models import MultivariateFeatureOption
from organisations.models import Organisation
from projects.models import Project
from segments.models import Condition, Segment, SegmentRule


def create_rule(spec, **parent):
    rule = SegmentRule.objects.create(type=spec["type"], **parent)
    for cond in spec["conditions"]:
        Condition.objects.create(rule=rule, **cond)
    for child in spec.get("rules", []):
        create_rule(child, rule=rule)


def create_segment(project, name, rules):
    segment = Segment.objects.create(name=name, project=project, rules_data=rules)
    for rule in rules:
        create_rule(rule, segment=segment)
    return segment


def default_state(feature, env):
    return feature.feature_states.get(environment=env, identity=None, feature_segment=None)


def set_value(state, value):
    state_value = state.feature_state_value
    state_value.set_value(value, "string")
    state_value.save()


def add_override(feature, env, segment, value, priority=None):
    version = default_state(feature, env).environment_feature_version
    link = FeatureSegment.objects.create(
        feature=feature, segment=segment, environment=env, environment_feature_version=version,
    )
    if priority is not None:
        FeatureSegment.objects.filter(pk=link.pk).update(priority=priority)
    state = FeatureState.objects.create(
        feature=feature, environment=env, enabled=True, feature_segment=link,
        environment_feature_version=version,
    )
    set_value(state, value)


def build(environment, spec):
    project = environment.project
    extra = {"feature_ids": {}, "segments": {}, "variant_ids": {}}
    for flag in spec["flags"]:
        name = flag["name"]
        feature = Feature.objects.create(
            name=name, project=project, initial_value="control", default_enabled=bool(flag.get("variants")),
        )
        extra["feature_ids"][name] = feature.pk
        for variant, weight in flag.get("variants", []):
            option = MultivariateFeatureOption.objects.create(
                feature=feature, key=variant, string_value=variant, default_percentage_allocation=weight,
            )
            extra["variant_ids"][variant] = option.pk
        for segment_spec in flag["segments"]:
            segment = create_segment(project, segment_spec["name"], segment_spec["rules"])
            threshold = None
            if spec["setup"] == "percentage" and name in ("at_bucket", "below_bucket"):
                exact = bucket([segment.pk, spec["identities"][0]["traits"]["t"]])
                threshold = exact if name == "at_bucket" else math.nextafter(exact, -math.inf)
                segment.rules.first().conditions.update(value=repr(threshold))
                segment_spec["rules"][0]["conditions"][0]["value"] = repr(threshold)
                Segment.objects.filter(pk=segment.pk).update(rules_data=segment_spec["rules"])
            extra["segments"][segment.name] = {"id": segment.pk, "threshold": threshold}
            if threshold is not None:
                extra["segments"][segment.name]["bucket"] = exact
            add_override(feature, environment, segment, segment_spec.get("value", "targeted"),
                         segment_spec.get("priority"))
    return extra


def seed_hash_cases(environment, spec, extra):
    feature = environment.project.features.get(name="multivariate")
    state = default_state(feature, environment)
    FeatureState.objects.filter(pk=state.pk).update(mv_hashing_salt=73017)
    state.refresh_from_db()
    stored = Identity.objects.create(environment=environment, identifier="s1-hash-pending")
    seed = state.mv_hashing_seed
    internal = bucket([seed, str(stored.pk)])
    for index in range(10000):
        identifier = f"s1-bucket-{index}"
        composite = bucket([seed, f"{environment.api_key}_{identifier}"])
        bare = bucket([seed, identifier])
        if (composite < 50) != (internal < 50) and (bare < 50) == (composite < 50):
            break
    else:
        raise RuntimeError("Could not find a discriminating stored identity")
    stored.identifier = identifier
    stored.save(update_fields=["identifier"])
    for index in range(10000):
        transient_id = f"s1-unpersisted-{index}"
        transient_composite = bucket([seed, f"{environment.api_key}_{transient_id}"])
        transient_bare = bucket([seed, transient_id])
        if (transient_composite < 50) != (transient_bare < 50):
            break
    else:
        raise RuntimeError("Could not find a discriminating transient identity")
    spec["identities"] = [
        {"label": "stored", "identifier": identifier, "traits": {}},
        {"label": "unpersisted", "identifier": transient_id, "traits": {}},
    ]
    extra["hash"] = {
        "mv_hashing_seed": seed, "state_id": state.pk, "stored_identity_id": stored.pk,
        "stored_buckets": {"internal": internal, "composite": composite, "bare": bare},
        "unpersisted_buckets": {"composite": transient_composite, "bare": transient_bare},
        "composite_enabled": environment.use_identity_composite_key_for_hashing,
    }


def seed_identity_override(environment, identifier):
    stored = Identity.objects.create(environment=environment, identifier=identifier)
    Trait.objects.create(identity=stored, trait_key="t", **Trait.generate_trait_value_data("stored"))
    feature = environment.project.features.get(name="override")
    state = FeatureState.objects.create(feature=feature, environment=environment, identity=stored, enabled=True)
    set_value(state, "identity")


def seed(organisation, spec, composite=True):
    spec = copy.deepcopy(spec)
    suffix = spec["setup"] or "base"
    if suffix == "hash_keys":
        suffix = "composite_on" if composite else "composite_off"
    project = Project.objects.create(organisation=organisation, name=f"{spec['probe']} {suffix}")
    options = {} if composite else {"use_identity_composite_key_for_hashing": False}
    if suffix == "identity_override_document_off":
        options["use_identity_overrides_in_local_eval"] = False
    environment = Environment.objects.create(name="Probe", project=project, use_v2_feature_versioning=True, **options)
    key = EnvironmentAPIKey.objects.create(environment=environment, name="S1 replay")
    extra = build(environment, spec)

    if suffix in ("identity_override", "identity_override_document_off"):
        seed_identity_override(environment, spec["identities"][0]["identifier"])
    if spec["setup"] == "hash_keys":
        seed_hash_cases(environment, spec, extra)
    if spec["setup"] == "experiment":
        rules = [{"type": "ALL", "conditions": [{"operator": "EQUAL", "property": "t", "value": "audience"}]}]
        audience = create_segment(project, "s1-audience", rules)
        stored_rule = audience.rules.get()
        extra["audience"] = {"id": audience.pk, "rule_id": stored_rule.pk,
                             "condition_id": stored_rule.conditions.get().pk, "rules": rules}
    if spec["setup"] == "percentage":
        segment_id = extra["segments"]["zero"]["id"]
        for index in range(150000):
            candidate = f"s1-zero-{index}"
            if bucket([segment_id, f"{environment.api_key}_{candidate}"]) == 0:
                spec["identities"].append({"label": "exact_zero", "identifier": candidate, "traits": {}})
                extra["zero_bucket"] = 0
                break
        else:
            raise RuntimeError("Could not find a zero-bucket identity")

    return {
        "fixture": spec, "fixture_name": suffix, "server_key": key.key,
        "environment_key": environment.api_key, "project_id": project.pk, "details": extra,
    }


with transaction.atomic():
    organisation = Organisation.objects.create(name=f"WITNESS S1 {run_id}")
    _, admin_key = MasterAPIKey.objects.create_key(
        name="S1 local replay", organisation=organisation, expiry_date=timezone.now() + timedelta(hours=2),
    )
    setups = []
    for spec in fixtures:
        setups.append(seed(organisation, spec))
        if spec["setup"] == "hash_keys":
            setups.append(seed(organisation, spec, composite=False))

print(json.dumps({
    "admin_key": admin_key,
    "engine_dependencies": {name: version(name) for name in engine_dependencies},
    "python": platform.python_version(),
    "v2_environments": len(setups),
    "setups": setups,
}))
