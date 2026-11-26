"""Resolve the captured S3 routes and record direct SDK and scheduling controls."""

import json
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import monotonic, sleep

from bootstrap import read_env, write_env
from s3_bootstrap import FIXTURE, OUTPUT, compose, in_container, write_capture
from s3_dashboard import json_or_text


def http(method, path, *, key=None, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Environment-Key"] = key
    if token:
        headers["Authorization"] = f"Token {token}"
    connection = HTTPConnection("127.0.0.1", int(read_env()["WITNESS_PORT"]), timeout=15)
    try:
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = connection.getresponse()
        result = json_or_text(response.read().decode("utf-8"))
        return {
            "method": method, "path": path, "input": body, "status": response.status, "body": result,
            "authenticator": response.getheader("X-Witness-S3-Auth"), "route": response.getheader("X-Witness-S3-Route"),
            "mapping": json_or_text(response.getheader("X-Witness-S3-Mapping")),
        }
    finally:
        connection.close()


def classify():
    env = read_env()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    flows = json.loads((OUTPUT / "dashboard-calls.json").read_text(encoding="utf-8"))["flows"]
    public_paths = sorted({row["url"].split("?")[0] for calls in flows.values() for row in calls})
    paths = [path.replace("<redacted:s3_demo_client_key>", env["S3_DEMO_CLIENT_KEY"]) for path in public_paths]
    source = Path(__file__).with_name("s3_routes.py").read_text(encoding="utf-8")
    lookup = in_container(f"paths = {paths!r}\n" + source)
    write_capture(OUTPUT / "route-resolution.json", lookup)

    server_key = env["FLAGSMITH_SERVER_KEY"]
    sdk = [
        http("GET", "/api/v1/flags/", key=server_key),
        http("GET", "/api/v1/environment-document/", key=server_key),
        http("POST", "/api/v1/identities/", key=server_key, body={"identifier": "s3-sdk", "transient": True, "traits": []}),
        http("POST", "/api/v1/traits/", key=server_key, body={
            "trait_key": "s3_probe", "trait_value": "observed", "identity": {"identifier": "s3-sdk-traits"},
        }),
    ]
    write_capture(OUTPUT / "sdk-auth.json", sdk)

    future = datetime.now(timezone.utc) + timedelta(days=2)
    endpoint = f"/api/v1/environments/{fixture['environment_id']}/features/{fixture['scheduled_feature_id']}/versions/"
    requested = {"publish_immediately": True, "live_from": future.isoformat(), "feature_states_to_update": [{
        "enabled": True, "feature_state_value": {"string_value": "scheduled", "value_type": "unicode"},
    }]}
    before = http("GET", "/api/v1/flags/", key=server_key)
    result = http("POST", endpoint, token=env["S3_ADMIN_TOKEN"], body=requested)
    after = http("GET", "/api/v1/flags/", key=server_key)
    write_capture(OUTPUT / "direct-api-scheduled-publish.json", {"before": before, "mutation": result, "after": after})
    print(f"Classified {len(lookup)} distinct dashboard paths. SDK controls {[row['status'] for row in sdk]}. Direct schedule {result['status']}.")


def rotate_key():
    values = read_env()
    previous = values["S3_DEMO_CLIENT_KEY"]
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    replacement = in_container(f"environment_id = {fixture['environment_id']}\n" + """
import django
django.setup()
import json
from environments.models import Environment
environment = Environment.objects.get(pk=environment_id)
previous = environment.api_key
environment.api_key = Environment._meta.get_field("api_key").get_default()
environment.save(update_fields=["api_key"])
assert not Environment.objects.filter(api_key=previous).exists()
print(json.dumps(environment.api_key))
""")
    values["S3_DEMO_CLIENT_KEY"] = replacement
    write_env(values)
    # The old worker processes may hold an environment-key lookup in local memory.
    compose("restart", "flagsmith", timeout=40)
    deadline = monotonic() + 60
    while monotonic() < deadline:
        try:
            if http("GET", "/api/v1/flags/", key=replacement)["status"] == 200:
                break
        except (OSError, HTTPException):
            pass
        sleep(1)
    else:
        raise SystemExit("S3 did not return to health after key rotation")
    old_status = http("GET", "/api/v1/flags/", key=previous)["status"]
    write_capture(OUTPUT / "client-key-rotation.json", {
        "environment_id": fixture["environment_id"], "previous_key_accepted": old_status == 200,
        "previous_key_status": old_status, "replacement_key_status": 200,
    })
    if old_status == 200:
        raise SystemExit("Previous S3 demo client key was unexpectedly accepted")
    print(f"Rotated the disposable S3 demo key. Previous key returned HTTP {old_status}.")


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["rotate-key"]:
        rotate_key()
    else:
        classify()
