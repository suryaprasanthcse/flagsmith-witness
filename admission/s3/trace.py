"""Expose route and authenticator names as probe-only HTTP response headers."""

import json
from functools import wraps

from rest_framework.views import APIView

from environments.models import Environment
from features.models import Feature, FeatureSegment
from features.versioning.models import EnvironmentFeatureVersion
from segments.models import Segment


def mapping(request, route):
    kwargs = route.kwargs
    environment = getattr(request, "environment", None)
    if environment is not None:
        return {"kind": "sdk_environment", "environment_ids": [environment.pk]}
    if route.url_name == "project-segments-detail" and {"project_pk", "pk"} <= kwargs.keys():
        project = int(kwargs["project_pk"])
        segment = Segment._base_manager.filter(pk=kwargs["pk"], project_id=project).exists()
        ids = list(Environment.objects.filter(project_id=project).order_by("pk").values_list("id", flat=True))
        return {"kind": "project_environments", "project_id": project, "segment_exists": segment, "environment_ids": ids}
    if {"environment_pk", "feature_pk"} <= kwargs.keys():
        environment = Environment.objects.filter(pk=kwargs["environment_pk"]).first()
        feature = Feature.objects.filter(pk=kwargs["feature_pk"], project_id=environment.project_id).exists() if environment else False
        version_matches = None
        if feature and "pk" in kwargs:
            version_matches = EnvironmentFeatureVersion.objects.filter(
                uuid=kwargs["pk"], environment_id=environment.pk, feature_id=kwargs["feature_pk"],
            ).exists()
        return {"kind": "explicit_environment", "environment_ids": [environment.pk] if environment else [],
                "feature_belongs_to_project": feature, "version_belongs_to_environment_and_feature": version_matches}
    if route.url_name == "feature-segment-update-priorities":
        submitted = [entry["id"] for entry in request.data]
        rows = list(FeatureSegment._base_manager.filter(pk__in=submitted).order_by("pk").values("id", "feature_id", "environment_id"))
        return {"kind": "body_feature_segment_ids", "submitted_ids": submitted, "rows": rows,
                "environment_ids": sorted({row["environment_id"] for row in rows})}
    return None


class TraceAuthentication:
    def __init__(self, get_response):
        self.get_response = get_response
        original = APIView.finalize_response

        @wraps(original)
        def finalize(view, request, response, *args, **kwargs):
            response = original(view, request, response, *args, **kwargs)
            route = request.resolver_match
            authenticator = getattr(request, "_authenticator", None)
            if authenticator is None:
                auth = "none"
            else:
                cls = type(authenticator)
                auth = f"{cls.__module__}.{cls.__qualname__}"
            response["X-Witness-S3-Auth"] = auth
            if route is not None:
                response["X-Witness-S3-Route"] = route.view_name
                if 200 <= response.status_code < 300:
                    try:
                        evidence = mapping(request, route)
                    except (TypeError, ValueError, KeyError):
                        evidence = None
                    if evidence is not None:
                        response["X-Witness-S3-Mapping"] = json.dumps(evidence, separators=(",", ":"))
            return response

        APIView.finalize_response = finalize

    def __call__(self, request):
        return self.get_response(request)
