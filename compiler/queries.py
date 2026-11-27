"""Solver queries, finite bucket measures, transitions and experiment checks."""

from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import combinations, product
import json
from time import monotonic

import z3

from orrery.synthesis import _mentions, _switch_points, extract, from_model, render_traits

from .environment import compile_environment
from .environment_theory import EnvironmentTheory, Symbols
from .invariants import encode, parse
from .operands import Kind, string_term


@dataclass(frozen=True)
class Finding:
    status: str
    reason: str | None = None
    witness: object = None
    raises: str | None = None
    lints: tuple = ()
    trusted_traits: bool = False
    details: object = None


def _solver(timeout):
    solver = z3.Solver()
    solver.set(timeout=max(1, round(timeout * 1000)), random_seed=0)
    return solver


def _cases(theory, trusted):
    clean = z3.And(*(
        slot.tag == Kind.MISSING for name, slot in theory.symbols.traits.items() if name.startswith("$.")
    ))
    return (clean,) if trusted or z3.is_true(z3.simplify(clean)) else (clean, z3.BoolVal(True))


def _reason(theory, model):
    value = model.eval(theory.issue, model_completion=True)
    return value.as_string().partition("/")[2] if z3.is_string_value(value) else "abstraction"


def _solve(theory, predicate, trusted, timeout, *, concretize=True):
    solver = _solver(timeout)
    solver.add(*theory.constraints)
    result = None
    for restriction in _cases(theory, trusted):
        formula = z3.simplify(z3.And(predicate, restriction))
        answer = solver.check(formula)
        if answer == z3.unknown:
            result = Finding("UNKNOWN", "timeout", trusted_traits=trusted)
        elif answer == z3.sat:
            model = solver.model()
            if not concretize:
                return Finding("CANDIDATE", details=_reason(theory, model), trusted_traits=trusted)
            witness = from_model(theory, formula, model).witness
            if witness is None:
                return Finding("UNKNOWN", "concretization", trusted_traits=trusted)
            error = None
            concrete = theory.compiled.evaluate(witness.identifier, witness.traits)
            if concrete.raises:
                error = concrete.raises
            return Finding("CANDIDATE", witness=witness, raises=error, trusted_traits=trusted)
        elif z3.is_true(z3.simplify(restriction)):
            result = None
    return result or Finding("PROVED", trusted_traits=trusted)


def _raising(theory):
    return z3.PrefixOf("raises/", theory.issue)


def _refusal(theory):
    return z3.PrefixOf("unsupported/", theory.issue)


def check_formula(theory, violation, scope, *, trusted=False, timeout=1.0, raising_lint=True):
    if theory.compiled.refusal:
        return Finding("UNKNOWN", theory.compiled.refusal, trusted_traits=trusted)
    lints = ()
    if raising_lint:
        raised = _solve(theory, z3.And(scope, _raising(theory)), trusted, timeout)
        if raised.status == "CANDIDATE" and raised.raises:
            lints = ({"id": "L18", "message": "evaluation can raise", "witness": raised.witness,
                      "exception": raised.raises},)
    result = _solve(theory, z3.And(scope, violation), trusted, timeout)
    if result.status == "PROVED":
        refusal = _solve(theory, z3.And(scope, _refusal(theory)), trusted, timeout, concretize=False)
        if refusal.status == "CANDIDATE":
            return Finding("UNKNOWN", refusal.details or "abstraction", lints=lints, trusted_traits=trusted)
        if refusal.status == "UNKNOWN":
            return Finding("UNKNOWN", refusal.reason, lints=lints, trusted_traits=trusted)
    return Finding(result.status, result.reason, result.witness, result.raises, lints, trusted, result.details)


