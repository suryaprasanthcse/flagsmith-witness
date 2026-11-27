"""Reproducible two-oracle confirmation for split and EXP-3 (§7.3.1)."""

from collections import Counter
from dataclasses import asdict, dataclass
from fractions import Fraction
import hashlib
import json
from time import monotonic

from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids

from compiler.environment import Flag, Result
from compiler.extended_conditions import BUCKETS
from compiler.invariants import Atom, evaluate, parse
from .confirmation import Observation, OracleFailure

POOL_SIZE = 1000
MINIMUM_MEMBERS = 100
SEARCH_LIMIT = 250_000
PREFIX = "w-aggregate-v1-"
_RESIDUES = {percentage: index for index, percentage in enumerate(BUCKETS)}


@dataclass(frozen=True)
class Pool:
    identifiers: tuple[str, ...]
    traits: dict
    feature: str
    anchor: str
    weights: dict
    tolerance: str
    within: str | None
    path: str
    experiment_id: int | None = None

    @property
    def sha256(self):
        payload = json.dumps(asdict(self), sort_keys=True, ensure_ascii=True, allow_nan=False)
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class Input:
    identifier: str
    traits: dict


@dataclass(frozen=True)
class Replay:
    pool_sha256: str
    rows: tuple[tuple[str, str | None], ...]
    reason: str | None = None

    def summary(self):
        counts = Counter(value for kind, value in self.rows if kind == "member")
        raises = [{"index": i, "exception": value} for i, (kind, value) in enumerate(self.rows) if kind == "raises"]
        return {
            "pool_sha256": self.pool_sha256, "evaluated": len(self.rows), "denominator": sum(counts.values()),
            "variant_counts": {name: count for name, count in counts.items() if name is not None},
            "no_variant": counts[None], "raises": raises, "reason": self.reason,
        }


def make_pool(environment, feature_name, traits, weights, tolerance, *, path="api", within=None, experiment=None):
    if not environment.use_identity_composite_key_for_hashing:
        raise ValueError("composite-hashing-disabled")
    feature = next(item for item in environment.features if item.name == feature_name)
    payload = feature.default if experiment is None else experiment.override.payload
    anchor = payload.hashing_key
    if not anchor:
        raise ValueError("aggregate anchor unavailable")
    expected = {str(name): str(Fraction(str(weight))) for name, weight in weights.items()}
    limit = Fraction(str(tolerance))
    if limit < 0 or any(not 0 <= Fraction(weight) <= 100 for weight in expected.values()) or not expected:
        raise ValueError("Invalid aggregate weights or tolerance")
    stored = {item.identifier for item in environment.identity_overrides}
    found = {}
    for counter in range(SEARCH_LIMIT):
        identifier = PREFIX + str(counter)
        if identifier in stored:
            continue
        percentage = get_hashed_percentage_for_object_ids((anchor, f"{environment.key}_{identifier}"))
        group = _RESIDUES[percentage] * POOL_SIZE // len(BUCKETS)
        found.setdefault(group, identifier)
        if len(found) == POOL_SIZE:
            return Pool(
                tuple(found[i] for i in range(POOL_SIZE)), dict(traits), feature_name, anchor, expected,
                str(limit), within, path, None if experiment is None else experiment.id,
            )
    raise ValueError("aggregate pool incomplete")


def _subjects(expression):
    if isinstance(expression, Atom):
        yield expression
    elif isinstance(expression, tuple):
        for part in expression[1:]:
            yield from _subjects(part)


def replay(pool, oracle, *, deadline=None):
    if len(pool.identifiers) != POOL_SIZE or len(set(pool.identifiers)) != POOL_SIZE:
        return Replay(pool.sha256, (), "aggregate pool size mismatch")
    scope = parse(pool.within)
    scoped_flags = {item.name for item in _subjects(scope) if item.subject in ("enabled", "value", "variant")}
    needs_segments = any(item.subject == "segment" for item in _subjects(scope))
    rows = []
    for identifier in pool.identifiers:
        if deadline is not None and monotonic() >= deadline:
            return Replay(pool.sha256, tuple(rows), "aggregate deadline")
        try:
            observed = oracle(Input(identifier, pool.traits))
        except (OracleFailure, OSError, ValueError):
            return Replay(pool.sha256, tuple(rows), "oracle unavailable")
        if not isinstance(observed, Observation):
            return Replay(pool.sha256, tuple(rows), "oracle observation missing")
        if observed.raises or observed.http_status == 500:
            rows.append(("raises", observed.raises or "HTTP 500"))
            continue
        if observed.flags is None or pool.feature not in observed.flags or not scoped_flags <= observed.flags.keys():
            return Replay(pool.sha256, tuple(rows), "flag observation missing")
        if needs_segments and observed.segments is None:
            return Replay(pool.sha256, tuple(rows), "segment observation missing")
        if pool.experiment_id is not None and observed.enrollments is None:
            return Replay(pool.sha256, tuple(rows), "experiment enrollment observation missing")
        if pool.experiment_id is not None:
            member = str(observed.enrollments.get(pool.feature)) == str(pool.experiment_id)
        else:
            flags = {name: Flag(name=name, **data) for name, data in observed.flags.items() if name in scoped_flags}
            member = evaluate(scope, Result(flags, observed.segments or ()), identifier, pool.traits, path=pool.path)
        if member:
            # A flag with no variant contributes to the denominator without
            # being mistaken for a variant explicitly named "control".
            rows.append(("member", observed.flags[pool.feature]["variant"]))
        else:
            rows.append(("outside", None))
    return Replay(pool.sha256, tuple(rows))


def compare(pool, first, second):
    a, b = first.summary(), second.summary()
    result = {
        "status": "UNKNOWN", "reason": None, "pool_size": POOL_SIZE, "pool_sha256": pool.sha256,
        "anchor": pool.anchor, "weights": pool.weights, "tolerance_pp": pool.tolerance,
        "oracle_a": a, "oracle_b": b, "mismatches": {},
    }
    if first.reason or second.reason or not all(
        item.pool_sha256 == pool.sha256 and len(item.rows) == POOL_SIZE for item in (first, second)
    ):
        return {**result, "reason": first.reason or second.reason or "aggregate replay incomplete"}
    for index, (left, right) in enumerate(zip(first.rows, second.rows, strict=True)):
        a_raise, b_raise = left[0] == right[0] == "raises", "HTTP 500" in (left[1], right[1])
        if left != right and not (a_raise and b_raise):
            return {**result, "status": "DIVERGENT", "reason": "pool assignments disagree",
                    "first_difference": {"index": index, "oracle_a": left, "oracle_b": right}}
    size = a["denominator"]
    if size < MINIMUM_MEMBERS:
        return {**result, "reason": "aggregate denominator below minimum"}
    for name, expected in pool.weights.items():
        delta = Fraction(a["variant_counts"].get(name, 0) * 100, size) - Fraction(expected)
        if abs(delta) > Fraction(pool.tolerance):
            result["mismatches"][name] = str(delta)
    if result["mismatches"]:
        return {**result, "status": "VIOLATED"}
    return {**result, "status": "NOT_CONFIRMED", "reason": "no out-of-tolerance pool assignment"}


def confirm_aggregate(pool, oracle_a, oracle_b, *, deadline=None):
    digest = pool.sha256
    first = replay(pool, oracle_a, deadline=deadline)
    second = (
        replay(pool, oracle_b, deadline=deadline) if oracle_b is not None
        else Replay(digest, (), "Oracle B unavailable")
    )
    return compare(pool, first, second)
