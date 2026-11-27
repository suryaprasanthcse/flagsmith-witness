from copy import deepcopy
import json
from pathlib import Path

import pytest

from compiler.environment import compile_environment
from compiler.invariants import evaluate, parse
from compiler.queries import check, diff, experiment_checks, mine
from orrery.reference.tests.builders import document, one_condition_document, state, variant


def test_invariant_dsl_is_independent_of_condition_truth_tables():
    result = compile_environment(document([state(1, "1flag", 9, value=1)])).evaluate("named-user")
    assert evaluate(parse('value(1flag) == 1 and identifier startswith "named-"'), result, "named-user", {})
    assert not evaluate(parse("value(1flag) == 1.0"), result, "named-user", {})
    assert not evaluate(parse('trait(t) matches "pre"'), result, "named-user", {"t": "prefix"})
    assert evaluate(parse("trait(t) > 9007199254740992.0"), result, "named-user", {"t": 9007199254740993})
    assert evaluate(parse('trait(t) semver >= "1.2.3-rc.1"'), result, "named-user", {"t": "1.2.3"})
    assert not evaluate(parse('trait(t) != "staff"'), result, "named-user", {})
    with pytest.raises(ValueError):
        parse('enabled("f") and')


def test_candidate_has_concrete_witness_and_raises_is_a_lint_for_never():
    theory = compile_environment(one_condition_document("REGEX", "[", "role")).theory
    always = check(theory, {"kind": "always", "expr": "true"})
    assert always.status == "CANDIDATE"
    assert always.raises == "error"
    never = check(theory, {"kind": "never", "expr": "enabled(f)"})
    assert never.status == "PROVED"
    assert never.lints[0]["exception"] == "error"
    assert never.lints[0]["witness"].traits


def test_weight_query_checks_rational_bucket_measure():
    theory = compile_environment(document([state(1, "f", 101, variants=[variant(1, "blue", "B", 50.0)])])).theory
    def split(weights):
        return check(theory, {"kind": "split", "split": {"feature": "f", "weights": weights, "tolerance": 0}})
    assert split({"blue": 50, "control": 50}).status == "PROVED"
    mismatch = split({"blue": 49})
    assert mismatch.status == "CANDIDATE"
    assert mismatch.details["weights"] == {"blue": "50", "control": "50"}


def test_diff_compares_typed_transition_and_produces_witness():
    before = document([state(1, "f", 101, enabled=False, value=1)])
    after = deepcopy(before)
    after["feature_states"][0]["feature_state_value"] = 1.0
    changed = diff(before, after)
    assert changed.status == "CANDIDATE"
    assert changed.details[0]["features"] == ["f"]
    assert changed.details[0]["witness"]
    assert diff(before, before).status == "PROVED"


def test_mine_creates_only_proved_invariants():
    doc = document([state(1, "f", 101, variants=[variant(1, "a", "A", 100.0)])])
    theory = compile_environment(doc).theory
    mined = mine(theory)
    assert mined
    assert all(check(theory, item).status == "PROVED" for item in mined)


def test_s4_experiment_checks_read_materialized_rollout_and_identity_override():
    capture = Path(__file__).resolve().parents[2] / "reports/s4/running-document.json"
    document = json.loads(capture.read_bytes())["environment_document"]
    theory = compile_environment(document).theory
    annotation, = theory.compiled.environment.experiments
    outcomes = experiment_checks(theory, annotation, trusted=True, timeout=3)
    assert outcomes["EXP-1"].status == "CANDIDATE"
    assert outcomes["EXP-2"].status == "CANDIDATE"
    assert outcomes["EXP-3"].status == "PROVED"
    assert outcomes["EXP-4"][0]["identifier"] == "s4-stored-override"
    assert outcomes["EXP-6"] is None
