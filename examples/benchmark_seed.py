"""Materialize one scaled fixture in the pinned Flagsmith Django application."""

import json
import sys
from uuid import uuid4

import django

django.setup()

from django.db import transaction
from environments.models import Environment, EnvironmentAPIKey
from features.models import Feature, FeatureSegment, FeatureState
from features.multivariate.models import MultivariateFeatureOption, MultivariateFeatureStateValue
from organisations.models import Organisation
from projects.models import Project
from segments.models import Condition, Segment, SegmentRule


def rules_data(raw):
    return [{
        "type": item["type"],
        "conditions": [{"operator": clause["operator"], "property": clause["property_"], "value": clause["value"]}
                       for clause in item["conditions"]],
        "rules": rules_data(item["rules"]),
    } for item in raw]


def create_rules(segment, rules, parent=None):
    for raw in rules:
        fields = {"segment": segment} if parent is None else {"rule": parent}
        node = SegmentRule.objects.create(type=raw["type"], **fields)
        for clause in raw["conditions"]:
            Condition.objects.create(rule=node, **clause)
        create_rules(segment, raw["rules"], node)


def materialize(document):
    organisation, _ = Organisation.objects.get_or_create(name="WITNESS latency benchmark")
    project = Project.objects.create(organisation=organisation, name=f"{document['name']}-{uuid4().hex[:8]}")
    env = Environment.objects.create(project=project, name=document["name"], use_v2_feature_versioning=True)
    key = EnvironmentAPIKey.objects.create(environment=env, name="Latency benchmark")
    raw_segments = document["project"]["segments"]
    multivariate = {
        override["feature"]["name"]
        for segment in raw_segments for override in segment["feature_states"]
        if override["multivariate_feature_state_values"]
    }
    features = {}
    for raw in document["feature_states"]:
        name = raw["feature"]["name"]
        feature = Feature.objects.create(
            project=project, name=name, initial_value=raw["feature_state_value"],
            default_enabled=raw["enabled"], type="MULTIVARIATE" if name in multivariate else "STANDARD",
        )
        version = feature.feature_states.get(environment=env, identity=None, feature_segment=None).environment_feature_version
        features[name] = (feature, version)

    options = {}
    for raw in raw_segments:
        rules = rules_data(raw["rules"])
        segment = Segment.objects.create(name=raw["name"], project=project, rules_data=rules)
        create_rules(segment, rules)
        for override in raw["feature_states"]:
            feature, version = features[override["feature"]["name"]]
            placement = FeatureSegment.objects.create(
                feature=feature, environment=env, segment=segment,
                environment_feature_version=version, priority=override["feature_segment"]["priority"],
            )
            state = FeatureState.objects.create(
                feature=feature, environment=env, feature_segment=placement,
                environment_feature_version=version, enabled=override["enabled"],
            )
            stored = state.feature_state_value
            stored.set_value(override["feature_state_value"], "string")
            stored.save()
            for allocation in override["multivariate_feature_state_values"]:
                option = allocation["multivariate_feature_option"]
                identity = (feature.pk, option["key"])
                if identity not in options:
                    options[identity] = MultivariateFeatureOption.objects.create(
                        feature=feature, key=option["key"], string_value=option["value"],
                        default_percentage_allocation=0,
                    )
                MultivariateFeatureStateValue.objects.update_or_create(
                    feature_state=state, multivariate_feature_option=options[identity],
                    defaults={"percentage_allocation": allocation["percentage_allocation"]},
                )
    return {"key": key.key}


with transaction.atomic():
    result = materialize(json.load(sys.stdin))
print(json.dumps(result))
