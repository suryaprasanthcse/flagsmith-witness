"""Choose concrete inputs for every reachable condition coverage cell."""

from itertools import product
import random

from orrery import grammar
from orrery.reference.tests.builders import one_condition_document
from orrery.reference.tests.parity import compare
from orrery.run_grammar import _unreachable

DOCUMENTS_PER_CELL = 60
TOKENS = (None, "a", "ab", "z", "staff", "abc123", -1, 0, 1, 2, -0.5, 0.0, 1.5, True, False)
CONSTANTS = (None, "", "a", "z", "1", "0", "-1", "1.5", "true", "false")
SPECIAL = {
    "IN": ("a,1", "[]", "[1,true]"),
    "REGEX": ("^.*$", "^1$", "^a", "^True$", r"^1\.5$", "["),
    "MODULO": ("2|0", "2|1", "2.5|1.5", "0|0"),
    "PERCENTAGE_SPLIT": ("100", "-1", "50"),
}


def bank():
    examples = {}
    for operator in grammar.OPERATORS:
        production = next(index for index, item in enumerate(grammar.PRODUCTIONS) if item[0] == operator)
        constants = (*SPECIAL.get(operator, ()), *CONSTANTS)
        for constant, token in product(constants, TOKENS):
            outcomes = []
            status, _, _ = compare(
                one_condition_document(operator, constant), "coverage", {} if token is None else {"t": token},
                observer=lambda op, kind, outcome: outcomes.append((op, kind, str(outcome).lower())),
            )
            if status == "agree":
                for cell in outcomes:
                    rows = examples.setdefault(cell, [])
                    if len(rows) < 8:
                        rows.append((production, constant, token))
    required = tuple(cell for cell in product(grammar.OPERATORS, grammar.KINDS, grammar.OUTCOMES)
                     if not _unreachable(*cell))
    missing = tuple(cell for cell in required if not examples.get(cell))
    if missing:
        raise RuntimeError(f"Coverage inputs missing for {missing}")
    return {cell: tuple(examples[cell]) for cell in required}


def plan(seed, documents):
    rng = random.Random(f"targeted-coverage-v1:{seed}")
    banked = bank()
    adversarial = [index for index in range(documents) if index % 10 >= 7]
    tasks = [picks for picks in banked.values() for _ in range(DOCUMENTS_PER_CELL)]
    if len(tasks) > len(adversarial):
        raise ValueError("Not enough adversarial documents for the coverage plan")
    rng.shuffle(adversarial)
    return {index: rng.choice(picks) for index, picks in zip(adversarial, tasks)}


def concretize(entry, constant, token):
    first = entry.document["project"]["segments"][0]["rules"][0]["conditions"][0]
    first["value"] = constant
    for row in entry.identities:
        if token is None:
            row.traits.pop("t", None)
        else:
            row.traits["t"] = token
    return entry
