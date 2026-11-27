"""Extract and concretize a solver model for the Orrery's confirmation step."""

import json
import math
import struct
from dataclasses import asdict, dataclass
from fractions import Fraction
from itertools import chain

from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids
import z3

from compiler.extended_conditions import BUCKETS
from compiler.operands import Kind, normalize, string_term

DEFAULT_BUDGET = 2_000_000
_RESIDUES = {bucket: index for index, bucket in enumerate(BUCKETS)}
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_BOUND_OPS = frozenset((z3.Z3_OP_EQ, z3.Z3_OP_LE, z3.Z3_OP_GE, z3.Z3_OP_LT, z3.Z3_OP_GT))


@dataclass(frozen=True)
class HashSite:
    seed: str
    intervals: tuple[tuple[int, int], ...]
    trait: str | None = None

    def __post_init__(self):
        previous = -1
        for low, high in self.intervals:
            if not previous < low <= high < len(BUCKETS):
                raise ValueError("Residue intervals must be ordered, disjoint and on the bucket grid")
            previous = high

    @property
    def size(self):
        return sum(high - low + 1 for low, high in self.intervals)

    def accepts(self, number):
        return any(low <= number <= high for low, high in self.intervals)


@dataclass(frozen=True)
class ModelInputs:
    traits: dict[str, tuple[Kind, object]]
    sites: tuple[HashSite, ...]
    preferred_identifier: str | None


@dataclass(frozen=True)
class Witness:
    identifier: str
    traits: dict
    path: str
    residues: tuple[tuple[str, str | None, int], ...]
    expected: object
    trials: int
    estimated_trials: str

    @property
    def label(self):
        if any(key.startswith("$.") for key in self.traits):
            return "via context-path trait (F3)"
        return None


@dataclass(frozen=True)
class Concretization:
    witness: Witness | None
    trials: int
    reason: str | None = None


def _base36(number):
    digits = []
    while number:
        number, digit = divmod(number, len(_DIGITS))
        digits.append(_DIGITS[digit])
    return "".join(reversed(digits)) or "0"


def _model_string(model, value):
    text = model.eval(value, model_completion=True)
    length = model.eval(z3.Length(text)).as_long()
    return "".join(
        chr(model.eval(z3.StrToCode(z3.SubString(text, index, 1))).as_long())
        for index in range(length)
    )


def _float_value(model, variable):
    value = model.eval(variable, model_completion=True)
    if value.isNaN() or value.isInf():
        raise ValueError("Non-finite float cannot be rendered as JSON")
    bits = z3.simplify(z3.fpToIEEEBV(value)).as_long()
    return struct.unpack(">d", bits.to_bytes(8, "big"))[0]


def _typed(model, operand):
    kind = Kind(model.eval(operand.tag, model_completion=True).as_long())
    if kind == Kind.STRING:
        return kind, _model_string(model, operand.string)
    if kind == Kind.INTEGER:
        return kind, model.eval(operand.integer, model_completion=True).as_long()
    if kind == Kind.FLOAT:
        return kind, _float_value(model, operand.floating)
    if kind == Kind.BOOL:
        return kind, z3.is_true(model.eval(operand.boolean, model_completion=True))
    return kind, None


def render_traits(typed, path):
    """Return JSON scalars that round-trip to the declared operand values."""
    rendered = {}
    for key, (kind, value) in typed.items():
        if kind == Kind.MISSING:
            continue
        if kind == Kind.FLOAT and not math.isfinite(value):
            raise ValueError("Non-finite float cannot be rendered as JSON")
        encoded = json.loads(json.dumps(value, ensure_ascii=True, allow_nan=False))
        actual_kind, actual = normalize(encoded, path)
        if actual_kind != kind or actual != value:
            raise ValueError("Trait value changes kind or value on the evaluation path")
        if kind == Kind.FLOAT and struct.pack(">d", value) != struct.pack(">d", actual):
            raise ValueError("Float representation changes its bits")
        rendered[key] = encoded
    return rendered


def _switch_points(formula, site):
    edges = {0, len(BUCKETS)}
    seen = set()
    pending = [formula]
    while pending:
        node = pending.pop()
        if node.get_id() in seen:
            continue
        seen.add(node.get_id())
        children = node.children()
        if not any(z3.eq(child, site) for child in children):
            pending.extend(children)
            continue
        others = [child for child in children if not z3.eq(child, site)]
        if len(others) == 1 and z3.is_int_value(others[0]) and node.decl().kind() in _BOUND_OPS:
            boundary = others[0].as_long()
            edges.update(value for value in (boundary, boundary + 1) if 0 < value < len(BUCKETS))
        else:
            return range(len(BUCKETS) + 1)
    return sorted(edges)


def generalize_residues(formula, site, model):
    """Keep all buckets that satisfy the formula with the other model choices fixed."""
    edges = _switch_points(formula, site)
    intervals = []
    for low, end in zip(edges, edges[1:]):
        at_low = z3.substitute(formula, (site, z3.IntVal(low)))
        if z3.is_true(model.eval(at_low, model_completion=True)):
            if intervals and intervals[-1][1] + 1 == low:
                intervals[-1] = (intervals[-1][0], end - 1)
            else:
                intervals.append((low, end - 1))
    return tuple(intervals)


