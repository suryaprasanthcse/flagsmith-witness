from dataclasses import asdict
import json

from compiler.canonical import canonical_hash
from orrery import grammar
from orrery.run_grammar import run


def test_seed_and_index_reproduce_case_and_identity_order():
    first = grammar.generate(20261127, 7)
    second = grammar.generate(20261127, 7)
    assert json.dumps(asdict(first), sort_keys=True) == json.dumps(asdict(second), sort_keys=True)
    assert len(first.identities) == grammar.DEFAULT_IDENTITIES
    assert canonical_hash(first.document) == canonical_hash(second.document)
    assert canonical_hash(first.document) != canonical_hash(grammar.generate(20261128, 7).document)


def test_targeted_cases_hit_both_boundaries_and_rehash():
    found = grammar.verified_targets(grammar.generate(20261127, 0))
    assert sorted(found) == [
        "rehash", "split-after", "split-at", "variant-first-outside", "variant-last-inside",
    ]


def test_coverage_run_replays_feedback_exactly():
    first = run(20261127, 25, 6)
    second = run(20261127, 25, 6)
    assert first["mode_documents"] == {"realistic": 19, "adversarial": 6}
    assert first["corpus_sha256"] == second["corpus_sha256"]
    assert first["cells"] == second["cells"]
    assert first["disagree"] == 0