def check(theory, invariant, *, timeout=1.0, refinements=()):
    trusted = invariant.get("trusted_traits", False)
    environment = theory.compiled.environment
    if not environment.use_identity_composite_key_for_hashing:
        return Finding("UNKNOWN", "composite-hashing-disabled", trusted_traits=trusted)
    if invariant.get("environments") and not {environment.key, environment.name}.intersection(invariant["environments"]):
        return Finding("OUT_OF_SCOPE")
    if theory.compiled.refusal:
        return Finding("UNKNOWN", theory.compiled.refusal, trusted_traits=trusted)
    scope = z3.And(encode(parse(invariant.get("within")), theory), *refinements)
    kind = invariant["kind"]
    if kind == "split":
        data = invariant["split"]
        return split(theory, data["feature"], data["weights"], data["tolerance"], scope, trusted=trusted, timeout=timeout)
    expr = encode(parse(invariant["expr"]), theory)
    returned = theory.issue == ""
    if kind == "always":
        formula = z3.Or(_raising(theory), z3.And(returned, z3.Not(expr)))
    elif kind == "never":
        formula = z3.And(returned, expr)
    else:
        raise ValueError("Unknown invariant kind")
    return check_formula(theory, formula, scope, trusted=trusted, timeout=timeout, raising_lint=kind != "always")


def _atoms(expressions, buckets):
    result = {}
    seen = set()
    pending = list(expressions)
    while pending:
        term = pending.pop()
        if term.get_id() in seen:
            continue
        seen.add(term.get_id())
        if z3.is_bool(term) and not any(_mentions(term, bucket) for bucket in buckets):
            if not (z3.is_true(term) or z3.is_false(term)):
                result[term.get_id()] = term
        else:
            pending.extend(term.children())
    return tuple(result.values())


def _weights(feature, scope, trial, buckets, model, deadline):
    in_scope = z3.simplify(z3.substitute(scope, *trial)) if trial else z3.simplify(scope)
    selection = z3.simplify(z3.substitute(feature.selected, *trial)) if trial else z3.simplify(feature.selected)
    grid = []
    for bucket in buckets:
        edges = set(_switch_points(in_scope, bucket)) | set(_switch_points(selection, bucket))
        sorted_edges = sorted(edges)
        grid.append(tuple((lo, next_lo - lo) for lo, next_lo in zip(sorted_edges, sorted_edges[1:])))
    total = 0
    mass = {}
    for patch in product(*grid):
        if monotonic() > deadline:
            raise TimeoutError
        values = tuple((site, z3.IntVal(item[0])) for site, item in zip(buckets, patch))
        condition = z3.substitute(in_scope, *values) if values else in_scope
        if not z3.is_true(model.eval(condition, model_completion=True)):
            continue
        size = 1
        for _, width in patch:
            size *= width
        choice = z3.substitute(selection, *values) if values else selection
        variant = feature.choices[model.eval(choice, model_completion=True).as_long()].variant
        mass[variant] = mass.get(variant, 0) + size
        total += size
    return {key: Fraction(value * 100, total) for key, value in mass.items()} if total else {}


def split(theory, name, weights, tolerance, scope, *, trusted=False, timeout=1.0, denominator=None):
    if theory.compiled.refusal:
        return Finding("UNKNOWN", theory.compiled.refusal, trusted_traits=trusted)
    feature = theory.flags[name]
    eligible = z3.And(scope, theory.issue == "", z3.BoolVal(True) if denominator is None else denominator)
    lint = check_formula(theory, z3.BoolVal(False), scope, trusted=trusted, timeout=timeout)
    identifier = theory.symbols.identifier
    ordinary = tuple((identifier == string_term(name), z3.BoolVal(False)) for name in theory.compiled.identities)
    targets = {key: Fraction(str(value)) for key, value in weights.items()}
    allowed = Fraction(str(tolerance))
    deadline = monotonic() + timeout
    profiles = 0
    for index, restriction in enumerate(_cases(theory, trusted)):
        omitted = tuple((slot.tag, z3.IntVal(Kind.MISSING)) for name, slot in theory.symbols.traits.items()
                        if name.startswith("$.")) if index == 0 else ()
        bindings = (*ordinary, *omitted)
        expressions = tuple(z3.simplify(z3.substitute(term, *bindings)) if bindings else z3.simplify(term)
                            for term in (eligible, feature.selected))
        if any(_mentions(term, identifier) for term in expressions):
            return Finding("UNKNOWN", "identifier-dependent split", lints=lint.lints, trusted_traits=trusted)
        buckets = tuple(
            bucket for bucket in theory.symbols.hash_sites.values() if any(_mentions(term, bucket) for term in expressions)
        )
        atoms = _atoms(expressions, buckets)
        solver = _solver(timeout)
        solver.add(*theory.constraints, expressions[0], restriction)
        solver.add(*(z3.Not(test) for test, _ in ordinary))
        while monotonic() < deadline:
            answer = solver.check()
            if answer == z3.unknown:
                return Finding("UNKNOWN", "timeout", lints=lint.lints, trusted_traits=trusted)
            if answer == z3.unsat:
                break
            model = solver.model()
            profiles += 1
            choices = tuple((atom, model.eval(atom, model_completion=True)) for atom in atoms)
            try:
                actual = _weights(
                    replace(feature, selected=expressions[1]), expressions[0], choices, buckets, model, deadline,
                )
            except TimeoutError:
                return Finding("UNKNOWN", "timeout", lints=lint.lints, trusted_traits=trusted)
            if actual and any(abs(actual.get(key, 0) - target) > allowed for key, target in targets.items()):
                try:
                    inputs = extract(theory, expressions[0], model)
                    traits = render_traits(inputs.traits, theory.compiled.path)
                except ValueError:
                    return Finding("UNKNOWN", "concretization", lints=lint.lints, trusted_traits=trusted)
                return Finding("CANDIDATE", lints=lint.lints, trusted_traits=trusted, details={
                    "traits": traits, "weights": {key: str(value) for key, value in actual.items()},
                    "profiles": profiles, "independent_buckets": True,
                })
            solver.add(z3.Or(*(atom != value for atom, value in choices)))
        else:
            return Finding("UNKNOWN", "timeout", lints=lint.lints, trusted_traits=trusted)
    return Finding(lint.status, lint.reason, lints=lint.lints, trusted_traits=trusted, details={"profiles": profiles})