def _mentions(formula, variable):
    seen = set()
    pending = [formula]
    while pending:
        node = pending.pop()
        if z3.eq(node, variable):
            return True
        if node.get_id() not in seen:
            seen.add(node.get_id())
            pending.extend(node.children())
    return False


def extract(theory, formula, model):
    traits = {key: _typed(model, operand) for key, operand in theory.symbols.traits.items()}
    sites = tuple(
        HashSite(seed, generalize_residues(formula, site, model))
        for seed, site in theory.symbols.hash_sites.items()
        if _mentions(formula, site)
    )
    variable = theory.symbols.identifier
    identifier = _model_string(model, variable) if _mentions(formula, variable) else None
    return ModelInputs(traits, sites, identifier)


def _residue(site, identity_key, traits, path):
    if site.trait is None:
        subject = identity_key
    else:
        kind, subject = normalize(traits.get(site.trait), path)
        if kind == Kind.MISSING:
            return None
    return _RESIDUES[get_hashed_percentage_for_object_ids((site.seed, subject))]


def synthesize(
    environment_key, inputs, *, path="sdk", budget=DEFAULT_BUDGET, prefix="w-",
    identity_candidates=(), trait_models=(), accept=None, expected=None,
    composite=True,
):
    if not composite:
        return Concretization(None, 0, "composite-hashing-disabled")
    if budget < 1 or path not in ("api", "sdk"):
        raise ValueError("Witness path or budget is invalid")
    estimate = Fraction(1)
    for site in inputs.sites:
        if not site.size:
            return Concretization(None, 0, "concretization")
        if site.trait is None:
            estimate *= Fraction(len(BUCKETS), site.size)
    if estimate > budget:
        return Concretization(None, 0, "concretization")

    tries = 0
    candidates = iter(identity_candidates)
    for typed in chain((inputs.traits,), trait_models):
        try:
            traits = render_traits(typed, path)
            if any(
                site.trait is not None and (
                    (number := _residue(site, "", traits, path)) is None or not site.accepts(number)
                ) for site in inputs.sites
            ):
                tries += 1
                if tries >= budget:
                    break
                continue
        except (ValueError, UnicodeError):
            tries += 1
            if tries >= budget:
                break
            continue
        seen = set()
        preferred = (inputs.preferred_identifier,) if inputs.preferred_identifier is not None else ()
        generated = (prefix + _base36(i) for i in range(budget))
        for identifier in chain(preferred, candidates, generated):
            if identifier in seen:
                continue
            seen.add(identifier)
            tries += 1
            identity_key = f"{environment_key}_{identifier}"
            try:
                numbers = tuple(_residue(site, identity_key, traits, path) for site in inputs.sites)
            except UnicodeError:
                numbers = (None,) * len(inputs.sites)
            if all(number is not None and site.accepts(number) for site, number in zip(inputs.sites, numbers)):
                if accept is None or accept(identifier, traits):
                    observed = expected(identifier, traits) if expected is not None else None
                    found = tuple((site.seed, site.trait, number) for site, number in zip(inputs.sites, numbers))
                    return Concretization(
                        Witness(identifier, traits, path, found, observed, tries, str(estimate)), tries,
                    )
            if tries >= budget:
                break
        if tries >= budget:
            break
    return Concretization(None, tries, "concretization")


def from_model(theory, formula, model, *, accept=None, budget=DEFAULT_BUDGET):
    """Concretize an environmental query model, keeping its identifier constraints."""
    try:
        inputs = extract(theory, formula, model)
    except (ValueError, z3.Z3Exception):
        return Concretization(None, 0, "concretization")

    def identifiers():
        if inputs.preferred_identifier is None:
            return
        identifier = theory.symbols.identifier
        solver = z3.Solver()
        solver.set(timeout=1000)
        solver.add(formula, *theory.constraints, identifier != string_term(inputs.preferred_identifier))
        for name, typed in inputs.traits.items():
            solver.add(*(key == value for key, value in theory.symbols.traits[name].bind(*typed)))
        while solver.check() == z3.sat:
            candidate = _model_string(solver.model(), identifier)
            solver.add(identifier != string_term(candidate))
            yield candidate

    def accepts(identifier, traits):
        if accept is not None and not accept(identifier, traits):
            return False
        solver = z3.Solver()
        solver.set(timeout=1000)
        solver.add(formula, *theory.constraints, theory.symbols.identifier == string_term(identifier))
        for name, operand in theory.symbols.traits.items():
            solver.add(*(key == value for key, value in operand.bind(*normalize(traits.get(name), theory.compiled.path))))
        for seed, bucket in theory.symbols.hash_sites.items():
            number = _residue(HashSite(seed, ((0, len(BUCKETS) - 1),)), f"{theory.compiled.environment.key}_{identifier}",
                              traits, theory.compiled.path)
            solver.add(bucket == number)
        return solver.check() == z3.sat

    return synthesize(
        theory.compiled.environment.key, inputs, path=theory.compiled.path,
        budget=budget, identity_candidates=identifiers(), accept=accepts,
        composite=theory.compiled.environment.use_identity_composite_key_for_hashing,
        expected=lambda identifier, traits: asdict(theory.compiled.evaluate(identifier, traits)),
    )
