"""Run the WP02 round trip inside the disposable, bootstrapped Flagsmith stack."""

import os
from importlib.metadata import version

import django

django.setup()

from api_keys.models import MasterAPIKey
from django.db import transaction
from environments.models import Environment
from features.models import Feature


def verify(cli_binary):
    env = Environment.objects.get(project__name="Acme", name="Demo")
    sdk_key = env.api_keys.get(name="WITNESS demo", active=True).key
    feature, _ = Feature.objects.get_or_create(
        project=env.project, name="wp02_roundtrip",
        defaults={"initial_value": "control", "default_enabled": True},
    )
    admin_record, admin_secret = MasterAPIKey.objects.create_key(
        name="WP02 round trip", organisation=env.project.organisation,
    )
    base_url = "http://localhost:8000"
    try:
        http = extract_http(base_url, sdk_key)
        cli = extract_cli(
            executable=cli_binary, environment="Demo",
            env={
                **os.environ,
                "FLAGSMITH_API_URL": base_url,
                "FLAGSMITH_API_KEY_localhost_8000": admin_secret,
                "FLAGSMITH_PROJECT": str(env.project_id),
            },
        )
    finally:
        admin_record.delete()

    def semantically_equal(left, right):
        return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)

    feature_present = any(item["feature"]["name"] == feature.name for item in http["feature_states"])
    try:
        extract_in_transaction(env.pk)
    except ExtractionError:
        requires_atomic = True
    else:
        requires_atomic = False
    with transaction.atomic():
        before_edit = extract_in_transaction(env.pk)
        Environment.objects.filter(pk=env.pk).update(name="WP02 proposed")
        proposed = extract_in_transaction(env.pk)
        concurrent = extract_http(base_url, sdk_key)
        transaction.set_rollback(True)
    after = extract_http(base_url, sdk_key)
    results = {
        "fixture_feature_present": feature_present,
        "cli_equals_http": semantically_equal(cli, http),
        "requires_atomic": requires_atomic,
        "transaction_before_edit_equals_http": semantically_equal(before_edit, http),
        "transaction_sees_proposed_name": proposed["name"] == "WP02 proposed",
        "concurrent_http_sees_committed_document": semantically_equal(concurrent, http),
        "rollback_restores_original_document": semantically_equal(after, http),
    }
    print(json.dumps({
        "engine_version": version("flagsmith-flag-engine"),
        "cli_version": subprocess.check_output([cli_binary, "--version"], text=True).strip(),
        "checks": results,
        "transaction_difference_fields": [
            name for name in ("name", "updated_at", "project", "feature_states", "identity_overrides")
            if not semantically_equal(before_edit.get(name), http.get(name))
        ],
    }))
    return all(results.values())