def _flag_key(flag):
    return json.dumps(
        [flag.enabled, flag.value, flag.variant, flag.reason.split(";", 1)[0]], sort_keys=True, allow_nan=False,
    )


def _equal_flags(left, right):
    return z3.Or(*(
        z3.And(left.selected == i, right.selected == j)
        for i, a in enumerate(left.choices) for j, b in enumerate(right.choices) if _flag_key(a) == _flag_key(b)
    ))


def diff(before, after, *, path="sdk", timeout=1.0):
    first, second = (compile_environment(document, path=path) for document in (before, after))
    if refusal := first.refusal or second.refusal:
        return Finding("UNKNOWN", refusal)
    symbols = Symbols()
    a = EnvironmentTheory(first, symbols)
    b = EnvironmentTheory(second, symbols)
    if (a.compiled.environment.key != b.compiled.environment.key
        or not all(item.compiled.environment.use_identity_composite_key_for_hashing for item in (a, b))):
        return Finding("UNKNOWN", "incompatible environments")
    names = sorted(a.flags.keys() | b.flags.keys())
    changes = [(name, z3.Not(_equal_flags(a.flags[name], b.flags[name]))) for name in names
               if name in a.flags and name in b.flags]
    changes.extend((name, z3.BoolVal(True)) for name in names if name not in a.flags or name not in b.flags)
    delta = z3.And(z3.Not(_refusal(a)), z3.Not(_refusal(b)), z3.Or(
        a.issue != b.issue, z3.And(a.issue == "", b.issue == "", z3.Or(*(item for _, item in changes))),
    ))
    solver = _solver(timeout)
    solver.add(delta, *a.constraints, *b.constraints)
    transitions = []
    deadline = monotonic() + timeout
    terms = [a.issue, b.issue]
    for name in names:
        terms.extend(environment.flags[name].selected for environment in (a, b) if name in environment.flags)
    while monotonic() < deadline:
        answer = solver.check()
        if answer == z3.unsat:
            return Finding("PROVED" if not transitions else "CANDIDATE", details=transitions)
        if answer != z3.sat:
            break
        model = solver.model()
        observed = [(term, model.eval(term, model_completion=True)) for term in terms]
        region = z3.And(*(term == value for term, value in observed))
        witness = from_model(a, z3.And(delta, region), model, budget=1000).witness
        selected = [name for name, change in changes if z3.is_true(model.eval(change, model_completion=True))]
        transitions.append({"features": selected, "witness": witness,
                            "before_issue": observed[0][1].as_string(), "after_issue": observed[1][1].as_string()})
        solver.add(z3.Not(region))
    return Finding("UNKNOWN", "timeout", details=transitions)


