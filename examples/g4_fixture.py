"""Materialize G4's bounded configurations in the pinned Flagsmith image."""

import json
import sys
from uuid import uuid4

import django

django.setup()

from django.db import transaction
from compiler.extractor import extract_in_transaction
from environments.identities.models import Identity
from environments.models import Environment
from features.models import Feature, FeatureSegment, FeatureState
from features.multivariate.models import MultivariateFeatureOption, MultivariateFeatureStateValue
from organisations.models import Organisation
from projects.models import Project
from segments.models import Condition, Segment, SegmentRule


def rules_data(rules):
    return [{
        "type": rule["type"],
        "conditions": [{"operator": row["operator"], "property": row["property_"], "value": row["value"]}
                       for row in rule["conditions"]],
        "rules": rules_data(rule["rules"]),
    } for rule in rules]


def create_rules(rules, **parent):
    for rule in rules:
        node = SegmentRule.objects.create(type=rule["type"], **parent)
        for row in rule["conditions"]:
            Condition.objects.create(rule=node, **row)
        create_rules(rule["rules"], rule=node)


def set_payload(state, raw, options):
    value = state.feature_state_value
    value.set_value(raw["feature_state_value"], "string")
    value.save()
    for row in raw["multivariate_feature_state_values"]:
        option = row["multivariate_feature_option"]
        option_key = (state.feature_id, option["key"])
        if option_key not in options:
            options[option_key] = MultivariateFeatureOption.objects.create(
                feature=state.feature, key=option["key"], string_value=option["value"],
                default_percentage_allocation=0,
            )
        MultivariateFeatureStateValue.objects.update_or_create(
            feature_state=state, multivariate_feature_option=options[option_key],
            defaults={"percentage_allocation": row["percentage_allocation"]},
        )


def materialize(raw, organisation):
    project = Project.objects.create(organisation=organisation, name=f"{raw['name']}-{uuid4().hex[:8]}")
    env = Environment.objects.create(
        project=project, name=raw["name"], use_v2_feature_versioning=True,
        use_identity_composite_key_for_hashing=True, use_identity_overrides_in_local_eval=True,
    )
    features, options = {}, {}
    for row in raw["feature_states"]:
        name = row["feature"]["name"]
        feature = Feature.objects.create(
            project=project, name=name, initial_value=row["feature_state_value"], default_enabled=row["enabled"],
            type=row["feature"]["type"],
        )
        state = feature.feature_states.get(environment=env, identity=None, feature_segment=None)
        set_payload(state, row, options)
        features[name] = (feature, state.environment_feature_version)
    for source in raw["project"]["segments"]:
        rules = rules_data(source["rules"])
        segment = Segment.objects.create(name=source["name"], project=project, rules_data=rules)
        create_rules(rules, segment=segment)
        for row in source["feature_states"]:
            feature, version = features[row["feature"]["name"]]
            placement = FeatureSegment.objects.create(
                environment=env, feature=feature, segment=segment,
                environment_feature_version=version, priority=row["feature_segment"]["priority"],
            )
            state = FeatureState.objects.create(
                environment=env, feature=feature, feature_segment=placement,
                environment_feature_version=version, enabled=row["enabled"],
            )
            set_payload(state, row, options)
    for row in raw["identity_overrides"]:
        identity = Identity.objects.create(environment=env, identifier=row["identifier"])
        for override in row["identity_features"]:
            feature, _ = features[override["feature"]["name"]]
            state = FeatureState.objects.create(
                environment=env, feature=feature, identity=identity, enabled=override["enabled"],
            )
            set_payload(state, override, options)
    return {"environment": env.pk, "document": extract_in_transaction(env.pk)}


if __name__ == "__main__":
    fixtures = json.loads(sys.argv[1])
    organisation, _ = Organisation.objects.get_or_create(name="WITNESS G4")
    output = []
    for fixture in fixtures:
        try:
            with transaction.atomic():
                result = materialize(fixture, organisation)
        except Exception as error:
            result = {"error": type(error).__name__, "fixture": fixture["name"]}
        output.append(result)
    print(json.dumps(output))
