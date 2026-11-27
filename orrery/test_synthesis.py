from flagsmith.local_evaluation import LocalEvaluation
from flag_engine.engine import get_evaluation_result
from flag_engine.utils.hashing import get_hashed_percentage_for_object_ids
import pytest
import z3

from compiler.environment import compile_environment
from compiler.extended_conditions import BUCKETS
from compiler.operands import Kind
from orrery.grammar import first_residue, generate
from orrery.reference.tests.builders import one_condition_document
from orrery.synthesis import HashSite, ModelInputs, extract, from_model, generalize_residues, render_traits, synthesize


def test_typed_renderer_preserves_float_bits_and_omits_missing():
    values = render_traits({"i": (Kind.INTEGER, 2**53 + 1), "x": (Kind.FLOAT, -0.0),
                            "b": (Kind.BOOL, False), "s": (Kind.STRING, "007x"), "m": (Kind.MISSING, None)}, "api")
    assert (values["i"], repr(values["x"]), values["b"], values["s"]) == (2**53 + 1, "-0.0", False, "007x")
    assert "m" not in values


@pytest.mark.parametrize(("kind", "value"), [(Kind.STRING, "007"), (Kind.INTEGER, True), (Kind.FLOAT, float("inf"))])
def test_renderer_rejects_lossy_assignments(kind, value):
    with pytest.raises(ValueError):
        render_traits({"t": (kind, value)}, "sdk")


def test_generalize_open_closed_and_disjoint_bucket_intervals():
    site = z3.Int("site")
    formula = z3.Or(site < 8, z3.And(site >= 90, site < 100), site == 9997)
    solver = z3.Solver()
    solver.add(formula, site == 3)
    assert solver.check() == z3.sat
    assert generalize_residues(formula, site, solver.model()) == ((0, 7), (90, 99), (9997, 9997))


def test_synthesis_uses_engine_residues_and_deterministic_candidates():
    inputs = ModelInputs({}, (HashSite("7", ((510, 809),)), HashSite("20", ((4000, 6000),))), None)
    first = synthesize("synthetic", inputs)
    second = synthesize("synthetic", inputs)
    assert first == second
    assert first.witness is not None
    assert first.witness.identifier.startswith("w-")
    for seed, trait, actual in first.witness.residues:
        assert trait is None
        assert BUCKETS[actual] == get_hashed_percentage_for_object_ids([seed, "synthetic_" + first.witness.identifier])


def test_budget_and_disabled_composite_are_named():
    inputs = ModelInputs({}, (HashSite("7", ((0, 0),)),), None)
    assert synthesize("synthetic", inputs, budget=10).reason == "concretization"
    assert synthesize("synthetic", inputs, composite=False).reason == "composite-hashing-disabled"


def test_trait_hash_checks_normalized_value_and_next_assignment():
    first = (Kind.STRING, "outside")
    other = (Kind.INTEGER, 7)
    index = BUCKETS.index(get_hashed_percentage_for_object_ids(["7", 7]))
    assert index != BUCKETS.index(get_hashed_percentage_for_object_ids(["7", "outside"]))
    inputs = ModelInputs({"t": first}, (HashSite("7", ((index, index),), "t"),), None)
    result = synthesize("synthetic", inputs, trait_models=[{"t": other}])
    assert result.witness.traits == {"t": 7}
    assert result.trials == 2


def test_concretize_an_environment_formula_and_replay_with_engine():
    doc = one_condition_document("PERCENTAGE_SPLIT", "50", "")
    theory = compile_environment(doc).theory
    target = z3.simplify(theory.flags["f"].enabled)
    solver = z3.Solver()
    solver.add(target, *theory.constraints)
    assert solver.check() == z3.sat
    model = solver.model()
    assert extract(theory, target, model).sites[0].intervals == ((0, 4999),)
    found = from_model(theory, target, model).witness
    assert found is not None
    context, _ = LocalEvaluation.from_environment_document(doc).get_identity_context(found.identifier, found.traits)
    assert get_evaluation_result(context)["flags"]["f"]["enabled"]


def test_concretize_identifier_bound_to_solver_language():
    doc = one_condition_document("REGEX", "prefix", "role")
    theory = compile_environment(doc).theory
    identifier = theory.symbols.identifier
    target = z3.And(
        theory.flags["f"].enabled, z3.PrefixOf("named-", identifier),
        theory.symbols.traits["role"].tag == Kind.STRING,
    )
    solver = z3.Solver()
    solver.add(target, *theory.constraints)
    assert solver.check() == z3.sat
    result = from_model(theory, target, solver.model(), budget=20)
    assert result.witness.identifier.startswith("named-")
    assert result.witness.traits["role"].startswith("prefix")


def test_synthesis_inherits_the_engines_rehash():
    case = generate(20261127, 0)
    identifier = case.identities[2].identifier
    key = case.document["api_key"]
    assert first_residue("7", f"{key}_{identifier}") == 9998
    inputs = ModelInputs({}, (HashSite("7", ((0, 9997),)),), identifier)
    found = synthesize(key, inputs, budget=1).witness
    assert found.identifier == identifier
    assert found.residues[0][2] < 9998