def mine(theory, *, timeout=1.0):
    if theory.compiled.refusal:
        return []
    templates = []
    # Compare only features sharing a segment, as specified by the mining scope.
    for left, right in combinations(theory.compiled.features.values(), 2):
        if not {key for key, _ in left.overrides} & {key for key, _ in right.overrides}:
            continue
        a, b = (f"enabled({json.dumps(name)})" for name in (left.name, right.name))
        templates.extend((("always", f"{a} implies {b}"), ("always", f"{b} implies {a}"), ("never", f"{a} and {b}")))
    for name, formula in theory.flags.items():
        variants = sorted({choice.variant for choice in formula.choices if choice.variant is not None})
        if variants:
            templates.append(("always", f"variant({json.dumps(name)}) in {json.dumps(variants)}"))
    for feature in theory.compiled.features.values():
        enabled = f"enabled({json.dumps(feature.name)})"
        for key, payload in feature.overrides:
            if not payload.default.enabled:
                continue
            for rule in theory.compiled.segments[key].rules:
                for compiled in rule.conditions:
                    source = compiled.condition
                    if source.operator == "EQUAL" and isinstance(source.value, str):
                        templates.append(("always", f"{enabled} implies trait({json.dumps(source.property)}) == {json.dumps(source.value)}"))
    return [
        {"kind": kind, "expr": expression}
        for kind, expression in dict.fromkeys(templates)
        if check(theory, {"kind": kind, "expr": expression}, timeout=timeout).status == "PROVED"
    ]


def _experiment_terms(theory, annotation):
    flag = theory.flags[annotation.feature]
    qualified = theory.segments[annotation.rollout_segment].matched
    winning = z3.Or(*(flag.selected == i for i, source in enumerate(flag.sources) if source == annotation.rollout_segment))
    control = z3.Or(*(flag.selected == i for i, item in enumerate(flag.choices) if item.variant == "control"))
    return flag, qualified, winning, control


def experiment_checks(theory, annotation, *, tolerance=0.5, previous=None, trusted=False, timeout=1.0):
    if theory.compiled.refusal:
        unknown = Finding("UNKNOWN", theory.compiled.refusal, trusted_traits=trusted)
        return {"EXP-1": unknown, "EXP-2": unknown, "EXP-3": unknown,
                "EXP-4": [], "EXP-5": unknown if previous else None, "EXP-6": None}
    if not theory.compiled.environment.use_identity_composite_key_for_hashing:
        return {"EXP-6": {"id": "L10", "reason": "composite-hashing-disabled"}}
    _, qualified, winning, control = _experiment_terms(theory, annotation)
    always = z3.BoolVal(True)
    returned = theory.issue == ""
    first = check_formula(theory, z3.And(returned, qualified, z3.Not(winning)), always, trusted=trusted, timeout=timeout)
    second = check_formula(theory, z3.And(returned, z3.Not(qualified), z3.Not(control)), always, trusted=trusted, timeout=timeout)
    weights = {variant.key: variant.weight for variant in annotation.override.payload.variants if variant.key is not None}
    distribution = split(theory, annotation.feature, weights, tolerance, always, trusted=trusted, timeout=timeout, denominator=winning)
    exceptions = [
        {"identifier": identifier, "outcome": theory.compiled.evaluate(identifier)}
        for identifier, flags in theory.compiled.identities.items() if annotation.feature in flags
    ]
    edits = None
    if previous is not None:
        before, old_annotation = previous
        if before.compiled.refusal:
            edits = Finding("UNKNOWN", before.compiled.refusal, trusted_traits=trusted)
        else:
            other = EnvironmentTheory(before.compiled, theory.symbols)
            old_flag, old_q, old_win, old_control = _experiment_terms(other, old_annotation)
            changed = z3.Or(
                z3.And(qualified, z3.Not(winning)) != z3.And(old_q, z3.Not(old_win)),
                z3.And(z3.Not(qualified), z3.Not(control)) != z3.And(z3.Not(old_q), z3.Not(old_control)),
                old_win != winning,
                z3.And(old_win, winning, z3.Not(_equal_flags(theory.flags[annotation.feature], old_flag))),
            )
            edits = check_formula(theory, z3.And(returned, other.issue == "", changed),
                                  z3.And(*other.constraints), trusted=trusted, timeout=timeout)
    return {"EXP-1": first, "EXP-2": second, "EXP-3": distribution, "EXP-4": exceptions, "EXP-5": edits, "EXP-6": None}
