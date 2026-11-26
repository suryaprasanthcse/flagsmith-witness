"""Measure experiment rollout representation and edits on the isolated S4 stack."""

import copy
import json
import os
import platform
from importlib.metadata import version
from pathlib import Path

from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids
from flagsmith.mappers import map_environment_document_to_context

os.environ["WITNESS_COMPOSE_PROJECT"] = "flagsmith-witness-s4"
os.environ["WITNESS_PORT"] = os.environ.get("S4_PORT", "18004")

from bootstrap import ROOT, read_env
from run_s1 import evaluate_all, get_document, http, run_django, write_capture

OUTPUT = ROOT / "reports" / "s4"
ROLLOUT = 60
WEIGHTS = (35, 65)


def document_shape(document, feature):
    context = map_environment_document_to_context(document)
    default = context["features"][feature]
    overrides = {
        segment["name"]: {"segment_key": segment["key"], "rules": segment["rules"], "payload": override}
        for segment in context["segments"].values()
        for override in segment["overrides"]
        if override["name"] == feature
    }
    return {"default": default, "overrides": overrides, "document_identity_overrides": document.get("identity_overrides")}


def require(response, expected):
    if response["status"] != expected:
        raise RuntimeError(f"Expected HTTP {expected}, observed {response['status']}")
    return json.loads(response["body"])


def rollout_cases(document, rollout, fixture):
    def buckets(identifier):
        identity_key = f"{document['api_key']}_{identifier}"
        rollout_bucket = get_hashed_percentage_for_object_ids([rollout["segment_key"], identity_key])
        variant_bucket = get_hashed_percentage_for_object_ids([rollout["payload"]["key"], identity_key])
        return {"rollout": rollout_bucket, "variant": variant_bucket}

    examples = {}
    for i in range(10000):
        identifier = f"s4-witness-{i}"
        scores = buckets(identifier)
        if scores["rollout"] > ROLLOUT:
            name = "outside"
        elif scores["variant"] < WEIGHTS[0]:
            name = "blue"
        else:
            name = "green"
        examples.setdefault(name, (identifier, scores))
        if len(examples) == 3:
            break
    if len(examples) != 3:
        raise RuntimeError("Unable to find witnesses for the rollout and both variants")

    cases = []
    for label, group, role, audience in [
        ("inside-blue", "blue", "guest", "eligible"),
        ("inside-green", "green", "guest", "eligible"),
        ("inside-staff", "green", "staff", "eligible"),
        ("inside-contractor", "green", "contractor", "eligible"),
        ("outside-bucket", "outside", "guest", "eligible"),
        ("outside-audience", "green", "guest", "external"),
        ("new-audience-only", "green", "guest", "new-audience"),
        ("outside-preempted", "green", "outside-override", "external"),
        ("stored-override", "stored", "guest", "eligible"),
    ]:
        if group == "stored":
            identifier = fixture["stored_identifier"]
            scores = buckets(identifier)
        else:
            identifier, scores = examples[group]
        cases.append({"label": label, "identifier": identifier, "traits": {"role": role, "cohort": audience}, "buckets": scores})
    return cases


def edit_segment(fixture, segment, new_value, headers):
    edited_rule = copy.deepcopy(segment["rule"])
    edited_rule["conditions"][0]["value"] = new_value
    path = f"/projects/{fixture['project_id']}/segments/{segment['id']}/"
    return {
        "edit": http("PATCH", path, headers, {"rules": [edited_rule]}),
        "after": http("GET", path, headers),
    }


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    fixture = run_django("s4_seed.py")
    setup = {"server_key": fixture["server_key"], "fixture": {"probe": "S4"}}
    secrets = {value: "<redacted:local-secret>" for value in read_env().values() if value}
    secrets.update({fixture["environment_key"]: "<redacted:environment-key>",
                    fixture["admin_key"]: "<redacted:admin-key>",
                    fixture["server_key"]: "<redacted:server-key>"})
    admin = {"Authorization": f"Api-Key {fixture['admin_key']}"}
    feature = fixture["feature_name"]

    def save(name, values):
        write_capture(OUTPUT / f"{name}.json", values, secrets)

    def capture_document(name):
        doc = get_document(setup)
        save(name, {"environment_document": doc, "shape": document_shape(doc, feature)})
        return doc

    save("fixture", {
        "fixture": fixture, "api_engine": fixture["api_engine_version"],
        "local_engine": version("flagsmith-flag-engine"), "sdk": version("flagsmith"),
        "python": platform.python_version(), "rollout_percentage": ROLLOUT, "weights": WEIGHTS,
    })
    capture_document("before-experiment")
    collection = f"/environments/{fixture['environment_key']}/experiments/"
    create = http("POST", collection, admin, {
        "name": "S4 checkout assignment", "hypothesis": "Compare frozen audience and ordinary override precedence",
        "feature": fixture["feature_id"], "experiment_rollout": {
            "enabled": True, "rollout_percentage": ROLLOUT,
            "feature_state_value": {"type": "string", "value": "control"},
            "multivariate_feature_state_values": [
                {"multivariate_feature_option": option, "percentage_allocation": weight}
                for option, weight in zip(fixture["variant_ids"], WEIGHTS, strict=True)
            ],
            "audience": {"match": "all", "segment_ids": [fixture["audience"]["id"]]},
        },
    })
    save("create", create)
    experiment = require(create, 201)
    capture_document("draft-document")
    start = http("POST", f"{collection}{experiment['id']}/start/", admin, {})
    save("start", start)
    require(start, 200)

    running_doc = capture_document("running-document")
    rollout_name = f"experiment-{experiment['id']}-rollout"
    rollout = document_shape(running_doc, feature)["overrides"][rollout_name]
    rows = run_django("s1_inspect.py", action="experiment", parameters={
        "project_id": fixture["project_id"], "experiment_id": experiment["id"],
    })
    save("running-rows", rows)
    cases = rollout_cases(running_doc, rollout, fixture)
    assignments = {}

    def evaluate(label, document):
        assignments[label] = [evaluate_all(setup, case, document) for case in cases]
        save("assignments", assignments)

    evaluate("running", running_doc)

    segment_path = f"/projects/{fixture['project_id']}/segments/{rows['system_segment']['id']}/"
    system_edit = http("PATCH", segment_path, admin, {"name": "s4-system-edit"})
    save("system-edit", system_edit)
    audience_edit = edit_segment(fixture, fixture["audience"], "new-audience", admin)
    save("source-audience-edit", audience_edit)
    after_audience = capture_document("after-audience-edit")
    evaluate("after_source_audience_edit", after_audience)

    competitor_edit = edit_segment(fixture, fixture["competitor"], "contractor", admin)
    save("competitor-edit", competitor_edit)
    after_competitor = capture_document("after-competitor-edit")
    evaluate("after_competitor_edit", after_competitor)
    print(f"S4 captured experiment HTTP {create['status']}/{start['status']}, "
          f"system edit {system_edit['status']}, source edit {audience_edit['edit']['status']}, "
          f"competitor edit {competitor_edit['edit']['status']}, and {len(cases)} cases across three stages.")


if __name__ == "__main__":
    main()
