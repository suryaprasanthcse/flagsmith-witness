import hashlib
import json
from copy import deepcopy

import pytest

from compiler.canonical import canonical_hash, canonicalize
from orrery.reference.tests.builders import condition, document, rule, segment, state, variant


def test_object_order_whitespace_escapes_and_utf8_do_not_change_the_hash():
    first = b'{"b":"\\u0061","a":[ {"z":"\\u00e9", "a":2}, true ],"u":"\\ud83d\\ude00"}'
    second = '{"u":"😀","a":[{"a":2,"z":"é"},true],"b":"a"}'.encode()
    assert canonicalize(first) == canonicalize(second)
    assert canonical_hash(first) == canonical_hash(second) == hashlib.sha256(canonicalize(first)).hexdigest()
    assert canonicalize(canonicalize(second)) == canonicalize(second)


@pytest.mark.parametrize("left,right", [(1, 1.0), (True, 1), (False, 0), (0.0, -0.0), ("1", 1), (None, "")])
def test_json_value_types_remain_distinct(left, right):
    assert canonical_hash({"v": left}) != canonical_hash({"v": right})


@pytest.mark.parametrize("array", ["segments", "rules", "conditions", "variants"])
def test_evaluation_order_is_hashed(array):
    variants = [variant(38, "a", 1, 20.0), variant(39, "b", 1.0, 20.0)]
    rules = [rule(condition("EQUAL", "x"), condition("EQUAL", "y")), rule()]
    original = document([state(1, "f", 100, variants=variants)], [segment(1, rules), segment(2, [rule()])])
    changed = deepcopy(original)
    segments = changed["project"]["segments"]
    arrays = {
        "segments": segments,
        "rules": segments[0]["rules"],
        "conditions": segments[0]["rules"][0]["conditions"],
        "variants": changed["feature_states"][0]["multivariate_feature_state_values"],
    }
    arrays[array].reverse()
    assert canonical_hash(original) != canonical_hash(changed)
    assert json.loads(canonicalize(original)) == original


@pytest.mark.parametrize("raw", [b'{"a":1,"a":2}', b'[1, 2]', b'{"x": NaN}', b'{"x":Infinity}'])
def test_rejects_ambiguous_or_nonstandard_json(raw):
    with pytest.raises(ValueError):
        canonicalize(raw)
