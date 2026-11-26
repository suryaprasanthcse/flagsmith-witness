"""Seeded random cases for reference-versus-engine parity.

Interim for WP04. This is not the WP05 grammar-based generator: it has no
coverage-guided scheduling. A case is one document and one identity, rebuilt
from (VERSION, seed, index).

Constants are often derived from the identity's own traits so that conditions
match and fail, and split thresholds and variant weights are often placed on or
just beside the identity's bucket.
"""

import hashlib
import math
import random
import re

from orrery.reference.hashing import percentage
from orrery.reference.values import normalize

from .builders import condition, document, identity_override, rule, segment, state, variant

VERSION = "wp04-interim-3"

OPERATORS = (
    "EQUAL", "NOT_EQUAL", "GREATER_THAN", "GREATER_THAN_INCLUSIVE", "LESS_THAN", "LESS_THAN_INCLUSIVE",
    "CONTAINS", "NOT_CONTAINS", "REGEX", "IN", "IS_SET", "IS_NOT_SET", "MODULO", "PERCENTAGE_SPLIT",
)

STRINGS = (
    "", "a", "abc", "ABC", "US", "UK", "US,UK", " US", "10", "-0", "007", "1.50", "+5", "1e5", " 5", "5 ", "10\n",
    "1_000", "٣", "true", "True", "TRUE", "false", "False", "FALSE", "0", "1", "None", "nan", "inf",
    "1.2.3", "10.2.1", "9.0.0", "1.2.3-rc.1", "1.2.3-alpha.2", "1.2.3-alpha.10", "1.2.3+build.5", "1.2", "v1.2.3",
    "01.2.3", "x@acme.com", "x@acme.com.evil.io", "X@ACME.COM", "abc\n", "é", "é", "אב",
    "\U0001f600", "\U00030000", "['a']", "[1]",
)
SCALARS = (
    0, 1, -1, 2, 3, 7, 10, 2**31, 2**53, 2**53 + 1, 2**63, 2**80 + 1, True, False, None,
    0.0, -0.0, 0.1, 1.5, 3.5, 10.0, -2.5, 1e16, 1e308, 5e-324, float("nan"), float("inf"), float("-inf"),
)
CONSTANTS = STRINGS + (
    "-1", "2", "3", "7", "7.5", " 10\n", "1_0", "0.1", "3.5", "-2.5", "9007199254740993", "1208925819614629174706177",
    "abc:semver", "1.2.3:semver", "9.0.0:semver", "1.2.3-rc.1:semver", "rc.1:semver", "build.5:semver", ":semver",
    "1.2:semver", "[", "[]", '["a","b"]', "[1,2]", "[true]", "[[1]]", "[null]", "[1.0]", "US, UK", "US,", ",", "a,,b",
)
PATTERNS = (
    "", "a", "b", "abc$", "^abc$", r".*@acme\.com", r".*@acme\.com$", r"\d+", r"^\d+\.\d+$", r"[A-Z]{2}", r"\w+",
    r"\s", "(?i)abc", "a(?=b)", r"(a)\1", "True|False", "^-", "nan", "inf", ".", r"\Aabc\Z", "e.?", "[^a]+", "1e",
)
INVALID_PATTERNS = ("[", "(", "*a", "a{2,1}", "(?P<x", "\\")
MODULO_VALUES = (
    "2|0", "2|1", "3|0", "-2|-1", "2|1.5", "2.5|0.5", "-3|1", "7|3", "1|0", "inf|1", "nan|0", "0.1|0.1",
    "a|b", "2", "|", "1|2|3", "", " 2 | 0 ",
)
SPLIT_VALUES = ("0", "100", "33.333", "50", "-1", "101", "abc", "", "nan", "inf", "1e2", " 50 ")
LONG = "9" * 4301
# (trait, constant): the first three make semver convert a part beyond the digit limit;
# the last does not, because the core versions already differ.
LONG_SEMVER = (
    (f"{LONG}.0.0", "1.0.0:semver"),
    (f"1.2.3-{LONG}", "1.2.3-1:semver"),
    ("1.2.3", f"{LONG}.0.0:semver"),
    (f"2.0.0-{LONG}", "1.0.0:semver"),
)
IDENTIFIERS = ("user-1", "alice", "007", "42", "-0", "1.50", "a,b", "é\U0001f600", "x" * 200, "", "me@x.io")
TRAIT_KEYS = ("t", "u", "plan", "a b", "é", "$.custom path")
CONTEXT_PATHS = (
    "$.identity.identifier", "$.identity.key", "$.environment.name", "$.environment.key", "$.identity.traits.t",
    "$.unknown", "$.identity.unknown", "$.environment", "$.not a path", "$.identity.identifier.deeper",
)


