"""Capture the three S1 evaluations and their inputs without writing credentials."""

import argparse
import dataclasses
import json
import math
import os
import platform
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from flag_engine.context.mappers import map_any_value_to_context_value
from flag_engine.engine import get_evaluation_result
from flag_engine.segments.evaluator import get_enriched_context
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids as bucket
from flagsmith import Flagsmith
from flagsmith.local_evaluation import LocalEvaluation

from bootstrap import BASE_URL, COMPOSE, ROOT, read_env
from s1_cases import FIXTURES, condition, rule

ENGINE_DEPS = (
    "flagsmith-flag-engine", "jsonpath-rfc9535", "iregexp-check", "regex", "semver", "typing-extensions",
)


def run_django(path, **variables):
    prefix = "\n".join(f"{name} = {value!r}" for name, value in variables.items())
    script = prefix + "\n" + Path(__file__).with_name(path).read_text(encoding="utf-8")
    process_env = {key: value for key, value in os.environ.items() if key not in read_env()}
    output = subprocess.run(
        [*COMPOSE, "exec", "-T", "flagsmith", "python", "-"], cwd=ROOT, env=process_env,
        input=script, encoding="utf-8", capture_output=True, timeout=240,
    )
    if output.returncode:
        error = output.stderr.splitlines()[-1] if output.stderr else "no error type"
        lines = re.findall(r'File "<stdin>", line (\d+)', output.stderr)
        raise RuntimeError(f"{path} failed at stdin lines {lines}: {error.partition(':')[0]}")
    return json.loads(output.stdout.splitlines()[-1])


def http(method, path, headers, payload=None, *, raw=None):
    if payload is not None:
        raw = json.dumps(payload, allow_nan=False)
    data = raw.encode() if raw is not None else None
    request = Request(
        f"{BASE_URL}{path}", data=data, method=method,
        headers={"Content-Type": "application/json", **headers},
    )
    response = {"method": method, "path": path}
    if raw is not None:
        response["request_body"] = raw
    try:
        with urlopen(request, timeout=30) as result:
            response.update(status=result.status, body=result.read().decode("utf-8"))
    except HTTPError as error:
        with error:
            response.update(status=error.code, body=error.read().decode("utf-8"))
    return response


def document_headers(setup):
    return {"X-Environment-Key": setup["server_key"]}


def get_document(setup):
    response = http("GET", "/environment-document/", document_headers(setup))
    if response["status"] != 200:
        raise RuntimeError(f"Environment document returned HTTP {response['status']}")
    return json.loads(response["body"])


def evaluate_http(setup, case):
    identifier = case["identifier"]
    payload = {"identifier": identifier, "transient": True}
    headers = document_headers(setup)
    if token := case.get("json_token"):
        raw = json.dumps(payload)[:-1] + ', "traits": [{"trait_key": "t", "trait_value": ' + token + '}]}'
        return http("POST", "/identities/", headers, raw=raw)
    payload["traits"] = [{"trait_key": key, "trait_value": value} for key, value in case["traits"].items()]
    return http("POST", "/identities/", headers, payload)


@dataclasses.dataclass
class OfflineDocument:
    document: dict

    def get_environment(self):
        return self.document


def evaluate_in_process(document, identifier, traits, *, reverse_segments=False):
    local = LocalEvaluation.from_environment_document(document)
    context, _ = local.get_identity_context(identifier, traits)
    if reverse_segments:
        context["segments"] = dict(reversed(list(context["segments"].items())))
    enriched = get_enriched_context(context)
    result = {
        "identity_context": enriched["identity"],
        "condition_operand_types": {
            name: type(map_any_value_to_context_value(value)).__name__
            for name, value in enriched["identity"].get("traits", {}).items()
        },
        "segment_context_order": [segment["name"] for segment in enriched.get("segments", {}).values()],
    }
    if "multivariate" in enriched["features"]:
        hashing_key = enriched["features"]["multivariate"]["key"]
        result["hashing_key"] = hashing_key
        result["bucket"] = bucket([hashing_key, enriched["identity"]["key"]])
    try:
        result["result"] = get_evaluation_result(context)
    except (re.error, TypeError, ValueError, ArithmeticError) as error:
        result["error"] = error_result(error)
    return result


