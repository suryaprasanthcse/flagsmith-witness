"""Create the local S2 demo fixtures inside the pinned Django application."""

import json
import os
from importlib.metadata import version

import django

django.setup()

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from rest_framework.authtoken.models import Token

from environments.models import Environment, EnvironmentAPIKey
from features.models import Feature, FeatureSegment, FeatureState
from features.multivariate.models import MultivariateFeatureOption
from features.versioning.models import EnvironmentFeatureVersion
from organisations.models import Organisation, OrganisationRole, UserOrganisation
from projects.models import Project
from segments.models import Condition, Segment, SegmentRule
from users.models import FFAdminUser

from witness_s2.evidence import snapshot


def create_segment(project, name):
    definition = {"operator": "EQUAL", "property": "role", "value": "staff"}
    child_data = {"type": "ALL", "conditions": [definition], "rules": []}
    segment = Segment.objects.create(
        name=name, project=project, rules_data=[{"type": "ALL", "conditions": [], "rules": [child_data]}],
    )
    parent = SegmentRule.objects.create(segment=segment, type="ALL")
    child = SegmentRule.objects.create(rule=parent, type="ALL")
    condition = Condition.objects.create(rule=child, **definition)
    return segment, {
        "id": parent.pk, "type": "ALL", "conditions": [], "rules": [{
            "id": child.pk, "type": "ALL", "rules": [],
            "conditions": [{**definition, "id": condition.pk}],
        }],
    }


def add_override(feature, environment, segment, value):
    version = feature.feature_states.get(environment=environment, feature_segment=None).environment_feature_version
    link = FeatureSegment.objects.create(
        feature=feature, segment=segment, environment=environment, environment_feature_version=version,
    )
    state = FeatureState.objects.create(
        feature=feature, environment=environment, feature_segment=link,
        environment_feature_version=version, enabled=True,
    )
    set_value(state, value)
    return link


def set_value(state, value):
    stored = state.feature_state_value
    stored.set_value(value, "string")
    stored.save()


def versions_url(environment, feature):
    return reverse("api-v1:versioning:environment-feature-versions-list", args=[environment.pk, feature.pk])


with transaction.atomic():
    organisation = Organisation.objects.create(name="WITNESS S2")
    project = Project.objects.create(organisation=organisation, name="Acme")
    environment = Environment.objects.create(project=project, name="Demo", use_v2_feature_versioning=True)
    key = EnvironmentAPIKey.objects.create(environment=environment, name="WITNESS S2 SDK")
    admin = FFAdminUser.objects.create_user(
        email="s2-admin@example.invalid", password=admin_password, first_name="S2", last_name="Operator",
    )
    UserOrganisation.objects.create(user=admin, organisation=organisation, role=OrganisationRole.ADMIN)
    token = Token.objects.create(user=admin)

    admin_panel = Feature.objects.create(project=project, name="admin_panel", initial_value="control")
    staff, staff_rule = create_segment(project, "staff")
    fallback, _ = create_segment(project, "staff-fallback")
    candidate, _ = create_segment(project, "staff-candidate")
    staff_link = add_override(admin_panel, environment, staff, "staff-access")
    fallback_link = add_override(admin_panel, environment, fallback, "fallback-access")

    checkout = Feature.objects.create(project=project, name="checkout_cta", initial_value="control", default_enabled=True)
    options = [
        MultivariateFeatureOption.objects.create(
            feature=checkout, key=name, string_value=name, default_percentage_allocation=50,
        ) for name in ("blue", "green")
    ]
    publish = Feature.objects.create(project=project, name="publish_flag", initial_value="live")
    draft = EnvironmentFeatureVersion.objects.create(environment=environment, feature=publish, created_by=admin)
    state, _ = FeatureState.objects.get_or_create(
        feature=publish, environment=environment, environment_feature_version=draft,
        feature_segment=None, identity=None, defaults={"enabled": True},
    )
    state.enabled = True
    state.save()
    set_value(state, "draft")

    segment_url = reverse("api-v1:projects:project-segments-detail", args=[project.pk, staff.pk])
    staff_rule["rules"][0]["conditions"][0]["value"] = "contractor"
    cases = [
        {"name": "segment-edit", "method": "PUT", "path": segment_url, "body": {
            "name": staff.name, "description": "", "rules": [staff_rule], "metadata": [],
        }},
        {"name": "override-add", "method": "POST", "path": versions_url(environment, admin_panel), "body": {
            "feature_states_to_create": [{
                "enabled": True, "feature_segment": {"segment": candidate.pk},
                "feature_state_value": {"string_value": "candidate-access", "value_type": "unicode"},
            }], "publish_immediately": True,
        }},
        {"name": "override-reorder", "method": "POST", "path": "/api/v1/features/feature-segments/update-priorities/", "body": [
            {"id": fallback_link.pk, "priority": 0}, {"id": staff_link.pk, "priority": 1},
        ]},
        {"name": "weight-change", "method": "POST", "path": versions_url(environment, checkout), "body": {
            "feature_states_to_update": [{
                "enabled": True, "feature_state_value": {"string_value": "control", "value_type": "unicode"},
                "multivariate_feature_state_values": [
                    {"multivariate_feature_option": option.pk, "percentage_allocation": weight}
                    for option, weight in zip(options, (0, 100), strict=True)
                ],
            }], "publish_immediately": True,
        }},
        {"name": "publish", "method": "POST", "path": reverse(
            "api-v1:versioning:environment-feature-versions-publish", args=[environment.pk, publish.pk, draft.uuid],
        ), "body": {}},
    ]

    middleware = list(settings.MIDDLEWARE)
    database = snapshot()
    metadata = {
        "settings_module": os.environ.get("DJANGO_SETTINGS_MODULE"),
        "runtime_uid": os.getuid(),
        "versioning_v2": environment.use_v2_feature_versioning,
        "task_run_method": settings.TASK_RUN_METHOD.value,
        "engine_version": version("flagsmith-flag-engine"),
        "middleware": middleware,
        "initial_tables": {group: list(tables) for group, tables in database["tables"].items()},
    }
print(json.dumps({
    "server_key": key.key, "admin_token": token.key,
    "metadata": metadata,
    "fixture": {"cases": cases, "project_id": project.pk, "segment_id": staff.pk, "environment_id": environment.pk},
}))
