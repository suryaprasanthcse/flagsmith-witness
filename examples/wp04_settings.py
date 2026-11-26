"""Set the probe environment's client-trait switch, and read an identity's stored traits."""

import json

import django

django.setup()

from environments.identities.models import Identity
from environments.models import Environment

environment = Environment.objects.get(pk=environment_id, project_id=project_id)
if allow_client_traits is not None:
    environment.allow_client_traits = allow_client_traits
    environment.save()
stored = {}
for identifier in identifiers:
    identity = Identity.objects.filter(environment=environment, identifier=identifier).first()
    stored[identifier] = None if identity is None else {
        trait.trait_key: trait.trait_value for trait in identity.identity_traits.all()
    }
print(json.dumps({"allow_client_traits": environment.allow_client_traits, "stored_traits": stored}))
