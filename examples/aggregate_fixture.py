"""Create the four preregistered aggregate gate configurations."""

import json

import django

django.setup()

from api_keys.models import MasterAPIKey
from environments.models import Environment
from features.models import Feature
from features.multivariate.models import MultivariateFeatureOption, MultivariateFeatureStateValue
from rest_framework.test import APIClient


def seed():
    env = Environment.objects.get(project__name="Acme", name="Demo")
    _, key = MasterAPIKey.objects.create_key(name="Aggregate gate fixture", organisation=env.project.organisation)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Api-Key " + key, HTTP_HOST="localhost")
    shapes = []
    for kind in ("split", "EXP-3"):
        for drift in (False, True):
            name = f"aggregate_{'experiment' if kind == 'EXP-3' else 'split'}_{'drift' if drift else 'clean'}"
            feature = Feature.objects.create(
                project=env.project, name=name, type="MULTIVARIATE", initial_value="control", default_enabled=True,
            )
            weights = (70, 30) if drift else (50, 50)
            options = [
                MultivariateFeatureOption.objects.create(feature=feature, key=color, string_value=color,
                                                         default_percentage_allocation=weight)
                for color, weight in zip(("blue", "green"), weights, strict=True)
            ]
            allocations = [
                {"multivariate_feature_option": option.pk, "percentage_allocation": weight}
                for option, weight in zip(options, weights, strict=True)
            ]
            experiment = None
            if kind == "EXP-3":
                path = f"/api/v1/environments/{env.api_key}/experiments/"
                response = client.post(path, {
                    "name": name, "hypothesis": "Measure the aggregate decision rule",
                    "feature": feature.pk, "experiment_rollout": {
                        "enabled": True, "rollout_percentage": 100,
                        "feature_state_value": {"type": "string", "value": "control"},
                        "multivariate_feature_state_values": allocations,
                        "audience": {"match": "all", "segment_ids": []},
                    },
                }, format="json")
                if response.status_code != 201:
                    raise RuntimeError(f"Experiment fixture create HTTP {response.status_code}")
                experiment = response.json()["id"]
                response = client.post(f"{path}{experiment}/start/", {}, format="json")
                if response.status_code != 200:
                    raise RuntimeError(f"Experiment fixture start HTTP {response.status_code}")
            else:
                state = feature.feature_states.get(environment=env, identity=None, feature_segment=None)
                for option, weight in zip(options, weights, strict=True):
                    MultivariateFeatureStateValue.objects.update_or_create(
                        feature_state=state, multivariate_feature_option=option,
                        defaults={"percentage_allocation": weight},
                    )
            shapes.append({"feature": name, "kind": kind, "drift": drift, "experiment": experiment})
    return {"environment_id": env.pk, "fixtures": shapes}


if __name__ == "__main__":
    print(json.dumps(seed()))
