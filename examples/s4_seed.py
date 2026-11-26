"""Seed S4's flag, ordinary segments, and a stored identity override."""

import json
from datetime import timedelta
from importlib.metadata import version

import django

django.setup()

from django.db import transaction
from django.utils import timezone

from api_keys.models import MasterAPIKey
from environments.identities.models import Identity
from environments.models import EnvironmentAPIKey
from features.models import Feature, FeatureSegment, FeatureState
from features.multivariate.models import MultivariateFeatureOption, MultivariateFeatureStateValue
from organisations.models import Organisation
from segments.models import Condition, Segment, SegmentRule


def make_segment(project, name, property_name, value):
    predicate = {"operator": "EQUAL", "property": property_name, "value": value}
    segment = Segment.objects.create(
        project=project, name=name,
        rules_data=[{"type": "ALL", "conditions": [predicate], "rules": []}],
    )
    rule = SegmentRule.objects.create(segment=segment, type="ALL")
    condition = Condition.objects.create(rule=rule, **predicate)
    return segment, {"id": segment.pk, "rule": {"type": "ALL", "id": rule.pk, "rules": [],
                                                "conditions": [{**predicate, "id": condition.pk}]}}


def make_override(env, feature, default, segment, options, weights):
    version = default.environment_feature_version
    link = FeatureSegment.objects.create(
        environment=env, feature=feature, segment=segment, environment_feature_version=version,
    )
    state = FeatureState.objects.create(
        environment=env, feature=feature, feature_segment=link, enabled=True,
        environment_feature_version=version,
    )
    for option, weight in zip(options, weights, strict=True):
        MultivariateFeatureStateValue.objects.create(
            feature_state=state, multivariate_feature_option=option, percentage_allocation=weight,
        )
    return link.priority


with transaction.atomic():
    organisation = Organisation.objects.get(name="WITNESS")
    project = organisation.projects.get(name="Acme")
    env = project.environments.get(name="Demo")
    if not (env.use_v2_feature_versioning and env.use_identity_composite_key_for_hashing
            and env.use_identity_overrides_in_local_eval):
        raise RuntimeError("S4 needs a v2 environment with composite hashing and local overrides")
    _, admin_key = MasterAPIKey.objects.create_key(
        name="S4 experiment probe", organisation=organisation, expiry_date=timezone.now() + timedelta(hours=2),
    )
    server = EnvironmentAPIKey.objects.get(environment=env, name="WITNESS demo", active=True)
    feature = Feature.objects.create(project=project, name="checkout_cta_s4", initial_value="control", default_enabled=True)
    options = [
        MultivariateFeatureOption.objects.create(
            feature=feature, key=name, string_value=name, default_percentage_allocation=50,
        ) for name in ("blue", "green")
    ]
    state = feature.feature_states.get(environment=env, identity=None, feature_segment=None)
    _, audience = make_segment(project, "s4-audience", "cohort", "eligible")
    competitor_segment, competitor = make_segment(project, "s4-staff-competitor", "role", "staff")
    outside_segment, outside = make_segment(project, "s4-outsider-competitor", "role", "outside-override")
    competitor["initial_priority"] = make_override(env, feature, state, competitor_segment, options, (100, 0))
    outside["initial_priority"] = make_override(env, feature, state, outside_segment, options, (0, 100))

    stored = Identity.objects.create(identifier="s4-stored-override", environment=env)
    override = FeatureState.objects.create(feature=feature, environment=env, identity=stored, enabled=False)
    value = override.feature_state_value
    value.set_value("identity-block", "string")
    value.save()

print(json.dumps({
    "project_id": project.pk, "environment_id": env.pk, "environment_key": env.api_key,
    "admin_key": admin_key, "server_key": server.key, "feature_id": feature.pk, "feature_name": feature.name,
    "variant_ids": [option.pk for option in options], "audience": audience, "competitor": competitor,
    "outside_competitor": outside, "stored_identity_id": stored.pk, "stored_identifier": stored.identifier,
    "api_engine_version": version("flagsmith-flag-engine"),
}))
