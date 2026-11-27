"""Prepare Oracle-A-confirmed candidates for the save-time admission gate."""

from dataclasses import asdict
import hashlib
import json

import z3

from compiler.canonical import canonical_hash
from compiler.environment import Flag, Result, compile_environment
from compiler.operands import normalize, string_term
from orrery.aggregate import Pool, Replay, compare as compare_pools, make_pool, replay
from orrery.confirmation import Observation, confirm, local_oracle


def _atoms(expression):
    if isinstance(expression, tuple):
        for term in expression[1:]:
            yield from _atoms(term)
    elif type(expression) is not bool:
        yield expression


def _exclude(theory, witness, include_identifier):
    bindings = [
        (term, concrete)
        for key, value in theory.symbols.traits.items()
        for term, concrete in value.bind(*normalize(witness.traits.get(key), theory.compiled.path))
    ]
    if include_identifier:
        bindings.append((theory.symbols.identifier, string_term(witness.identifier)))
    return z3.Not(z3.And(*(term == concrete for term, concrete in bindings)))


def _projection(observed, names):
    if observed.raises:
        return {"raises": observed.raises}
    if observed.flags is None or not names or not names <= observed.flags.keys():
        return None
    return {"flags": {name: observed.flags[name] for name in sorted(names)}}


def _verify_rule(compiled, document, invariant, before_hash, after_hash, path):
    from compiler.invariants import evaluate, parse
    from compiler.queries import check

    if invariant["kind"] in ("split", "EXP-3"):
        return _aggregate_rule(compiled, document, invariant, path)
    within, expression = parse(invariant.get("within")), parse(invariant["expr"])
    atoms = tuple(_atoms(within)) + tuple(_atoms(expression))
    names = {atom.name for atom in atoms if atom.subject in ("enabled", "value", "variant")}
    needs_segments = any(atom.subject == "segment" for atom in atoms)
    uses_identifier = (
        bool(compiled.identities or compiled.theory.symbols.hash_sites)
        or any(atom.subject == "identifier" for atom in atoms)
        or any(leaf.condition.property in ("$.identity.identifier", "$.identity.key") for leaf in compiled.leaves.values())
    )
    sdk = local_oracle(document)

    def violated(observation, witness):
        flags = {name: Flag(name=name, **data) for name, data in (observation.flags or {}).items()}
        result = Result(flags=flags, segments=observation.segments or (), raises=observation.raises)
        if not evaluate(within, result, witness.identifier, witness.traits, path=path):
            return False
        if observation.raises:
            return invariant["kind"] == "always"
        matches = evaluate(expression, result, witness.identifier, witness.traits, path=path)
        return not matches if invariant["kind"] == "always" else matches

    def can_refine(candidate, observation):
        actual = compiled.evaluate(candidate.witness.identifier, candidate.witness.traits)
        actual_flags = (
            {name: {"enabled": flag.enabled, "value": flag.value, "variant": flag.variant,
                    "reason": flag.reason.split(";", 1)[0]} for name, flag in actual.flags.items()}
            if actual.flags is not None else None
        )
        if actual.raises != observation.raises or actual_flags != observation.flags:
            return False
        return (
            any(leaf.extension or leaf.text_abstraction is not None for leaf in compiled.leaves.values())
            or any(atom.operation == "matches" or atom.operation.startswith("semver ") for atom in atoms)
        )

    result = confirm(
        lambda rejected: check(compiled.theory, invariant, refinements=tuple(
            _exclude(compiled.theory, witness, uses_identifier) for witness in rejected
        )),
        sdk, violated, gate=True, can_refine=can_refine,
    )
    verdict = {"status": result.status, "reason": result.reason, "invariant": invariant, "path": path,
               "refinement_rounds": len(result.rejected)}
    if result.status == "CANDIDATE":
        observed = _projection(result.oracle_a, names)
        if observed is None or needs_segments:
            return {**verdict, "status": "UNKNOWN", "reason": "Oracle B observation unavailable for the invariant scope"}
        witness = {"identifier": result.witness.identifier, "traits": result.witness.traits}
        if result.witness.label:
            witness["label"] = result.witness.label
        details = {"before_sha256": before_hash, "after_sha256": after_hash, "path": path,
                   "invariant": invariant, "witness": witness, "oracle_a": observed}
        certificate = hashlib.sha256(json.dumps(details, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        verdict.update(witness=witness, oracle_a=observed, region=invariant.get("within") or "All identities",
                       certificate=certificate, trusted_traits=invariant.get("trusted_traits", False))
    return verdict


def _aggregate_rule(compiled, document, invariant, path):
    from compiler.invariants import encode, parse
    from compiler.queries import _experiment_terms, check, split

    theory = compiled.theory
    verdict = {"invariant": invariant, "path": path}
    if invariant.get("environments") and not {compiled.environment.name, compiled.environment.key}.intersection(invariant["environments"]):
        return {**verdict, "status": "OUT_OF_SCOPE"}
    annotation = None
    if invariant["kind"] == "EXP-3":
        annotation = next((item for item in compiled.environment.experiments if item.id == invariant["experiment_id"]), None)
        if annotation is None:
            return {**verdict, "status": "UNKNOWN", "reason": "experiment annotation unavailable"}
        feature = annotation.feature
        weights = {variant.key: variant.weight for variant in annotation.override.payload.variants if variant.key is not None}
        tolerance = invariant.get("tolerance", 0.5)
        _, _, winning, _ = _experiment_terms(theory, annotation)
        scope = encode(parse(invariant.get("within")), theory)
        finding = split(theory, feature, weights, tolerance, scope, denominator=winning,
                        trusted=invariant.get("trusted_traits", False))
    else:
        data = invariant["split"]
        feature, weights, tolerance = data["feature"], data["weights"], data["tolerance"]
        finding = check(theory, invariant)
    if finding.status != "CANDIDATE":
        return {**verdict, "status": finding.status, "reason": finding.reason}
    try:
        pool = make_pool(compiled.environment, feature, finding.details["traits"], weights, tolerance,
                         path=path, within=invariant.get("within"), experiment=annotation)
    except (StopIteration, ValueError):
        return {**verdict, "status": "UNKNOWN", "reason": "aggregate pool unavailable"}
    first = replay(pool, local_oracle(document))
    if first.reason:
        return {**verdict, "status": "UNKNOWN", "reason": first.reason}
    return {
        **verdict, "status": "AGGREGATE", "aggregate": {"pool": asdict(pool), "first": asdict(first)},
        "witness": {"pool_sha256": pool.sha256, "size": len(pool.identifiers), "traits": pool.traits},
        "region": invariant.get("within") or "Aggregate confirmation pool",
    }


def _finish_aggregate(wire):
    pool = Pool(**wire["pool"])
    first = Replay(wire["first"]["pool_sha256"], tuple(tuple(row) for row in wire["first"]["rows"]),
                   wire["first"].get("reason"))
    records = iter(wire["oracle_b"])
    second = replay(pool, lambda _: Observation(**next(records, {})))
    finding = compare_pools(pool, first, second)
    if finding["status"] == "VIOLATED":
        finding["certificate"] = hashlib.sha256(json.dumps(finding, sort_keys=True).encode()).hexdigest()
    return {"aggregate": finding}


def verify(payload, invariants):
    if "aggregate_replay" in payload:
        return _finish_aggregate(payload["aggregate_replay"])
    after = payload["after"]
    before_hash, after_hash = canonical_hash(payload["before"]), canonical_hash(after)
    verdicts = []
    compiled_by_path = {}
    for invariant in invariants:
        field = invariant.get("paths", "api")
        paths = ("api", "sdk") if field == "both" else (field,) if isinstance(field, str) else field
        for path in paths:
            if path not in compiled_by_path:
                compiled_by_path[path] = compile_environment(after, path=path)
            result = _verify_rule(compiled_by_path[path], after, invariant, before_hash, after_hash, path)
            if result["status"] != "OUT_OF_SCOPE":
                verdicts.append(result)
    return {"verdicts": verdicts}
