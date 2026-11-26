"""Synthetic inputs from COMPILER_PIPELINE.md §15."""


def condition(operator, value, property="t"):
    return {"operator": operator, "property": property, "value": value}


def rule(*conditions, kind="ALL"):
    return {"type": kind, "conditions": list(conditions), "rules": []}


def flag(name, *rules):
    return {"name": name, "segments": [{"name": name, "rules": list(rules)}]}


def identity(label, traits=None, identifier=None):
    return {"label": label, "identifier": identifier or f"s1-{label}", "traits": traits or {}}


def trait(label, value):
    return identity(label, {"t": value})


def fixture(probe, flags, identities, *, setup=None):
    return {"probe": probe, "flags": flags, "identities": identities, "setup": setup}


OPERATORS = {
    "EQUAL": "a", "NOT_EQUAL": "a", "GREATER_THAN": "a", "GREATER_THAN_INCLUSIVE": "a",
    "LESS_THAN": "a", "LESS_THAN_INCLUSIVE": "a", "CONTAINS": "a", "NOT_CONTAINS": "a",
    "REGEX": ".*", "IN": "[null]", "IS_SET": "", "IS_NOT_SET": "", "MODULO": "2|0",
    "PERCENTAGE_SPLIT": "100",
}

FIXTURES = [
    fixture("P-01", [
        flag("plain", rule(condition("GREATER_THAN", "9.0.0"))),
        flag("semver", rule(condition("GREATER_THAN", "9.0.0:semver"))),
    ], [trait("version", "10.2.1")]),
    fixture("P-02", [
        flag(name, rule(condition("EQUAL", value))) for name, value in {
            "upper_false": "FALSE", "zero": "0", "empty": "", "lower_false": "false",
            "capital_false": "False",
        }.items()
    ], [trait("true", True), trait("false", False)]),
    fixture("P-03", [
        flag("email_prefix", rule(condition("REGEX", r".*@acme\.com"))),
        flag("first_character", rule(condition("REGEX", "b"))),
        flag("end_newline", rule(condition("REGEX", "abc$"))),
    ], [trait("email", "x@acme.com.evil.io"), trait("abc", "abc"), trait("newline", "abc\n")]),
    fixture("P-04", [
        flag(name, rule(condition("IN", value))) for name, value in {
            "csv": "US, UK", "json_uk": '["UK"]', "json_number": "[1]",
            "json_number_string": '["1"]', "nested": "[[1]]", "malformed": "[bad,x",
        }.items()
    ], [trait("uk", "UK"), trait("space_uk", " UK"), trait("float", 1.0),
        trait("true", True), trait("int", 1), trait("nested_string", "[1]"), trait("malformed", "x")]),
    fixture("P-05", [flag(op.lower(), rule(condition(op, value))) for op, value in OPERATORS.items()]
            + [flag("in_csv", rule(condition("IN", "a,b"))),
               flag("in_empty", rule(condition("IN", "")))], [identity("missing")]),
    fixture("P-06", [
        flag("bad_not_equal", rule(condition("NOT_EQUAL", "abc"))),
        flag("bad_ordering", rule(condition("GREATER_THAN", "7.5"))),
        flag("int_whitespace", rule(condition("EQUAL", " 10\n"))),
        flag("int_underscore", rule(condition("EQUAL", "1_0"))),
    ], [trait("int", 10)]),
    fixture("P-07", [
        flag("gt_nine", rule(condition("GREATER_THAN", "9"))),
        flag("eq_ten", rule(condition("EQUAL", "10"))),
        flag("eq_seven", rule(condition("EQUAL", "7"))),
        flag("gt_one", rule(condition("GREATER_THAN", "1"))),
        flag("eq_float", rule(condition("EQUAL", "1.5"))),
        flag("regex_float", rule(condition("REGEX", r"^1\.5$"))),
    ], [trait(label, value) for label, value in {
        "plain": "10", "lf": "10\n", "space": " 10", "plus": "+10",
        "underscore": "1_000", "leading_zero": "007", "decimal": "1.50", "number": 10,
    }.items()]),
    fixture("P-08", [
        flag("no_rules"), flag("empty_all", rule()), flag("empty_none", rule(kind="NONE")),
        flag("any_conditions", rule(condition("EQUAL", "hit"), kind="ANY")),
        flag("empty_any", rule(kind="ANY")),
    ], [trait("hit", "hit"), trait("miss", "miss")]),
    fixture("P-09", [{"name": name, "segments": [
        {"name": f"{name}_first", "rules": [rule()], "value": "first", "priority": first},
        {"name": f"{name}_second", "rules": [rule()], "value": "second", "priority": second},
    ]} for name, first, second in [("tie", 1, 1), ("distinct", 10, 1)]], [identity("matching")]),
    fixture("P-10", [{"name": "invalid_regex", "segments": []}],
            [trait("invalid", "abc"), identity("missing")], setup="regex_api_save"),
    fixture("P-11", [{"name": "multivariate", "segments": [], "variants": [("treatment", 50)]}],
            [], setup="hash_keys"),
    fixture("P-12", [{"name": "experiment_flag", "segments": [],
                     "variants": [("blue", 50), ("green", 50)]}],
            [trait("audience", "audience"), trait("outsider", "outsider"), trait("edited", "edited")],
            setup="experiment"),
    fixture("P-13", [
        flag("bool_mod", rule(condition("MODULO", "2|1"))),
        flag("float_mod", rule(condition("MODULO", "2|1.5"))),
        flag("negative_divisor", rule(condition("MODULO", "-2|-1"))),
        flag("malformed", rule(condition("MODULO", "bad"))),
    ], [trait("true", True), trait("false", False), trait("float", 3.5), trait("int", 3)]),
    fixture("P-13", [flag("zero_divisor", rule(condition("MODULO", "0|0")))],
            [trait("zero_divisor", 3)], setup="zero_divisor"),
    fixture("P-14", [
        flag("invalid_constant", rule(condition("EQUAL", "bad:semver"))),
        flag("invalid_not_equal", rule(condition("NOT_EQUAL", "bad:semver"))),
        flag("prerelease", rule(condition("GREATER_THAN", "1.2.3-alpha.2:semver"))),
        flag("build_metadata", rule(condition("EQUAL", "1.2.3+source:semver"))),
        flag("contains_semver", rule(condition("CONTAINS", "1.2.3:semver"))),
    ], [trait("invalid_trait", "bad"), trait("prerelease", "1.2.3-alpha.10"),
        trait("build", "1.2.3+other"), trait("release", "1.2.3"), trait("bool", True)]),
    fixture("P-15", [
        flag("zero", rule(condition("PERCENTAGE_SPLIT", "0", "$.identity.key"))),
        flag("hundred", rule(condition("PERCENTAGE_SPLIT", "100", "$.identity.key"))),
        flag("at_bucket", rule(condition("PERCENTAGE_SPLIT", "calculated"))),
        flag("below_bucket", rule(condition("PERCENTAGE_SPLIT", "calculated"))),
        flag("legacy_empty", rule(condition("PERCENTAGE_SPLIT", "100", ""))),
    ], [trait("boundary", "bucket-source"), identity("absent_source")], setup="percentage"),
    fixture("P-16", [
        flag("identity_key", rule(condition("REGEX", r"^.+_s1-path$", "$.identity.key"))),
        flag("identifier", rule(condition("EQUAL", "s1-path", "$.identity.identifier"))),
        flag("unknown", rule(condition("IS_NOT_SET", "", "$.x"))),
        flag("environment_name", rule(condition("EQUAL", "Probe", "$.environment.name"))),
        flag("flag_dependency", rule(condition("EQUAL", "true", "$.flags.identifier.enabled"))),
    ], [identity("path"), identity("different")]),
    fixture("P-17", [flag("override", rule())],
            [identity("stored", {"t": "request"}), identity("new")], setup="identity_override"),
    fixture("P-17", [flag("override", rule())],
            [identity("stored", {"t": "request"}), identity("new")], setup="identity_override_document_off"),
    fixture("P-18", [
        flag("set", rule(condition("IS_SET", ""))), flag("missing", rule(condition("IS_NOT_SET", ""))),
        flag("object_string", rule(condition("EQUAL", "{'a': 1}"))),
        flag("object_numeric", rule(condition("EQUAL", "10"))),
        flag("array_string", rule(condition("EQUAL", "[1, 2]"))),
        flag("wide_int_equal", rule(condition("EQUAL", str(2**80 + 1)))),
        flag("wide_int_gt", rule(condition("GREATER_THAN", str(2**80)))),
    ], [trait("null", None), trait("object", {"a": 1}), trait("object_value_wrapper", {"value": "10"}),
        trait("array", [1, 2]), trait("wide_int", 2**80 + 1),
        *[{**identity(label), "json_token": token} for label, token in {
            "nan": "NaN", "infinity": "Infinity", "negative_infinity": "-Infinity",
        }.items()]]),
]
