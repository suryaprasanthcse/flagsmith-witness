"""Run in a disposable Flagsmith Compose project provisioned by bootstrap.py."""

import json
from importlib.metadata import version
from types import SimpleNamespace

import django

django.setup()

from django.conf import settings
from rest_framework.test import APIClient

from environments.models import Environment
from evaluation.mappers import map_condition_to_segment_condition
from segments.models import Condition
from segments.serializers import ConditionSerializer, SegmentSerializer


def run():
    environment = Environment.objects.get(project__name="Acme", name="Demo")
    key = environment.api_keys.get(name="WITNESS demo", active=True)
    segment_name = "wp04-overnight-f6"
    environment.project.segments.filter(name=segment_name).delete()
    serializer = SegmentSerializer(
        data={
            "name": segment_name,
            "rules": [{"type": "ALL", "conditions": [
                {"operator": "IS_SET", "property": "omitted"},
                {"operator": "EQUAL", "property": "explicit", "value": None},
                {"operator": "EQUAL", "property": "stored-null", "value": "before"},
            ]}],
        },
        context={"view": SimpleNamespace(kwargs={"project_pk": environment.project_id})},
    )
    serializer.is_valid(raise_exception=True)
    segment = serializer.save()
    Condition.objects.filter(rule__segment=segment, property="stored-null").update(value=None)
    response = APIClient().get(
        "/api/v1/environment-document/", HTTP_HOST="localhost", HTTP_X_ENVIRONMENT_KEY=key.key,
    )
    if response.status_code != 200:
        raise RuntimeError(f"SDK document HTTP {response.status_code}")

    sdk_segment = next(item for item in response.json()["project"]["segments"] if item["id"] == segment.pk)
    sdk_values = {item["property_"]: item["value"] for item in sdk_segment["rules"][0]["conditions"]}
    api_values = {
        item.property: map_condition_to_segment_condition(item)["value"]
        for item in Condition.objects.filter(rule__segment=segment)
    }
    long_value = ConditionSerializer(data={"operator": "EQUAL", "property": "long", "value": "9" * 4301})
    long_accepted = long_value.is_valid()
    return {
        "sdk_endpoint_status": response.status_code,
        "engine_version": version("flagsmith-flag-engine"),
        "sdk_document_values": sdk_values,
        "api_evaluation_mapper_values": api_values,
        "configured_condition_value_limit": settings.SEGMENT_CONDITION_VALUE_LIMIT,
        "serializer_accepts_4301_digit_value": long_accepted,
        "long_value_error_codes": [error.code for error in long_value.errors.get("value", [])],
    }


if __name__ == "__main__":
    print(json.dumps(run()))
