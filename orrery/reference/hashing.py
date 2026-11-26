"""Percentage bucketing (COMPILER_PIPELINE.md section 7.8)."""

import hashlib

from .values import text_of

_BUCKETS = 9999


def percentage(object_ids):
    """The bucket in [0, 100) for a list of ids joined with commas."""
    parts = [text_of(object_id) for object_id in object_ids]
    repeats = 1
    while True:
        digest = hashlib.md5(",".join(parts * repeats).encode("utf-8")).digest()
        value = (int.from_bytes(digest, "big") % _BUCKETS) / (_BUCKETS - 1) * 100
        # The top residue lands on exactly 100; hash again with the ids repeated.
        if value != 100:
            return value
        repeats += 1
