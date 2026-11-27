"""Local mode evaluation and transaction-local confirmation."""

import json
from time import monotonic

from django.utils import timezone

from environments.identities.models import Identity
from environments.identities.traits.models import Trait
from environments.models import Environment
from evaluation.services import evaluate_identity
from evaluation.mappers import map_environment_to_evaluation_context, map_identity_to_identity_context
from experimentation.feature_state_metadata import get_feature_state_metadata_builder
from flag_engine.engine import get_evaluation_result

MODES = frozenset(("off", "advisory", "enforcing"))


def evaluate(environment, identifier, values):
    identity = Identity(environment=environment, identifier=identifier, created_date=timezone.now())
    traits = [
        Trait(identity=identity, trait_key=key, **Trait.generate_trait_value_data(value))
        for key, value in values.items()
    ]
    return evaluate_identity(identity, traits=traits).result["flags"]


def mode_for(environment):
    control = Environment.objects.filter(
        project__name="witness-control", project__organisation_id=environment.project.organisation_id,
    ).order_by("pk").first()
    if control is None:
        return "advisory"
    flags = evaluate(control, environment.api_key, {
        "project": environment.project.name, "environment": environment.name,
    })
    mode = flags.get("witness_mode", {}).get("value")
    return mode if isinstance(mode, str) and mode in MODES else "advisory"


def project_flags(flags, names):
    return {
        name: {
            "enabled": flags[name]["enabled"], "value": flags[name]["value"],
            "variant": flags[name].get("variant"), "reason": flags[name]["reason"].split(";", 1)[0],
        }
        for name in names if name in flags
    }


def confirm(environment, witness, expected):
    if not expected or not ("flags" in expected or "raises" in expected):
        return False, {}
    try:
        flags = evaluate(environment, witness["identifier"], witness.get("traits", {}))
    except Exception as error:
        actual = {"raises": type(error).__name__}
    else:
        actual = {"flags": project_flags(flags, expected.get("flags", ()))}
    if actual == {"flags": {}}:
        return False, actual
    return json.dumps(expected, sort_keys=True) == json.dumps(actual, sort_keys=True), actual


def aggregate_observations(environment, identifiers, values, deadline):
    """Replay non-stored identities on one snapshot using the native API mapper."""
    if len(identifiers) != 1000 or len(set(identifiers)) != 1000:
        return {"observations": [], "reason": "aggregate pool size mismatch"}
    if Identity.objects.filter(environment=environment, identifier__in=identifiers).exists():
        return {"observations": [], "reason": "aggregate pool contains a stored identity"}
    if not environment.use_identity_composite_key_for_hashing:
        return {"observations": [], "reason": "composite-hashing-disabled"}
    if deadline is not None and monotonic() >= deadline:
        return {"observations": [], "reason": "aggregate deadline"}
    traits = [Trait(trait_key=key, **Trait.generate_trait_value_data(value)) for key, value in values.items()]

    def identity_context(identifier):
        identity = Identity(environment=environment, identifier=identifier, created_date=timezone.now())
        return map_identity_to_identity_context(identity, environment=environment, traits=traits)

    context = map_environment_to_evaluation_context(
        environment=environment, identity_context=identity_context(identifiers[0]),
        segments=environment.get_segments_from_cache(),
    )
    experiment_metadata = get_feature_state_metadata_builder(environment)
    records = []
    for identifier in identifiers:
        if deadline is not None and monotonic() >= deadline:
            return {"observations": records, "reason": "aggregate deadline"}
        try:
            result = get_evaluation_result({**context, "identity": identity_context(identifier)})
        except Exception as error:
            records.append({"raises": type(error).__name__})
            continue
        flags = result["flags"]
        enrollments = {}
        for name, flag in flags.items():
            state = (flag.get("metadata") or {}).get("feature_state")
            experiment = ((experiment_metadata(state) or {}).get("experiment") or {}) if state else {}
            if experiment.get("in_experiment") and experiment.get("id") is not None:
                enrollments[name] = experiment["id"]
        records.append({
            "flags": project_flags(flags, flags), "segments": [item["name"] for item in result["segments"]],
            "enrollments": enrollments,
        })
    return {"observations": records, "reason": None}
