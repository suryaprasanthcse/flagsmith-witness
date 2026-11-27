import pytest

from orrery.confirmation import MAX_REFINEMENTS, audit
from orrery.run_g5_checks import cases


@pytest.fixture(scope="module")
def outcomes():
    return cases()


def test_fixture_violations_carry_both_records(outcomes):
    assert audit(outcomes.values()) == {"definite_violations": 3, "with_both_oracles": 3, "missing_confirmation": 0}


def test_admission_candidate_has_only_oracle_a_and_cannot_block_alone(outcomes):
    result = outcomes["pending_admission"]
    assert result.status == "CANDIDATE"
    assert result.oracle_a.flags["f"]["enabled"]
    assert result.oracle_b is None
    assert outcomes["offline"].status == "UNKNOWN"


def test_model_refutation_and_bounded_refinement_are_distinct(outcomes):
    assert outcomes["exact_model_refuted"].reason == "compiler-disagreement"
    assert len(outcomes["refined_then_confirmed"].rejected) == 1
    exhausted = outcomes["refinement_exhausted"]
    assert exhausted.reason == "abstraction"
    assert len(exhausted.rejected) == MAX_REFINEMENTS


def test_typed_oracle_disagreement_is_preserved(outcomes):
    item = outcomes["divergent"]
    assert item.status == "DIVERGENT"
    assert item.oracle_a.flags["f"]["enabled"] is True
    assert item.oracle_b.flags["f"]["enabled"] is False


def test_raising_case_requires_same_exception_or_http_500(outcomes):
    assert outcomes["raises_confirmed"].status == "VIOLATED"
    assert outcomes["raises_confirmed"].oracle_a.raises == "error"
    assert outcomes["raises_confirmed"].oracle_b.http_status == 500
    assert outcomes["raises_disagreed"].status == "DIVERGENT"
