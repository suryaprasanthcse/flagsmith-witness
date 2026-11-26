"""Outcomes the reference refuses to predict.

Engine exceptions (re.error, ZeroDivisionError and the like) are not wrapped: the
reference lets the same Python exception types propagate.
"""


class Unsupported(Exception):
    """The input is outside the modelled scope, so no prediction is made."""


class CompositeKeyDisabled(Unsupported):
    """Lint L10: composite identity hashing is off (COMPILER_PIPELINE.md section 1)."""
