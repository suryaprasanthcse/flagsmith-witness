import json
from pathlib import Path

from compiler.canonical import canonicalize
from compiler.ir import Dependency, load_environment
from orrery.reference.tests.builders import condition, document, identity_override, rule, segment, state, variant


def test_ordered_records_preserve_sdk_shapes_and_settings():
    first = variant(9, "green", True, 35.0)
    second = variant(2, "blue", 1.0, 35.0)
    del second["id"]
    features = [state(1, "f", 101, value=1, variants=[first, second])]
    segments = [
        segment(17, [rule(condition("EQUAL", None, "$.flags.base-flag.enabled"))], [state(1, "f", 102, priority=2)]),
        segment(5, [rule()], [state(1, "f", 103, priority=2)]),
        segment(8, [rule()], [state(1, "f", 104)]),
    ]
    source = document(features, segments, [identity_override("007", [state(1, "f", 105)])])
    source["use_identity_composite_key_for_hashing"] = False
    source["use_identity_overrides_in_local_eval"] = False
    env = load_environment(canonicalize(source))
    assert not env.use_identity_composite_key_for_hashing
    assert not env.identity_overrides_in_local_eval
    assert env.dependencies == (Dependency("f", "base-flag"),)
    assert [candidate.key for candidate in env.segments] == ["17", "5", "8"]
    assert env.segments[0].rules[0].conditions[0].value is None
    feature, = env.features
    assert (feature.id, feature.name, feature.type) == (1, "f", "MULTIVARIATE")
    assert type(feature.default.value) is int
    assert [item.key for item in feature.default.variants] == ["green", "blue"]
    assert feature.default.variants[0].priority == 9
    assert feature.default.variants[1].priority > 9
    assert type(feature.default.variants[1].value) is float
    assert [(item.segment, item.position, item.priority) for item in feature.overrides] == [
        ("17", 0, 2), ("5", 1, 2), ("8", 2, None),
    ]
    assert feature.overrides[0].payload.hashing_key == "102"
    assert env.identity_overrides[0].identifier == "007"
    assert env.identity_overrides[0].features["f"].hashing_key == "105"


def test_experiment_annotation_uses_materialized_audience_from_s4():
    path = Path(__file__).resolve().parents[2] / "reports/s4/running-document.json"
    doc = json.loads(path.read_bytes())["environment_document"]
    env = load_environment(doc)
    experiment, = env.experiments
    assert experiment.id == 1
    assert experiment.feature == "checkout_cta_s4"
    assert experiment.rollout_percentage == "60.0"
    rollout = next(item for item in env.segments if item.key == experiment.rollout_segment)
    assert rollout.is_system_segment
    assert rollout.managed_by == "experiment"
    assert experiment.frozen_audience == rollout.rules[1:]
    assert experiment.frozen_audience[0].rules[0].conditions[0].value == "eligible"
