"""Provision the demo in the pinned Flagsmith Django application."""

import json
from importlib.metadata import version

import django

django.setup()

from django.db import transaction
from environments.models import Environment, EnvironmentAPIKey
from features.versioning.tasks import enable_v2_versioning
from organisations.models import Organisation
from projects.models import Project


with transaction.atomic():
    organisation, _ = Organisation.objects.get_or_create(name="WITNESS")
    project, _ = Project.objects.get_or_create(organisation=organisation, name="Acme")
    environment, _ = Environment.objects.get_or_create(
        project=project, name="Demo", defaults={"use_v2_feature_versioning": True}
    )
    if not environment.use_v2_feature_versioning:
        enable_v2_versioning(environment.id)
        environment.refresh_from_db()
    if not environment.use_v2_feature_versioning:
        raise RuntimeError("Demo environment did not enable feature versioning v2")

    server_key = environment.api_keys.filter(name="WITNESS demo", active=True).first()
    if server_key is None or not server_key.is_valid:
        server_key = EnvironmentAPIKey.objects.create(
            environment=environment, name="WITNESS demo"
        )

print(json.dumps({"server_key": server_key.key, "engine_version": version("flagsmith-flag-engine")}))
