"""Local mode evaluation and transaction-local confirmation."""

import json

from django.utils import timezone

from environments.identities.models import Identity
from environments.identities.traits.models import Trait
from environments.models import Environment
from evaluation.services import evaluate_identity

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
