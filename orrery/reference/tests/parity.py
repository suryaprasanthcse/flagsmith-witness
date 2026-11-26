"""Compare the reference (O-R) with flagsmith-engine in-process (O-E).

Interim harness for WP04. ORRERY_SPEC.md section 3 defines O-E: the pinned
engine with the context the Python SDK builds for local evaluation.
"""

import copy
import json
import sys
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

import semver
from flag_engine.engine import get_evaluation_result
from flagsmith.local_evaluation import LocalEvaluation

from orrery.reference import Reason, Unsupported, evaluate

ROOT = Path(__file__).resolve().parents[3]
S1_REPORTS = ROOT / "reports" / "s1"


def _value(value):
    # Type and repr: 1, 1.0 and True stay distinct, and NaN equals NaN.
    return [type(value).__name__, repr(value)]


def _flag(enabled, value, variant, reason):
    # Reason strings are compared by class only (ORRERY_SPEC.md section 3).
    return [enabled, _value(value), variant, reason.split(";", 1)[0]]


def engine_outcome(document, identifier, traits, *, reverse_segments=False):
    try:
        local = LocalEvaluation.from_environment_document(document)
        context, _ = local.get_identity_context(identifier, traits)
        if reverse_segments:
            context["segments"] = dict(reversed(list(context["segments"].items())))
        result = get_evaluation_result(context)
    except Exception as error:  # Any engine exception is an observable outcome.
        return {"error": type(error).__name__}
    return {
        "flags": {
            name: _flag(flag["enabled"], flag["value"], flag["variant"], flag["reason"])
            for name, flag in result["flags"].items()
        },
        "segments": [segment["name"] for segment in result["segments"]],
    }


def reference_outcome(document, identifier, traits, *, reverse_segments=False, observer=None):
    if reverse_segments:
        document = copy.deepcopy(document)
        document["project"]["segments"].reverse()
    try:
        result = evaluate(document, identifier, traits, observer=observer)
    except Unsupported as error:
        return {"unsupported": str(error.reason)}
    except Exception as error:  # Compared with the engine's exception type.
        return {"error": type(error).__name__}
    return {
        "flags": {
            name: _flag(flag.enabled, flag.value, flag.variant, flag.reason) for name, flag in result.flags.items()
        },
        "segments": result.segments,
    }