def evaluate_sdk(document, identifier, traits, feature_name=None):
    client = Flagsmith(offline_mode=True, enable_local_evaluation=True, offline_handler=OfflineDocument(document))
    flags = client.get_identity_flags(identifier, traits, transient=True)
    if feature_name is not None:
        return dataclasses.asdict(flags.get_flag(feature_name))
    # Materialise all results, as the API does for POST /identities/.
    return {"flags": [dataclasses.asdict(flag) for flag in flags.all_flags()]}


def observed_error(function, *args):
    try:
        return function(*args)
    except (KeyError, re.error, TypeError, ValueError, ArithmeticError) as error:
        return {"error": error_result(error)}


def error_result(error):
    return {"type": type(error).__name__, "module": type(error).__module__, "message": str(error)}


def evaluate_all(setup, case, document):
    identifier = case["identifier"]
    traits = case["traits"]
    if token := case.get("json_token"):
        traits = {"t": float(token)}
    result = {
        "input": case,
        "api": evaluate_http(setup, case),
        "engine": observed_error(evaluate_in_process, document, identifier, traits),
        "python_sdk": observed_error(evaluate_sdk, document, identifier, traits),
    }
    if setup["fixture"]["probe"] == "P-09":
        result["engine_reversed_segment_order"] = evaluate_in_process(
            document, identifier, traits, reverse_segments=True,
        )
    if setup["fixture"]["probe"] == "P-18" and "t" in traits:
        value = map_any_value_to_context_value(traits["t"])
        result["raw_engine_mapper_diagnostic"] = {"value": value, "type": type(value).__name__}
    return result


def setup_regex(setup, admin_headers):
    payload = {"name": "invalid-pattern", "rules": [rule(condition("REGEX", "["))]}
    result = http("POST", f"/projects/{setup['project_id']}/segments/", admin_headers, payload)
    accepted = result["status"] == 201
    segment_id = json.loads(result["body"])["id"] if accepted else None
    observations = {"admin_save": result}
    if accepted:
        document = get_document(setup)
        case = setup["fixture"]["identities"][0]
        observations["before_override_attachment"] = {
            "environment_document": document,
            "evaluation": evaluate_all(setup, case, document),
            "python_sdk_one_flag": observed_error(
                evaluate_sdk, document, case["identifier"], case["traits"], "invalid_regex",
            ),
        }
    details = run_django("s1_inspect.py", action="attach_regex", parameters={
        "project_id": setup["project_id"], "segment_id": segment_id,
    })
    observations["fixture_attachment"] = details
    return observations


def setup_experiment(setup, admin_headers):
    details = setup["details"]
    audience = details["audience"]
    path = f"/environments/{setup['environment_key']}/experiments/"
    result = {"before_create": get_document(setup)}
    result["create"] = create = http("POST", path, admin_headers, {
        "name": "S1 rollout", "hypothesis": "Probe materialized rollout",
        "feature": details["feature_ids"]["experiment_flag"],
        "experiment_rollout": {
            "enabled": True, "rollout_percentage": 100,
            "feature_state_value": {"type": "string", "value": "control"},
            "multivariate_feature_state_values": [
                {"multivariate_feature_option": variant, "percentage_allocation": weight}
                for variant, weight in zip(details["variant_ids"].values(), (35, 65), strict=True)
            ],
            "audience": {"match": "all", "segment_ids": [audience["id"]]},
        },
    })
    if create["status"] != 201:
        return result
    experiment_id = json.loads(create["body"])["id"]
    result["draft_document"] = get_document(setup)
    result["start"] = start = http("POST", f"{path}{experiment_id}/start/", admin_headers, {})
    if start["status"] != 200:
        return result
    result["running_document"] = running_document = get_document(setup)
    result["running_evaluations_before_edits"] = [
        evaluate_all(setup, case, running_document) for case in setup["fixture"]["identities"]
    ]
    result["database"] = run_django("s1_inspect.py", action="experiment", parameters={
        "project_id": setup["project_id"], "experiment_id": experiment_id,
    })
    segment_path = f"/projects/{setup['project_id']}/segments/"
    result["system_segment_edit"] = http(
        "PATCH", f"{segment_path}{result['database']['system_segment']['id']}/", admin_headers,
        {"name": "s1-system-edit"},
    )
    result["source_audience_edit"] = http("PATCH", f"{segment_path}{audience['id']}/", admin_headers, {
        "rules": [{**rule({**condition("EQUAL", "edited"), "id": audience["condition_id"]}),
                   "id": audience["rule_id"]}],
    })
    result["source_audience_after_edit"] = http("GET", f"{segment_path}{audience['id']}/", admin_headers)
    return result


