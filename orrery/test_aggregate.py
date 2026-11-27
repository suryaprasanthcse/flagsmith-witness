from dataclasses import replace

from compiler.ir import load_environment
from orrery.aggregate import MINIMUM_MEMBERS, POOL_SIZE, compare, make_pool, replay
from orrery.confirmation import Observation, local_oracle
from orrery.reference.tests.builders import document, state, variant


def fixture(weight=50):
    doc = document([state(1, "f", 7, variants=[variant(1, "blue", "B", weight), variant(2, "green", "G", 100 - weight)])])
    pool = make_pool(load_environment(doc), "f", {}, {"blue": 50, "green": 50}, 0.5)
    return doc, pool


def test_fixed_clean_pool_is_not_confirmed():
    doc, pool = fixture()
    assert pool == fixture()[1]
    assert len(set(pool.identifiers)) == POOL_SIZE
    observation = replay(pool, local_oracle(doc))
    result = compare(pool, observation, observation)
    assert result["status"] == "NOT_CONFIRMED"
    assert result["oracle_a"]["variant_counts"] == {"blue": 500, "green": 500}


def test_exact_frozen_tolerance_and_no_variant_alias():
    doc, pool = fixture(60)
    trial = replay(pool, local_oracle(doc))
    assert compare(pool, trial, trial)["status"] == "VIOLATED"
    boundary = replace(pool, tolerance="10")
    same = replace(trial, pool_sha256=boundary.sha256)
    assert compare(boundary, same, same)["status"] == "NOT_CONFIRMED"
    missing = replay(pool, lambda _: Observation({"f": {"variant": None}}))
    assert missing.summary()["no_variant"] == POOL_SIZE
    assert missing.summary()["variant_counts"] == {}


def test_different_membership_and_incomplete_replay_do_not_confirm():
    doc, pool = fixture(60)
    first = replay(pool, local_oracle(doc))
    second = replace(first, rows=(("outside", None), *first.rows[1:]))
    assert compare(pool, first, second)["status"] == "DIVERGENT"
    assert compare(pool, first, replace(first, rows=first.rows[:-1]))["status"] == "UNKNOWN"


def test_exp_denominator_only_counts_the_matching_experiment():
    _, pool = fixture()
    pool = replace(pool, experiment_id=7)
    enrolled = set(pool.identifiers[:MINIMUM_MEMBERS])
    observed = replay(pool, lambda item: Observation(
        {"f": {"variant": "blue"}}, enrollments={"f": 7 if item.identifier in enrolled else 8},
    ))
    assert observed.summary()["denominator"] == MINIMUM_MEMBERS
    assert compare(pool, observed, observed)["status"] == "VIOLATED"
    missing = replay(pool, lambda _: Observation({"f": {"variant": "blue"}}))
    assert compare(pool, observed, missing)["status"] == "UNKNOWN"