@contextmanager
def _semver_digit_limit_hits():
    """Collect suppressed digit-limit errors attributable to a trait operand."""
    hits = []
    in_comparison = False
    parse = semver.Version.__dict__["parse"]
    comparison = semver.Version.compare
    natural_compare = semver.Version.__dict__["_nat_cmp"]

    def watch(function, from_operand):
        @wraps(function)
        def watched(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except ValueError as error:
                if "integer string conversion" in str(error) and from_operand(*args):
                    hits.append(error)
                raise

        return watched

    @wraps(comparison)
    def compare_versions(*args, **kwargs):
        nonlocal in_comparison
        in_comparison = True
        try:
            return comparison(*args, **kwargs)
        finally:
            in_comparison = False

    def left_prerelease_is_oversized(cls, left, right):
        limit = sys.get_int_max_str_digits()
        return limit and any(part.isdigit() and len(part) > limit for part in (left or "").split("."))

    semver.Version.parse = classmethod(watch(parse.__func__, lambda *_: not in_comparison))
    semver.Version._nat_cmp = classmethod(watch(natural_compare.__func__, left_prerelease_is_oversized))
    semver.Version.compare = compare_versions
    try:
        yield hits
    finally:
        semver.Version.parse, semver.Version.compare = parse, comparison
        semver.Version._nat_cmp = natural_compare


def compare(document, identifier, traits, **options):
    """(status, reference outcome, engine outcome); status is agree, disagree or unsupported (refused)."""
    observer = options.pop("observer", None)
    reference = reference_outcome(document, identifier, traits, observer=observer, **options)
    with _semver_digit_limit_hits() as silent:
        engine = engine_outcome(document, identifier, traits, **options)
    if "unsupported" in reference:
        # A range refusal claims the engine raises here, or fails silently in semver.
        raised = engine.get("error") in ("OverflowError", "ValueError")
        if reference["unsupported"] == Reason.INTEGER_OUT_OF_RANGE and not (raised or silent):
            return "disagree", reference, engine
        return "unsupported", reference, engine
    # Where the engine failed silently, matching its answer is not enough: refuse.
    return ("agree" if reference == engine and not silent else "disagree"), reference, engine


def _reductions(node):
    """Every way to delete one list item or one trait from a JSON-like case."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield node[:index] + node[index + 1 :]
            for smaller in _reductions(item):
                yield node[:index] + [smaller] + node[index + 1 :]
    elif isinstance(node, dict):
        for key, item in node.items():
            if key == "traits" and isinstance(item, dict):
                for trait in item:
                    yield {**node, key: {k: v for k, v in item.items() if k != trait}}
            for smaller in _reductions(item):
                yield {**node, key: smaller}


def shrink(case, still_fails):
    """Delete from a {document, identifier, traits} case while `still_fails(case)` holds."""
    while True:
        for smaller in _reductions(case):
            if still_fails(smaller):
                case = smaller
                break
        else:
            return case


def disagrees(case):
    return compare(case["document"], case["identifier"], case["traits"])[0] == "disagree"


def _decode(value):
    """Undo the S1 capture's tag for non-finite floats."""
    if isinstance(value, dict):
        if set(value) == {"nonfinite_float"}:
            return float(value["nonfinite_float"])
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


def _recorded_outcome(recorded):
    if "error" in recorded:
        return {"error": recorded["error"]["type"]}
    result = recorded["result"]
    return {
        "flags": {
            name: _flag(flag["enabled"], _decode(flag["value"]), flag["variant"], flag["reason"])
            for name, flag in result["flags"].items()
        },
        "segments": [segment["name"] for segment in result["segments"]],
    }


def s1_cases():
    """Every evaluation S1 captured from the in-process engine."""
    for path in sorted(S1_REPORTS.glob("P-*.json")):
        for capture in json.loads(path.read_text(encoding="utf-8")):
            groups = [("final", capture["environment_document"], capture["cases"])]
            setup = capture["setup_requests_and_results"]
            if before := setup.get("before_override_attachment"):
                groups.append(("before_attachment", before["environment_document"], [before["evaluation"]]))
            if running := setup.get("running_evaluations_before_edits"):
                groups.append(("before_edits", setup["running_document"], running))
            for stage, document, cases in groups:
                for case in cases:
                    given = case["input"]
                    traits = _decode(given["traits"])
                    if token := given.get("json_token"):
                        traits = {"t": float(token)}
                    entry = {
                        "id": f"{path.stem}/{capture['fixture_name']}/{stage}/{given['label']}",
                        "stage": stage,
                        "document": _decode(document),
                        "identifier": given["identifier"],
                        "traits": traits,
                        "reverse_segments": False,
                        "recorded": _recorded_outcome(case["engine"]),
                    }
                    yield entry
                    if reversed_order := case.get("engine_reversed_segment_order"):
                        yield {
                            **entry,
                            "id": entry["id"] + "/reversed",
                            "reverse_segments": True,
                            "recorded": _recorded_outcome(reversed_order),
                        }


def stand_in_key(entry, limit=100_000):
    """An environment key under which O-E gives the recorded outcome, or None.

    The captures redact the environment key, which composite identity keys hash.
    Finding a stand-in shows that a replay differs from its recording only there.
    """
    for number in range(limit):
        document = {**entry["document"], "api_key": f"stand-in-{number}"}
        outcome = engine_outcome(
            document, entry["identifier"], entry["traits"], reverse_segments=entry["reverse_segments"]
        )
        if outcome == entry["recorded"]:
            return document["api_key"]
    return None


def run_s1():
    rows = []
    for entry in s1_cases():
        status, reference, engine = compare(
            entry["document"], entry["identifier"], entry["traits"], reverse_segments=entry["reverse_segments"]
        )
        row = {"id": entry["id"], "status": status, "recorded_matches_replay": entry["recorded"] == engine}
        if not row["recorded_matches_replay"]:
            key = stand_in_key(entry)
            row["stand_in_key"] = key
            if key is not None and status != "unsupported":
                document = {**entry["document"], "api_key": key}
                matched = reference_outcome(
                    document, entry["identifier"], entry["traits"], reverse_segments=entry["reverse_segments"]
                )
                row["reference_matches_recording_with_stand_in"] = matched == entry["recorded"]
        if status != "agree":
            row.update(reference=reference, engine=engine)
        rows.append(row)
    return rows
