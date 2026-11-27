"""Authentication and affected-environment discovery for admin writes."""

import json

from django.urls import Resolver404, resolve
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import APIException

from api_keys.authentication import MasterAPIKeyAuthentication
from environments.authentication import EnvironmentKeyAuthentication
from environments.models import Environment
from features.models import Feature, FeatureSegment
from segments.models import Segment

WRITE_METHODS = frozenset(("POST", "PUT", "PATCH", "DELETE"))


def authenticated_write(request):
    if request.method not in WRITE_METHODS or not request.path_info.startswith("/api/v1/"):
        return None
    try:
        route = resolve(request.path_info)
    except Resolver404:
        return None
    view = getattr(route.func, "cls", None)
    if view is None:
        return None
    authenticators = view(**getattr(route.func, "initkwargs", {})).get_authenticators()
    for auth in authenticators:
        try:
            if isinstance(auth, EnvironmentKeyAuthentication):
                # SDK requests keep the view's authentication and handling.
                if request.headers.get("X-Environment-Key"):
                    return None
            elif isinstance(auth, SessionAuthentication):
                if request.user.is_authenticated:
                    return route, request.user
            elif isinstance(auth, (TokenAuthentication, MasterAPIKeyAuthentication)):
                result = auth.authenticate(request)
                if result is not None:
                    return route, result[0]
        except APIException:
            return None
    return None


def affected_environments(route, request, actor):
    kwargs = route.kwargs
    route_name = route.url_name or ""
    environments = Environment.objects.exclude(project__name="witness-control")
    if "environment_pk" in kwargs:
        return environments.filter(pk=kwargs["environment_pk"])
    if "environment_api_key" in kwargs:
        return environments.filter(api_key=kwargs["environment_api_key"])
    if "project_pk" in kwargs:
        return environments.filter(project_id=kwargs["project_pk"])
    if route_name.startswith("project-") and "pk" in kwargs:
        return environments.filter(project_id=kwargs["pk"])
    if "feature_pk" in kwargs:
        project = Feature.objects.filter(pk=kwargs["feature_pk"]).values_list("project_id", flat=True)
        return environments.filter(project_id__in=project)
    if "segment_pk" in kwargs:
        project = Segment.objects.filter(pk=kwargs["segment_pk"]).values_list("project_id", flat=True)
        return environments.filter(project_id__in=project)
    if route_name == "feature-segment-update-priorities":
        try:
            ids = [row["id"] for row in json.loads(request.body)]
        except (KeyError, TypeError, ValueError):
            return environments.none()
        affected = FeatureSegment.objects.filter(pk__in=ids).values_list("environment_id", flat=True)
        return environments.filter(pk__in=affected)
    organisations = actor.get_active_organisations()
    if "organisation_pk" in kwargs:
        organisations = organisations.filter(pk=kwargs["organisation_pk"])
    if route_name.startswith("environment-") and "api_key" in kwargs:
        return environments.filter(api_key=kwargs["api_key"])
    return environments.filter(project__organisation__in=organisations)
