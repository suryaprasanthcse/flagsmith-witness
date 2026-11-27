import pytest
import z3

from compiler.environment import IDENTITY_SEGMENT, compile_environment
from compiler.extended_conditions import BUCKETS, residue
from compiler.operands import Kind
from orrery.reference.tests.builders import condition, document, identity_override, rule, segment, state, variant


def check(doc, *, identifier="fixture", traits=None, path="sdk"):
    compiled = compile_environment(doc, path=path)
    result = compiled.evaluate(identifier, traits)
    assert result == compiled.evaluate_z3(identifier, traits)
    return result


def test_rule_groups_short_circuit_at_the_measured_boundaries():
    testing = document([state(1, "test", 10)], [
        segment(1, [rule(condition("IS_SET", "", "missing"), rules=[
            rule(condition("REGEX", "[", "present")),
        ])]),
        segment(2, [rule(condition("REGEX", "(", "present"))]),
    ])
    assert check(testing, traits={"present": "a"}).raises == "error"
    assert check(testing).segments == ()
    testing["project"]["segments"] = [
        segment(1, [rule(condition("IS_SET", "", "missing"), condition("REGEX", "[", "present"))]),
        segment(2, [rule(type="NONE")]),
        segment(3, []),
    ]
    assert check(testing, traits={"present": "a"}).segments == ("segment-2",)


def test_priority_then_source_order_and_control_retain_targeting_reason():
    doc = document(
        [state(1, "f", 101, value="default")],
        [
            segment(6, [rule()], [state(1, "f", 106, value="missing priority")]),
            segment(4, [rule()], [state(1, "f", 104, priority=1, value="first", variants=[variant(1, "a", "A", 0)])]),
            segment(2, [rule()], [state(1, "f", 102, priority=1, value="second")]),
        ],
    )
    flag = check(doc).flags["f"]
    assert (flag.value, flag.variant, flag.reason) == ("first", "control", "TARGETING_MATCH; segment=segment-4")


def test_variant_boundary_is_half_open_with_json_typed_value():
    bucket = BUCKETS[residue("101", "env-key_fixture")]
    doc = document([state(1, "f", 101, value="control", variants=[
        variant(1, "first", 1, bucket), variant(2, "second", 1.0, 100 - bucket),
    ])])
    result = check(doc).flags["f"]
    assert result.variant == "second"
    assert type(result.value) is float
    assert result.reason.startswith("SPLIT")


@pytest.mark.parametrize(("identifier", "sdk_applies"), [("007", False), ("42", True), ("plain", True)])
def test_identity_overrides_are_path_specific(identifier, sdk_applies):
    doc = document(
        [state(1, "f", 100, value="control")],
        [segment(8, [rule()], [state(1, "f", 108, priority=0, value="segment")])],
        [identity_override(identifier, [state(1, "f", 900, value="identity")])],
    )
    assert check(doc, identifier=identifier).flags["f"].value == ("identity" if sdk_applies else "segment")
    api = check(doc, identifier=identifier, path="api")
    assert api.flags["f"].value == "identity"
    assert api.segments[-1] == IDENTITY_SEGMENT


def test_dependency_follows_effective_flag_and_symbolic_output():
    doc = document(
        [state(1, "plan", 1, enabled=False), state(2, "checkout", 2, enabled=False)],
        [
            segment(1, [rule(condition("EQUAL", "true", "$.flags.plan.enabled"))], [state(2, "checkout", 20)]),
            segment(2, [rule(condition("EQUAL", "pro", "tier"))], [state(1, "plan", 10)]),
        ],
    )
    assert check(doc, traits={"tier": "pro"}).flags["checkout"].enabled
    assert not check(doc, traits={"tier": "free"}).flags["checkout"].enabled
    theory = compile_environment(doc).theory
    tier = theory.symbols.traits["tier"]
    solver = z3.Solver()
    solver.add(
        *theory.constraints, tier.tag == Kind.STRING, tier.string == "free",
        theory.symbols.traits["$.flags.plan.enabled"].tag == Kind.MISSING,
        theory.flags["checkout"].enabled,
    )
    assert solver.check() == z3.unsat


def test_named_cycle_refusal():
    doc = document(
        [state(1, "f", 100, enabled=False)],
        [segment(4, [rule(condition("IS_SET", "", "$.flags.f.enabled"))], [state(1, "f", 104)])],
    )
    assert check(doc).unsupported == "circular-flag-dependency"
