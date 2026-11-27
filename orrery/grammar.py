"""Deterministic environment-document grammar for the Orrery."""

import hashlib
import random
from dataclasses import dataclass
from functools import lru_cache

from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids

from orrery.reference.tests.builders import condition, document, identity_override, rule, segment, state, variant

VERSION = "wp05-grammar-1"
DEFAULT_IDENTITIES = 20
GRID = tuple((n / 9998) * 100 for n in range(9998))
KINDS = ("str", "int", "float", "bool", "missing")
OUTCOMES = ("true", "false", "error")
OPERATORS = (
    "EQUAL", "NOT_EQUAL", "GREATER_THAN", "GREATER_THAN_INCLUSIVE", "LESS_THAN", "LESS_THAN_INCLUSIVE",
    "CONTAINS", "NOT_CONTAINS", "IN", "IS_SET", "IS_NOT_SET", "REGEX", "MODULO", "PERCENTAGE_SPLIT",
)

# A production specifies an operator, configuration constant, and candidate operands.
PRODUCTIONS = (
    ("EQUAL", "true", (True, False, "true", "FALSE")),
    ("EQUAL", "1", (1, 1.0, True, "007", None)),
    ("NOT_EQUAL", "7.5", (7, 7.5, 8.0, "7.50", None)),
    ("GREATER_THAN", "9007199254740992", (2**53, 2**53 + 1, -1, 0.0)),
    ("GREATER_THAN_INCLUSIVE", "1.0", (1, 1.0, -0.0, True, " 5")),
    ("LESS_THAN", "1.2.3:semver", ("1.2.3-rc.1", "1.2.3", "10.2.1", "01.2.3")),
    ("LESS_THAN_INCLUSIVE", "False", (False, True, 0, "FALSE", "-0")),
    ("CONTAINS", "rc.1:semver", ("1.2.3-rc.1", "1.2.3+build.5", "1.2", True)),
    ("CONTAINS", "é", ("é", "éabc", "אב", "\U00030000", 0.0)),
    ("NOT_CONTAINS", "@acme.com", ("x@acme.com.evil.io", "X@ACME.COM", "🙂", None)),
    ("IN", "US, UK,", ("US", "UK", " UK", "", None)),
    ("IN", "[1,true,[1],null]", ("[1]", "True", 1, 1.0, True, ["a"])),
    ("IN", "[", ("[", "[1", None)),
    ("IN", None, ("a", 1, 1.0, True, None)),
    ("IS_SET", "", (None, "", "007", {"value": False}, {"other": 0})),
    ("IS_NOT_SET", "", (None, "", "1e5", {"value": None}, [])),
    ("REGEX", r"^\w+\d?$", ("abc\n", "٣", "אב", "\U00030000", -1, "x.y")),
    ("REGEX", r"(a)\1", ("aa", "ba", "ab", False)),
    ("REGEX", "[", ("a", 0, 0.0, True, None)),
    ("MODULO", "2.5|0.5", (3, 3.0, 1e308, -0.0, "1.50", True)),
    ("MODULO", "-3|-1", (2, -1, 2**31, 2**63, -1.0, False)),
    ("MODULO", "0|0", (1, True, 1.0, 5e-324, "a", None)),
    ("MODULO", "a|b", (1, None, "3", "a", 1e16)),
    ("PERCENTAGE_SPLIT", "50", ("a", "007", "x\ny", 3, 3.5, True, None)),
    ("PERCENTAGE_SPLIT", None, ("a", 1, False, 0.0, None)),
    ("PERCENTAGE_SPLIT", "33.333", ("1.50", 1.5, "1_000", "a,b", "", None)),
    ("NOT_EQUAL", "9" * 4301, (7, False, 0.0, "a")),
    ("IS_SET", "", ("9" * 4301, None, False, 1)),
    ("REGEX", r"^(True|0\.0|nan|inf)$", (True, False, 0.0, -0.0, float("nan"), float("inf"))),
    ("MODULO", "2|0", (0, 1, False, True, 0.0, 1.0)),
    ("NOT_EQUAL", "a", ("a", "b", None)),
    ("PERCENTAGE_SPLIT", "100", (True, False, None, 1, 1.0, "member")),
) + tuple(
    (op, constant, (None, "a", " 5", -1, 0, 1, -1.0, 0.0, 1.0, True, False))
    for op in OPERATORS[:6]
    for constant in ("0", "False")
)
_REALISTIC = (
    ("EQUAL", "pro", ("free", "pro", "enterprise"), "plan"),
    ("IN", "IN,US,DE", ("IN", "US", "GB", "DE"), "country"),
    ("GREATER_THAN_INCLUSIVE", "2.14.0:semver", ("2.0.0", "2.14.0-rc.1", "2.14.0", "3.1.0"), "app_version"),
    ("REGEX", r"[^@]+@acme\.com$", ("staff@acme.com", "partner@example.com", "staff@acme.com\n"), "email"),
    ("MODULO", "8|2", (1, 2, 17, 18, "00018"), "tenant_id"),
    ("PERCENTAGE_SPLIT", "50", ("web", "mobile", "preview"), "platform"),
)
_EDGE = (
    None, False, True, -1, 0, 7, 2**53, 2**53 + 1, 2**63, 0.0, -0.0, 1e308, 5e-324,
    "007", "-0", "1.50", "+5", "1e5", " 5", "5 ", "10\n", "1_000", "٣", "FALSE",
    "é", "é", "אב", "a,b", "\U00030000", ["a"], {"value": False},
)
_IDS = ("007", "42", "1.50", "a,b", "é🙂", "x" * 200, "trial-user")


