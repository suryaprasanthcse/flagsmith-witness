"""S2 transaction probe for the demo writes handled by pinned Flagsmith views."""

import json

from django.db import connection, transaction
from django.http import JsonResponse
from django.urls import Resolver404, resolve
from django.utils import timezone

from environments.authentication import EnvironmentKeyAuthentication
from environments.identities.models import Identity
from environments.identities.traits.models import Trait
from environments.models import Environment
from evaluation.services import evaluate_identity
from features.models import FeatureSegment

from .evidence import changed_tables, snapshot

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
IDENTIFIER = "s2-staff"
TRAITS = {"role": "staff"}


def project_for_write(request):
    try:
        match = resolve(request.path_info)
    except Resolver404:
        return None
    view = getattr(match.func, "cls", None)
    if EnvironmentKeyAuthentication in getattr(view, "authentication_classes", ()):
        return None
    if "project_pk" in match.kwargs:
        return match.kwargs["project_pk"]
    if "environment_pk" in match.kwargs:
        return Environment.objects.filter(pk=match.kwargs["environment_pk"]).values_list("project_id", flat=True).first()
    if request.path_info == "/api/v1/features/feature-segments/update-priorities/":
        try:
            ids = [entry["id"] for entry in json.loads(request.body)]
        except (ValueError, KeyError, TypeError):
            return None
        projects = set(FeatureSegment.objects.filter(pk__in=ids).values_list("feature__project_id", flat=True))
        if len(projects) == 1:
            return projects.pop()
    return None


def oracle_b(project):
    flags = {}
    for environment in Environment.objects.filter(project_id=project).order_by("pk"):
        identity = Identity(environment=environment, identifier=IDENTIFIER, created_date=timezone.now())
        traits = [
            Trait(identity=identity, trait_key=key, **Trait.generate_trait_value_data(value))
            for key, value in TRAITS.items()
        ]
        result = evaluate_identity(identity, traits=traits).result
        flags[str(environment.pk)] = {
            "name": environment.name,
            "flags": {
                name: {key: flag.get(key) for key in ("enabled", "value", "variant", "reason")}
                for name, flag in result["flags"].items()
            },
        }
    return flags


class DenyWrites:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in WRITE_METHODS or not request.path_info.startswith("/api/v1/"):
            return self.get_response(request)
        project = project_for_write(request)
        if project is None:
            return self.get_response(request)

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [0x5749544E, project])
                cursor.execute("SELECT txid_current()")
                before_txid = cursor.fetchone()[0]
            before = snapshot()
            before_flags = oracle_b(project)

            response = self.get_response(request)
            if not 200 <= response.status_code < 300:
                transaction.set_rollback(True)
                return response
            if not getattr(request.user, "is_authenticated", False):
                return response

            after_flags = oracle_b(project)
            after = snapshot()
            with connection.cursor() as cursor:
                cursor.execute("SELECT txid_current()")
                after_txid = cursor.fetchone()[0]
            transaction.set_rollback(True)
            return JsonResponse({
                "code": "witness_violation",
                "detail": "WITNESS denied this change in the save-time gate probe.",
                "invariant": {"id": "s2-deny-all", "description": "Deny every mapped demo write"},
                "environment": [{"id": pk, "name": state["name"]} for pk, state in before_flags.items()],
                "witness": {"identifier": IDENTIFIER, "traits": TRAITS},
                "observed": {"oracle_b_before": before_flags, "oracle_b_after": after_flags},
                "region": "All demo identities in the gate probe",
                "certificate": None,
                "mode": "enforcing",
                "probe": {
                    "upstream_status": response.status_code,
                    "outer_atomic_active": connection.in_atomic_block,
                    "transaction_before": before_txid,
                    "transaction_after": after_txid,
                    "pending_table_changes": changed_tables(before, after),
                    "pending_environment_updated_at": after["environment_updated_at"],
                },
            }, status=409)
