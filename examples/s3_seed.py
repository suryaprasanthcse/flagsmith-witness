"""Add the second project environment and frontend settings for S3."""

import json

import django

django.setup()

from django.db import transaction

from environments.models import Environment
from features.models import Feature
from organisations.models import Organisation
from projects.models import Project

with transaction.atomic():
    project = Project.objects.get(pk=project_id)
    demo = Environment.objects.get(project=project, name="Demo")
    publish = Feature.objects.create(project=project, name="s3_publish", initial_value="before")
    scheduled = Feature.objects.create(project=project, name="s3_scheduled", initial_value="before")
    sibling = Environment.objects.create(project=project, name="Sibling", use_v2_feature_versioning=True)
    controls = Organisation.objects.create(name="S3 dashboard controls")
    local = Project.objects.create(organisation=controls, name="Dashboard controls")
    dashboard = Environment.objects.create(project=local, name="Dashboard")

print(json.dumps({
    "demo_key": demo.api_key, "sibling_key": sibling.api_key, "dashboard_key": dashboard.api_key,
    "sibling_environment_id": sibling.pk, "dashboard_environment_id": dashboard.pk,
    "publish_feature_id": publish.pk, "scheduled_feature_id": scheduled.pk,
    "checkout_feature_id": project.features.get(name="checkout_cta").pk,
    "admin_panel_feature_id": project.features.get(name="admin_panel").pk,
}))