@dataclass(frozen=True)
class Identity:
    identifier: str
    traits: dict


@dataclass(frozen=True)
class Case:
    index: int
    mode: str
    document: dict
    identities: tuple[Identity, ...]
    production: int | None
    targets: tuple[tuple[str, int], ...]


def first_residue(site, identity_key):
    return int.from_bytes(hashlib.md5(f"{site},{identity_key}".encode()).digest(), "big") % 9999


@lru_cache(maxsize=128)
def _boundary_identifiers(key, site, target):
    """Find identities on both sides of one boundary and a first-round rehash."""
    residues = (target, target + 1, 9998, target - 1)
    remaining = set(residues)
    found = {}
    for counter in range(300_000):
        identifier = f"boundary-{counter}"
        residue = first_residue(site, f"{key}_{identifier}")
        if residue in remaining:
            found[residue] = identifier
            remaining.remove(residue)
            if not remaining:
                return tuple(found[n] for n in residues)
    raise RuntimeError("Could not find a generated bucket boundary")


def _variants(rng, first_id, count, total):
    if not count:
        return []
    cuts = sorted(rng.uniform(0, total) for _ in range(count - 1))
    weights = [b - a for a, b in zip([0.0, *cuts], [*cuts, float(total)])]
    return [
        variant(first_id + index, f"v{index}", value, weights[index])
        for index, value in enumerate(rng.sample([False, 5, 5.5, "variant-a", "variant-b"], count))
    ]


def _rule_tree(rng, depth):
    mode = rng.choice(("ALL", "ANY", "NONE"))
    if rng.randrange(4) == 0:
        return rule(type=mode)
    clauses = [
        condition(*rng.choice((("IS_SET", ""), ("EQUAL", "pro"), ("IN", "US, IN"))), prop=rng.choice(("plan", "noise", "a b")))
        for _ in range(rng.randint(1, 5))
    ]
    children = tuple(_rule_tree(rng, depth - 1) for _ in range(rng.randrange(5))) if depth else ()
    return rule(*clauses, type=mode, rules=children)


