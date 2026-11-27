"""Concrete oracle replay and bounded refinement for violation candidates."""

from dataclasses import dataclass
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flag_engine.engine import get_evaluation_result
from flagsmith.local_evaluation import LocalEvaluation

MAX_REFINEMENTS = 8


@dataclass(frozen=True)
class Observation:
    flags: dict | None = None
    segments: tuple[str, ...] | None = None
    raises: str | None = None
    http_status: int | None = None
    enrollments: dict | None = None


@dataclass(frozen=True)
class Confirmation:
    status: str
    reason: str | None = None
    witness: object = None
    oracle_a: Observation | None = None
    oracle_b: Observation | None = None
    rejected: tuple = ()


class OracleFailure(ValueError):
    pass


def _flag(flag, *, api=False):
    return {
        "enabled": flag["enabled"], "value": flag["feature_state_value" if api else "value"],
        "variant": flag.get("variant"), "reason": flag["reason"].split(";", 1)[0],
    }


def from_engine(result):
    enrollments = {}
    for name, flag in result["flags"].items():
        experiment = (flag.get("metadata") or {}).get("experiment") or {}
        if experiment.get("in_experiment") and experiment.get("id") is not None:
            enrollments[name] = experiment["id"]
    return Observation(
        {name: _flag(value) for name, value in result["flags"].items()},
        tuple(segment["name"] for segment in result["segments"]), enrollments=enrollments,
    )


def local_oracle(document):
    sdk = LocalEvaluation.from_environment_document(document)

    def observe(witness):
        try:
            context, _ = sdk.get_identity_context(witness.identifier, witness.traits)
            result = get_evaluation_result(context)
        except Exception as error:
            return Observation(raises=type(error).__name__)
        return from_engine(result)

    return observe


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def remote_oracle(base_url, server_key, *, timeout=3.0):
    """Evaluate a witness as a transient identity on an authorized Flagsmith API."""
    if not server_key.startswith("ser."):
        raise ValueError("A server-side key is required")
    base = base_url.rstrip("/")
    endpoint = (base if base.endswith("/api/v1") else base + "/api/v1") + "/identities/"

    def observe(witness):
        body = {
            "identifier": witness.identifier, "transient": True,
            "traits": [{"trait_key": key, "trait_value": value} for key, value in witness.traits.items()],
        }
        try:
            request = Request(endpoint, data=json.dumps(body, allow_nan=False).encode(), method="POST",
                              headers={"Content-Type": "application/json", "X-Environment-Key": server_key})
            with build_opener(_NoRedirect()).open(request, timeout=timeout) as reply:
                data = json.load(reply)
            flags, enrollments = {}, {}
            carries_experiment_metadata = False
            for flag in data["flags"]:
                name = flag["feature"]["name"]
                flags[name] = _flag(flag, api=True)
                metadata = flag.get("metadata") or {}
                if "experiment" in flag or "experiment" in metadata:
                    carries_experiment_metadata = True
                    experiment = flag.get("experiment") or metadata.get("experiment") or {}
                    if experiment.get("in_experiment") and experiment.get("id") is not None:
                        enrollments[name] = experiment["id"]
            return Observation(flags, http_status=200, enrollments=enrollments if carries_experiment_metadata else None)
        except HTTPError as error:
            error.close()
            if error.code == 500:
                return Observation(http_status=500)
            raise OracleFailure(f"Oracle B HTTP {error.code}") from None
        except (URLError, OSError, ValueError, KeyError, TypeError):
            raise OracleFailure("Oracle B request failed") from None

    return observe


def _concrete(oracle, witness):
    try:
        observed = oracle(witness)
    except (OracleFailure, OSError, ValueError):
        return None
    return observed if isinstance(observed, Observation) else None


def confirm(
    search, oracle_a, violates, *, oracle_b=None, gate=False,
    can_refine=lambda *_: False, max_refinements=MAX_REFINEMENTS,
):
    """Return a definite violation only after two concrete confirmations."""
    rejected = []
    while True:
        candidate = search(tuple(witness for witness, _ in rejected))
        if candidate.status != "CANDIDATE":
            return Confirmation(candidate.status, candidate.reason, rejected=tuple(rejected))
        witness = candidate.witness
        if witness is None:
            return Confirmation("UNKNOWN", "aggregate confirmation pending", rejected=tuple(rejected))
        first = _concrete(oracle_a, witness)
        if first is None:
            return Confirmation("UNKNOWN", "Oracle A unavailable", witness, rejected=tuple(rejected))
        if not violates(first, witness):
            if not can_refine(candidate, first):
                return Confirmation("UNKNOWN", "compiler-disagreement", witness, first, rejected=tuple(rejected))
            if len(rejected) >= max_refinements:
                return Confirmation("UNKNOWN", "abstraction", witness, first, rejected=tuple(rejected))
            rejected.append((witness, first))
            continue
        if oracle_b is None:
            status, reason = ("CANDIDATE", None) if gate else ("UNKNOWN", "Oracle B unavailable")
            return Confirmation(status, reason, witness, first, rejected=tuple(rejected))
        second = _concrete(oracle_b, witness)
        if second is None:
            return Confirmation("UNKNOWN", "Oracle B unavailable", witness, first, rejected=tuple(rejected))
        both_raise = first.raises and (second.raises == first.raises or second.http_status == 500)
        if not (both_raise or (not first.raises and violates(second, witness))):
            return Confirmation("DIVERGENT", witness=witness, oracle_a=first, oracle_b=second, rejected=tuple(rejected))
        return Confirmation("VIOLATED", witness=witness, oracle_a=first, oracle_b=second, rejected=tuple(rejected))


def audit(results):
    definite = [item for item in results if item.status == "VIOLATED"]
    complete = sum(item.oracle_a is not None and item.oracle_b is not None for item in definite)
    return {"definite_violations": len(definite), "with_both_oracles": complete,
            "missing_confirmation": len(definite) - complete}