def json_safe(value):
    if dataclasses.is_dataclass(value):
        return json_safe(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return {"nonfinite_float": repr(value)}
    return value


def write_capture(path, value, credentials):
    output = json.dumps(json_safe(value), indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    # String replacement also covers wire bodies, composite keys and admin URL paths.
    for credential, replacement in sorted(credentials.items(), key=lambda item: -len(item[0])):
        output = output.replace(credential, replacement)
    path.write_text(output, encoding="utf-8", newline="\n")


def main():
    started = datetime.now(timezone.utc)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probes", nargs="*", metavar="P-NN")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "s1")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12):
        parser.error("Run this script in the Python 3.12 .venv")
    unknown = set(args.probes) - {fixture["probe"] for fixture in FIXTURES}
    if unknown:
        parser.error(f"Unknown probe labels: {', '.join(sorted(unknown))}")
    fixtures = [fixture for fixture in FIXTURES if not args.probes or fixture["probe"] in args.probes]
    local_versions = {name: version(name) for name in ENGINE_DEPS}
    seeded = run_django("s1_seed.py", fixtures=fixtures, run_id=uuid.uuid4().hex[:10], engine_dependencies=ENGINE_DEPS)
    if seeded["engine_dependencies"] != local_versions:
        raise SystemExit("API and local engine dependency versions differ")
    args.output.mkdir(parents=True, exist_ok=True)
    admin_headers = {"Authorization": f"Api-Key {seeded['admin_key']}"}
    credentials = {value: "<redacted:local-secret>" for value in read_env().values() if value}
    credentials[seeded["admin_key"]] = "<redacted:admin-key>"
    for setup in seeded["setups"]:
        credentials[setup["server_key"]] = "<redacted:server-key>"
        credentials[setup["environment_key"]] = "<redacted:environment-key>"

    captures = {}
    for setup in seeded["setups"]:
        fixture = setup["fixture"]
        probe = fixture["probe"]
        print(f"Evaluating {probe} {setup['fixture_name']}", flush=True)
        changes = {}
        if fixture["setup"] == "regex_api_save":
            changes = setup_regex(setup, admin_headers)
        if fixture["setup"] == "experiment":
            changes = setup_experiment(setup, admin_headers)
        document = get_document(setup)
        capture = {
            "fixture_name": setup["fixture_name"], "fixture": fixture, "database_fixture": setup["details"],
            "setup_requests_and_results": changes,
            "environment_document": document,
            "cases": [evaluate_all(setup, case, document) for case in fixture["identities"]],
        }
        if probe in ("P-07", "P-09"):
            capture["api_mapper_diagnostic"] = run_django("s1_inspect.py", action="mapping", parameters={
                "project_id": setup["project_id"], "cases": fixture["identities"],
            })
        if probe == "P-11":
            capture["api_hashing_diagnostic"] = run_django("s1_inspect.py", action="hashing", parameters={
                "project_id": setup["project_id"], "cases": fixture["identities"],
            })
        if probe == "P-17":
            capture["storage_after_requests"] = run_django("s1_inspect.py", action="identities", parameters={
                "project_id": setup["project_id"],
            })
        captures.setdefault(probe, []).append(capture)
        write_capture(args.output / f"{probe}.json", captures[probe], credentials)
    write_capture(args.output / "versions.json", {
        "api_engine_dependencies": seeded["engine_dependencies"], "local_engine_dependencies": local_versions,
        "api_python": seeded["python"], "flagsmith_python_sdk": version("flagsmith"),
        "local_python": platform.python_version(), "fixture_environments_v2": seeded["v2_environments"],
        "started_utc": started.isoformat(), "finished_utc": datetime.now(timezone.utc).isoformat(),
    }, credentials)


if __name__ == "__main__":
    main()