def generate(seed, index, *, identities=DEFAULT_IDENTITIES, production=None):
    if index < 0 or identities < 1:
        raise ValueError("Index must be nonnegative and each document needs an identity")
    rng = random.Random(f"{VERSION}:{seed}:{index}")
    realistic = index % 10 < 7
    edge_production = None
    if realistic:
        op, constant, operands, prop = rng.choice(_REALISTIC)
    else:
        edge_production = rng.randrange(len(PRODUCTIONS)) if production is None else production
        op, constant, operands = PRODUCTIONS[edge_production]
        prop = "t"
    key = "grammar-env"
    identifiers = [f"w-{index}-{i}" for i in range(identities)]
    if index % 9 == 0:
        identifiers[-1] = rng.choice(_IDS)

    features = [
        state(
            i + 1, f"f{i}", 1000 + i, enabled=bool(rng.randrange(2)),
            value=rng.choice((False, 5, 5.5, "control")),
            variants=_variants(rng, 3000 + 10 * i, rng.randrange(6), rng.choice((70, 100, 130))),
        )
        for i in range(rng.randint(1, 12))
    ]
    targets = ()
    boundaries = realistic and index % 211 == 0 and identities >= 4
    if boundaries:
        # One site's targeting threshold is inclusive while variant intervals
        # are half-open. Give both sites the same seed to cover both with one search.
        boundary = rng.choice((997, 4999, 9996))
        keys = _boundary_identifiers(key, 7, boundary)
        identifiers[:4] = keys
        targets = tuple(zip(
            ("split-at", "split-after", "rehash", "variant-last-inside"),
            (boundary, boundary + 1, 9998, boundary - 1),
        ))
        features[0] = state(1, "f0", 7, variants=[variant(200, "v0", "first", GRID[boundary])])
        op, constant, prop = "PERCENTAGE_SPLIT", repr(GRID[boundary]), ""

    segments = []
    if boundaries or not realistic or index % 8:
        override_feature = features[-1]
        target_name = override_feature["feature"]["name"]
        target_id = override_feature["feature"]["id"]
        clauses = [condition(op, constant, prop)]
        if len(features) > 1 and index % 6 == 0:
            clauses.append(condition("IS_SET", "", "$.flags.f0.enabled"))
        segments.append(segment(7, [rule(*clauses)], [
            state(target_id, target_name, 6000, priority=1, value="targeted"),
        ]))
        if boundaries:
            # Exercise the variant and split boundaries without masking the
            # default variant payload with the matching targeting override.
            segments[0]["feature_states"] = []
        for j in range(rng.randrange(10)):
            feature_index = rng.randrange(len(features))
            links_before = sum(
                state_["feature"]["id"] == feature_index + 1
                for item in segments for state_ in item["feature_states"]
            )
            overrides = (
                [state(feature_index + 1, f"f{feature_index}", 6001 + j, priority=rng.choice((None, 1, 2)))]
                if links_before < 6 and (feature_index != 0 or len(features) == 1) and not boundaries else []
            )
            segments.append(segment(20 + j, [_rule_tree(rng, rng.randrange(3))] if rng.randrange(4) else [], overrides))

    if realistic and index % 73 == 1 and len(segments) < 10 and len(features) > 1:
        rollout = [
            rule(condition("PERCENTAGE_SPLIT", "50", "$.identity.key")),
            rule(rules=[rule(condition("EQUAL", "pro", "plan"))]),
        ]
        experiment = state(1, "f0", 7_000, priority=2, variants=_variants(rng, 7_100, 2, 100))
        experiment["metadata"] = {"experiment": {"id": 1, "name": "Grammar experiment", "in_experiment": True}}
        segments.append(segment(47, rollout, [experiment], name="experiment-1-rollout"))

    rows = []
    for ordinal, identifier in enumerate(identifiers):
        selected = operands[ordinal % len(operands)] if ordinal < len(operands) or rng.randrange(2) else rng.choice(_EDGE)
        traits = {prop: selected} if prop and (selected is not None or ordinal % 2) else {}
        if ordinal % 3 == 0:
            traits["noise"] = rng.choice(_EDGE)
        if ordinal % 5 == 0:
            traits["a b"] = rng.choice(_EDGE)
        if ordinal % 13 == 0:
            traits["$.unused"] = "path-like"
        rows.append(Identity(identifier, traits))
    overrides = [
        identity_override(identifier, [state(1, "f0", 8_000 + j, value="identity")])
        for j, identifier in enumerate(rng.sample(identifiers, min(len(identifiers), rng.randrange(6))))
    ] if not boundaries else []
    return Case(index, "realistic" if realistic else "adversarial", document(features, segments, overrides, key=key),
                tuple(rows), edge_production, targets)


def verified_targets(case):
    """Count hits only after checking the actual engine hash and first residue."""
    hits = []
    for ordinal, (name, first) in enumerate(case.targets):
        identity = f"{case.document['api_key']}_{case.identities[ordinal].identifier}"
        actual_first = first_residue(7, identity)
        hashed = get_hashed_percentage_for_object_ids([7, identity])
        weight = case.document["feature_states"][0]["multivariate_feature_state_values"][0]["percentage_allocation"]
        if actual_first == first and (hashed == GRID[first] if first < 9998 else hashed < 100):
            if name == "variant-last-inside" and not (hashed < weight == GRID[first + 1]):
                continue
            hits.append(name)
            if name == "split-at" and hashed == weight:
                hits.append("variant-first-outside")
    return hits
