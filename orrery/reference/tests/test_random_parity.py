"""A short seeded parity run. run_parity.py does the full one."""

from . import generator
from .parity import compare

SEED = 20261126


def test_cases_are_rebuilt_from_seed_and_index():
    first, again, other = generator.generate(SEED, 7), generator.generate(SEED, 7), generator.generate(SEED, 8)
    assert repr(first) == repr(again)
    assert repr(first) != repr(other)


def test_random_cases():
    disagreements = []
    for index in range(1000):
        case = generator.generate(SEED, index)
        if compare(case["document"], case["identifier"], case["traits"])[0] == "disagree":
            disagreements.append(index)
    assert disagreements == []
