"""Inspect pinned API mappings and rows that the S1 HTTP responses do not expose."""

import json

import django

django.setup()

from django.db import transaction
from flag_engine.segments.evaluator import get_context_value
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids as bucket

from environments.identities.traits.fields import TraitValueField
from environments.models import Environment
from environments.sdk.services import get_identified_transient_identity_and_traits
from evaluation.mappers import map_environment_to_evaluation_context
from experimentation.models import Experiment
from experimentation.services import _get_live_rollout_override
from features.models import FeatureSegment, FeatureState
from segments.models import Condition, Segment, SegmentRule


def attach_regex(environment, segment_id):
    source = "admin API"
    if segment_id is None:
        # Inject the same fixture for evaluator tests if the admin API refuses it.
        source = "ORM fallback after admin save failed"
        segment = Segment.objects.create(project=environment.project, name="invalid-pattern")
        rule = SegmentRule.objects.create(segment=segment, type="ALL")
        Condition.objects.create(rule=rule, operator="REGEX", property="t", value="[")
    else:
        segment = Segment.objects.get(pk=segment_id, project=environment.project)
    feature = environment.project.features.get(name="invalid_regex")
    default = feature.feature_states.get(environment=environment, feature_segment=None, identity=None)
    version = default.environment_feature_version
    override = FeatureSegment.objects.create(
        feature=feature, segment=segment, environment=environment, environment_feature_version=version,
    )
    FeatureState.objects.create(
        feature=feature, environment=environment, feature_segment=override, enabled=True,
        environment_feature_version=version,
    )
    return {"segment_id": segment.pk, "segment_source": source}


def inspect_experiment(environment, experiment_id):
    experiment = Experiment.objects.get(pk=experiment_id, environment=environment)
    segment = experiment.rollout_segment
    state = _get_live_rollout_override(experiment)
    return {
        "experiment_status": experiment.status,
        "system_segment": {
            "id": segment.pk, "name": segment.name, "is_system_segment": segment.is_system_segment,
            "managed_by": segment.managed_by, "rules_data": segment.rules_data,
        },
        "live_override": {
            "enabled": state.enabled, "priority": state.feature_segment.priority,
            "value": state.get_feature_state_value(),
            "weights": list(state.multivariate_feature_state_values.values_list("percentage_allocation", flat=True)),
        } if state else None,
    }


def inspect_mapping(environment, cases):
    segments = environment.get_segments_from_cache()
    results = []
    for case in cases:
        submitted = [
            {"trait_key": key, "trait_value": TraitValueField(allow_null=True).run_validation(value)}
            for key, value in case["traits"].items()
        ]
        identity, traits = get_identified_transient_identity_and_traits(environment, case["identifier"], submitted)
        context = map_environment_to_evaluation_context(
            environment=environment, identity=identity, traits=traits, segments=segments,
        )
        results.append({
            "label": case["label"], "trait_input_to_engine": context["identity"]["traits"],
            "engine_condition_operand": get_context_value(context, "t"),
            "segment_context_order": [segment["name"] for segment in context["segments"].values()],
        })
    return results


def inspect_identities(environment):
    return [
        {"identifier": identity.identifier,
         "traits": {trait.trait_key: trait.trait_value for trait in identity.identity_traits.all()}}
        for identity in environment.identities.all()
    ]


def inspect_hashing(environment, cases):
    results = []
    for case in cases:
        identity, traits = get_identified_transient_identity_and_traits(environment, case["identifier"], [])
        context = map_environment_to_evaluation_context(
            environment=environment, identity=identity, traits=traits, segments=environment.get_segments_from_cache(),
        )
        feature_key = context["features"]["multivariate"]["key"]
        identity_key = context["identity"]["key"]
        results.append({
            "label": case["label"], "identity_database_id": identity.pk, "identity_key": identity_key,
            "feature_hashing_key": feature_key, "bucket": bucket([feature_key, identity_key]),
        })
    return results


environment = Environment.objects.get(project_id=parameters.pop("project_id"))
with transaction.atomic():
    result = {
        "attach_regex": attach_regex,
        "experiment": inspect_experiment,
        "identities": inspect_identities,
        "hashing": inspect_hashing,
        "mapping": inspect_mapping,
    }[action](environment, **parameters)
print(json.dumps(result))