def _top_residue_id(segment_id, start):
    """The first integer from `start` whose first hash with the segment lands on residue 9998."""
    number = start
    while int.from_bytes(hashlib.md5(f"{segment_id},{number}".encode()).digest(), "big") % 9999 != 9998:
        number += 1
    return number


class _Case:
    def __init__(self, seed, index):
        self.rng = rng = random.Random(f"{VERSION}:{seed}:{index}")
        self.key = rng.choice(("env-key", "K1", "ser-abc", "123"))
        self.name = rng.choice(("Probe", "10", "Production", "true", "1.50"))
        self.identifier = rng.choice(IDENTIFIERS) if rng.random() < 0.6 else f"id-{rng.randrange(10**6)}"
        self.identity_key = f"{self.key}_{self.identifier}"
        self.feature_names = [f"f{n}" if rng.random() < 0.9 else f"f-{n}" for n in range(rng.randint(1, 5))]
        self.next_id = rng.randrange(1, 10**5)
        self.traits = self.make_traits()

    def new_id(self):
        self.next_id += self.rng.randint(1, 50)
        return self.next_id

    def scalar(self):
        rng = self.rng
        roll = rng.random()
        if roll < 0.6:
            return rng.choice(STRINGS)
        if roll < 0.62:
            return rng.choice((["a"], ["a", 1], [], [[1]]))
        if roll < 0.622:
            # Too large for float arithmetic; the last two exceed Python's digit limit.
            return rng.choice((10**400, "9" * 400, "9" * 4301, "-" + "0" * 4301))
        return rng.choice(SCALARS)

    def make_traits(self):
        rng = self.rng
        traits = {}
        for trait in TRAIT_KEYS:
            if rng.random() < (0.75 if trait == "t" else 0.35):
                value = self.scalar()
                if rng.random() < 0.02:
                    value = {"value": value}
                traits[trait] = value
        if rng.random() < 0.002:
            traits["t"] = {"other": 1}  # The SDK path raises KeyError.
        if rng.random() < 0.04:
            traits[rng.choice(("$.identity.identifier", "$.identity.key", "$.environment.name"))] = self.scalar()
        return traits

    def operand_for(self, prop):
        """A guess at what the engine will compare; only used to pick constants."""
        value = self.traits.get(prop)
        if isinstance(value, dict):
            value = value.get("value")
        if value is None:
            value = {
                "": self.identity_key,
                "$.identity.identifier": self.identifier,
                "$.identity.key": self.identity_key,
                "$.environment.name": self.name,
                "$.environment.key": self.key,
                "$.identity.traits.t": self.traits.get("t"),
            }.get(prop)
        if isinstance(value, dict) or (isinstance(value, str) and len(value) > 1000):
            return None
        return normalize(value)

    def derived_constant(self, operator, operand):
        rng = self.rng
        text = str(operand)
        if operator == "REGEX":
            pattern = re.escape(text[: rng.randint(0, len(text))])
            return rng.choice((pattern, f"^{pattern}$", f"{pattern}$", f".*{re.escape(text[-3:])}"))
        if operator == "IN":
            others = [str(rng.choice(CONSTANTS)), text]
            rng.shuffle(others)
            quoted = ",".join('"' + o.replace("\\", "\\\\").replace('"', '\\"') + '"' for o in others)
            return rng.choice((",".join(others), ", ".join(others), f"[{quoted}]", f"[{text}]", text))
        suffix = re.search(r"^[0-9]+\.[0-9]+\.[0-9]+[-+](.+)$", text)
        if operator == "CONTAINS" and suffix and rng.random() < 0.7:
            # A pre-release or build part: semver CONTAINS looks for whole parts.
            return f"{suffix[1]}:semver"
        if operator in ("CONTAINS", "NOT_CONTAINS"):
            start = rng.randint(0, len(text))
            return text[start : rng.randint(start, len(text))]
        if isinstance(operand, bool):
            return rng.choice(("True", "False", "true", "false", "FALSE", "0", ""))
        if isinstance(operand, (int, float)):
            near = (operand, operand + 1, operand - 1)
            return rng.choice((str(rng.choice(near)), f" {text} ", text))
        if rng.random() < 0.3:
            return f"{text}:semver"
        return rng.choice((text, text, text + "a", text[:-1], text.upper()))

    def split_value(self, segment_id, operand):
        rng = self.rng
        if operand is None or rng.random() < 0.4:
            return rng.choice(SPLIT_VALUES)
        bucket = percentage([str(segment_id), operand])
        return repr(rng.choice((bucket, math.nextafter(bucket, -1), math.nextafter(bucket, 101))))

    def modulo_value(self, operand):
        rng = self.rng
        if rng.random() < 0.02:
            return rng.choice(("0|0", "0.0|1", "-0|0"))  # ZeroDivisionError.
        if isinstance(operand, (int, float)) and rng.random() < 0.5:
            divisor = rng.choice((2, 3, 7, -2, -3, 0.5, 2.5))
            try:
                return f"{divisor}|{operand % divisor!r}"
            except OverflowError:
                pass
        return rng.choice(MODULO_VALUES)

    def make_condition(self, segment_id, readable_flags):
        rng = self.rng
        operator = rng.choice(OPERATORS)
        if operator == "PERCENTAGE_SPLIT" and rng.random() < 0.02:
            return self.make_rehash_condition(segment_id)
        if rng.random() < 0.003:
            return self.make_long_semver_condition()
        roll = rng.random()
        if readable_flags and roll < 0.5:
            field = rng.choice(("enabled", "value", "variant", "reason", "name"))
            prop = f"$.flags.{rng.choice(readable_flags)}.{field}"
            if rng.random() < 0.7:
                operator = rng.choice(("EQUAL", "NOT_EQUAL", "IS_SET", "IS_NOT_SET", "CONTAINS", "IN"))
        elif roll < 0.16:
            prop = rng.choice(CONTEXT_PATHS)
        elif roll < 0.17:
            prop = "$.flags.absent.enabled"
        elif roll < 0.25:
            prop = rng.choice(TRAIT_KEYS + ("absent",))
        else:
            prop = rng.choice(tuple(self.traits) or ("t",))
        if operator == "PERCENTAGE_SPLIT" and rng.random() < 0.4:
            prop = rng.choice(("", "$.identity.key"))
        operand = self.operand_for(prop)

        if prop.startswith("$.flags."):
            value = rng.choice(("true", "false", "True", "False", "control", "targeted", "v1", "STATIC", "f0", "10"))
            if prop.endswith(".reason") and rng.random() < 0.5:
                value = rng.choice(("DEFAULT", "STATIC", "TARGETING_MATCH", "SPLIT; weight=100.0"))
        elif operator == "PERCENTAGE_SPLIT":
            value = self.split_value(segment_id, operand)
        elif operator == "MODULO":
            value = self.modulo_value(operand)
        elif operator == "REGEX" and rng.random() < 0.02:
            value = rng.choice(INVALID_PATTERNS)
        elif operand is not None and len(str(operand)) < 300 and rng.random() < 0.65:
            value = self.derived_constant(operator, operand)
        else:
            value = rng.choice(PATTERNS if operator == "REGEX" else CONSTANTS)
        if rng.random() < 0.003:
            value = None  # The SDK mapping passes a null value through.
        return condition(operator, value, prop)

    def make_rehash_condition(self, segment_id):
        """A split whose source forces the second hash, with the threshold on its bucket."""
        prop = f"top-{segment_id}"
        if prop not in self.traits:
            self.traits[prop] = _top_residue_id(segment_id, self.rng.randrange(10**6))
        return condition("PERCENTAGE_SPLIT", self.split_value(segment_id, self.traits[prop]), prop)

    def make_long_semver_condition(self):
        prop = f"long-{self.new_id()}"
        self.traits[prop], constant = self.rng.choice(LONG_SEMVER)
        operator = self.rng.choice(("EQUAL", "NOT_EQUAL", "GREATER_THAN", "LESS_THAN", "CONTAINS"))
        return condition(operator, constant, prop)

    def make_rule(self, segment_id, readable_flags, depth):
        rng = self.rng
        conditions = [
            self.make_condition(segment_id, readable_flags) for _ in range(rng.choice((0, 1, 1, 1, 2, 2, 3, 4)))
        ]
        children = []
        if depth < 3 and rng.random() < 0.3:
            children = [self.make_rule(segment_id, readable_flags, depth + 1) for _ in range(rng.randint(1, 3))]
        return rule(*conditions, type=rng.choice(("ALL", "ALL", "ANY", "NONE")), rules=children)

    def make_value(self):
        return self.rng.choice(("control", "targeted", "10", "007", "true", "", 0, 10, 1.5, True, False, None))

    def make_variants(self, hashing_id):
        rng = self.rng
        if rng.random() >= 0.35:
            return []
        weights = [rng.choice((0.0, 10.0, 33.333, 50.0, 60.0, 100.0)) for _ in range(rng.randint(1, 4))]
        row_ids = rng.sample(range(1, 1000), len(weights))
        bucket = percentage([str(hashing_id), self.identity_key])
        if rng.random() < 0.4:
            # Put the end or the start of one variant on, or just beside, the bucket.
            edge = rng.choice((bucket, math.nextafter(bucket, -1), math.nextafter(bucket, 101)))
            first = min(range(len(weights)), key=row_ids.__getitem__)
            weights[first] = edge
        variants = []
        for row_id, weight in zip(row_ids, weights, strict=True):
            key = None if rng.random() < 0.05 else f"v{row_id % 3}"
            entry = variant(row_id, key, self.make_value(), weight)
            if rng.random() < 0.1:
                del entry["id"]  # Priority then comes from the UUID.
            variants.append(entry)
        return variants

    def make_state(self, feature, priority=None):
        django_id = self.new_id()
        result = state(
            self.feature_names.index(feature) + 1,
            feature,
            django_id,
            enabled=self.rng.random() < 0.6,
            value=self.make_value(),
            priority=priority,
            variants=self.make_variants(django_id),
        )
        if self.rng.random() < 0.05:
            result["django_id"] = None  # The hashing key then comes from the UUID.
        return result

    def make_segment(self, segment_id):
        rng = self.rng
        names = self.feature_names
        readable, targets = [], names
        # A segment that reads flags only overrides later features, so no cycle can form.
        if len(names) > 1 and rng.random() < 0.2:
            split = rng.randint(1, len(names) - 1)
            readable, targets = names[:split], names[split:]
        rules = [self.make_rule(segment_id, readable, 1) for _ in range(rng.choice((0, 1, 1, 1, 1, 2, 2, 3)))]
        overrides = [
            self.make_state(rng.choice(targets), priority=rng.choice((None, -1, 0, 0, 0, 1, 1, 2, 5)))
            for _ in range(rng.choice((0, 1, 1, 2, 3)))
        ]
        return segment(segment_id, rules, overrides)

    def build(self):
        rng = self.rng
        features = [self.make_state(name) for name in self.feature_names]
        segment_ids = rng.sample(range(1, 10**4), rng.choice((0, 1, 2, 2, 3, 3, 4, 5, 6)))
        segments = [self.make_segment(segment_id) for segment_id in segment_ids]
        identity_overrides = []
        if rng.random() < 0.25:
            for identifier in rng.sample((self.identifier, self.identifier + "x", "someone-else"), rng.randint(1, 3)):
                chosen = rng.sample(self.feature_names, rng.randint(0, len(self.feature_names)))
                states = [self.make_state(name) for name in chosen]
                for entry in states:
                    entry["multivariate_feature_state_values"] = []
                identity_overrides.append(identity_override(identifier, states))
        return {
            "document": document(features, segments, identity_overrides, key=self.key, name=self.name),
            "identifier": self.identifier,
            "traits": self.traits,
        }


def generate(seed, index):
    return _Case(seed, index).build()
