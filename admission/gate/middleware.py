"""Protect self-hosted administrative writes with one PostgreSQL transaction."""

from time import monotonic
import json
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.db import connection, transaction
from django.http import JsonResponse
from django.utils.module_loading import import_string

from compiler.canonical import canonical_hash
from compiler.extractor import extract_in_transaction

from .oracles import aggregate_observations, confirm, mode_for
from .scope import affected_environments, authenticated_write

_LOCK_NAMESPACE = 0x5749544E


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _verify(payload, timeout):
    if settings.WITNESS_VERIFIER:
        return import_string(settings.WITNESS_VERIFIER)(payload, timeout)
    request = Request(
        settings.WITNESS_VERIFY_URL, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        return json.load(response)


def _deny(code, status, environment, mode, *, finding=None, actual=None):
    finding = finding or {}
    response = {
        "code": code,
        "invariant": finding.get("invariant"),
        "environment": {"name": environment.name, "key": environment.api_key},
        "witness": finding.get("witness"),
        "observed": {"oracle_a": finding.get("oracle_a"), "oracle_b": actual},
        "region": finding.get("region"),
        "certificate": finding.get("certificate"),
        "mode": mode,
    }
    if "proof_certificate" in finding:
        response.update(proof_certificate=finding["proof_certificate"], proof_run=finding["proof_run"])
    if finding.get("reason"):
        response["reason"] = finding["reason"]
    return JsonResponse(response, status=status)


def _certify(finding, actual, confirmation_seconds):
    if "proof" not in finding:
        return finding
    proof = finding["proof"]
    report = {
        **proof, "solver": {**proof["solver"], "gate_timeout_seconds": settings.WITNESS_GATE_TIMEOUT},
        "verdicts": [{
            "verdict": "VIOLATED", "invariant": finding["invariant"], "path": finding["path"],
            "abstractions": proof["solver"]["abstractions"],
            "trusted_traits": finding["invariant"].get("trusted_traits", False),
            "witness": finding["witness"], "oracle_a": finding["oracle_a"], "oracle_b": actual,
            "raises": finding["oracle_a"].get("raises"),
        }],
    }
    certificate_id = canonical_hash(report)
    return {
        **finding, "certificate": certificate_id,
        "proof_certificate": {"id": certificate_id, **report},
        "proof_run": {"certificate": certificate_id, "invariants": [{
            "id": finding["invariant"].get("id"), "path": finding["path"],
            "verification_seconds": finding["verification_seconds"], "confirmation_seconds": confirmation_seconds,
        }]},
    }


def _failure(code, environment, mode, warnings):
    policy = settings.WITNESS_POLICIES.get(str(environment.pk), {})
    allow = code == "witness_unavailable" and policy.get("on_unavailable") == "allow"
    if mode == "advisory" or allow:
        warnings.add(code)
        return None
    return _deny(code, 503, environment, mode)


def _finish_aggregate(finding, environment, deadline):
    wire = finding["aggregate"]
    pool = wire["pool"]
    try:
        batch = aggregate_observations(environment, pool["identifiers"], pool["traits"], deadline)
        remaining = deadline - monotonic()
        if batch["reason"] or remaining <= 0:
            return {**finding, "status": "UNKNOWN", "reason": batch["reason"] or "aggregate deadline"}
        answer = _verify({"aggregate_replay": {**wire, "oracle_b": batch["observations"]}}, remaining)["aggregate"]
    except (OSError, ValueError, KeyError, TypeError):
        return {**finding, "status": "UNKNOWN", "reason": "aggregate oracle unavailable"}
    if monotonic() >= deadline or answer.get("pool_sha256") != wire["first"]["pool_sha256"]:
        return {**finding, "status": "UNKNOWN", "reason": "aggregate replay invalid or timed out"}
    return {**finding, "status": answer["status"], "oracle_a": answer["oracle_a"],
            "oracle_b": answer["oracle_b"], "certificate": answer.get("certificate")}


def _decide(findings, environment, mode, warnings, deadline):
    for finding in findings:
        started = monotonic()
        aggregate = finding["status"] == "AGGREGATE"
        if aggregate:
            finding = _finish_aggregate(finding, environment, deadline)
        status = finding["status"]
        policy = finding.get("invariant") or {}
        if status in ("PROVED", "NOT_CONFIRMED"):
            continue
        if aggregate and status == "VIOLATED":
            if mode == "enforcing" and policy.get("on_violation", "block") == "block":
                actual = finding["oracle_b"]
                certified = _certify(finding, actual, monotonic() - started)
                return _deny("witness_violation", 409, environment, mode, finding=certified, actual=actual)
            warnings.add("witness_violation")
            continue
        if status in ("CANDIDATE", "VIOLATED"):
            witness = finding.get("witness")
            if not isinstance(witness, dict) or not isinstance(witness.get("identifier"), str):
                warnings.add("witness_unconfirmed")
                continue
            matches, actual = confirm(environment, witness, finding.get("oracle_a"))
            if not matches:
                warnings.add("witness_divergent")
            elif mode == "enforcing" and policy.get("on_violation", "block") == "block":
                certified = _certify(finding, actual, monotonic() - started)
                return _deny("witness_violation", 409, environment, mode, finding=certified, actual=actual)
            else:
                warnings.add("witness_violation")
        elif status == "UNKNOWN" and mode == "enforcing" and policy.get("on_unknown") == "block":
            return _deny("witness_unknown", 409, environment, mode, finding=finding)
        else:
            warnings.add("witness_" + status.lower())
            if finding.get("reason") == "circular-flag-dependency":
                warnings.add("witness_circular-flag-dependency")
    return None


class AdmissionGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        classified = authenticated_write(request)
        if classified is None:
            return self.get_response(request)
        route, actor = classified
        query = affected_environments(route, request, actor).select_related("project").order_by("pk")
        affected = list(query)
        if not affected:
            return self.get_response(request)

        warnings = set()
        with transaction.atomic():
            with connection.cursor() as cursor:
                for project_id in sorted({environment.project_id for environment in affected}):
                    cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_LOCK_NAMESPACE, project_id])

            before = {}
            for environment in affected:
                mode = mode_for(environment)
                if mode == "off":
                    continue
                try:
                    before[environment.pk] = (mode, extract_in_transaction(environment.pk))
                except Exception:
                    if denial := _failure("witness_error", environment, mode, warnings):
                        transaction.set_rollback(True)
                        return denial

            response = self.get_response(request)
            if not 200 <= response.status_code < 300:
                transaction.set_rollback(True)
                return response

            deadline = monotonic() + settings.WITNESS_GATE_TIMEOUT
            for environment in affected:
                if environment.pk not in before:
                    continue
                mode, original = before[environment.pk]
                try:
                    after = extract_in_transaction(environment.pk)
                except Exception:
                    denial = _failure("witness_error", environment, mode, warnings)
                else:
                    request_info = {"endpoint": route.view_name, "actor": str(actor.pk),
                                    "method": request.method, "path": request.path}
                    denial = self.verify(environment, mode, original, after, request_info, warnings, deadline)
                if denial is not None:
                    transaction.set_rollback(True)
                    return denial

        if warnings:
            response["X-Witness-Warnings"] = ",".join(sorted(warnings))
        return response

    @staticmethod
    def verify(environment, mode, before, after, request_info, warnings, deadline):
        timeout = deadline - monotonic()
        if timeout <= 0:
            return _failure("witness_unavailable", environment, mode, warnings)
        snapshot = {
            "environment": environment.pk, "before": before, "after": after,
            "invariant_set_version": settings.WITNESS_POLICIES.get(str(environment.pk), {}).get("invariant_set_version"),
            "request": request_info,
        }
        try:
            result = _verify(snapshot, timeout)
            findings = result["verdicts"]
            if not isinstance(findings, list) or any(not isinstance(item, dict) or "status" not in item for item in findings):
                raise ValueError("Invalid verifier response")
        except (URLError, OSError, ValueError, KeyError, TypeError):
            return _failure("witness_unavailable", environment, mode, warnings)
        if monotonic() > deadline:
            return _failure("witness_unavailable", environment, mode, warnings)
        return _decide(findings, environment, mode, warnings, deadline)
