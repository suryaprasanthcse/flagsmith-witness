"""Canonical bytes and hash for a complete Flagsmith environment document."""

import hashlib
import json


def _unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def canonicalize(document):
    """Normalize object keys and JSON syntax, preserving arrays and number types."""
    if isinstance(document, (str, bytes, bytearray)):
        document = json.loads(document, object_pairs_hook=_unique_object)
    if not isinstance(document, dict):
        raise ValueError("An environment document must be a JSON object")
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False,
    ).encode("ascii")


def canonical_hash(document):
    return hashlib.sha256(canonicalize(document)).hexdigest()
