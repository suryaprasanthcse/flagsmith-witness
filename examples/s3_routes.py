"""Resolve recorded dashboard paths against the running S3 URL configuration and rows."""

import json

import django

django.setup()

from django.urls import resolve

from environments.models import Environment
from features.multivariate.models import MultivariateFeatureOption


def envs(query):
    return list(query.order_by("id").values_list("id", flat=True))


results = []
for path in paths:
    match = resolve(path)
    kwargs = match.kwargs
    view_cls = getattr(match.func, "cls", None)
    result = {
        "path": path, "route": match.view_name,
        "handler": match.func.__module__ + "." + match.func.__qualname__,
        "drf_view": f"{view_cls.__module__}.{view_cls.__qualname__}" if view_cls else None,
        "route_parameter_names": sorted(kwargs),
    }
    if match.url_name == "feature-mv-options-detail":
        project_id = int(kwargs["project_pk"])
        feature_id = int(kwargs["feature_pk"])
        option = MultivariateFeatureOption.objects.filter(pk=kwargs["pk"], feature_id=feature_id, feature__project_id=project_id).exists()
        result.update(mapping="feature-project-environments", project_id=project_id, feature_id=feature_id,
                      option_verified=option, environment_ids=envs(Environment.objects.filter(project_id=project_id)))
    elif match.url_name == "organisation-invite-links-list":
        organisation_id = int(kwargs["organisation_pk"])
        result.update(mapping="organisation-fallback-candidates", organisation_id=organisation_id,
                      environment_ids=envs(Environment.objects.filter(project__organisation_id=organisation_id)))
    elif path.endswith("/create-change-request/"):
        candidate_key = path.split("/")[4]
        result.update(mapping="key-resolves-but-no-drf-handler", environment_ids=envs(Environment.objects.filter(api_key=candidate_key)))
    results.append(result)

print(json.dumps(results))
