"""Outcomes the reference refuses to predict, each with a named reason.

Engine exceptions that are modelled (re.error, ZeroDivisionError and the like)
are not wrapped: the reference lets the same Python exception types propagate.
"""

from enum import StrEnum


class Reason(StrEnum):
    """Why there is no prediction. The compiler refuses the same inputs by the same names."""

    COMPOSITE_HASHING_DISABLED = "composite-hashing-disabled"
    CIRCULAR_FLAG_DEPENDENCY = "circular-flag-dependency"
    UNSUPPORTED_JSONPATH = "unsupported-jsonpath"
    UNMODELLED_CONTEXT_ROOT = "unmodelled-context-root"
    FLAG_METADATA = "flag-metadata"
    # A MODULO operand too large for a float, or an integer or ':semver' part with
    # more digits than Python converts (F4).
    INTEGER_OUT_OF_RANGE = "integer-out-of-range"


class Unsupported(Exception):
    """The input is outside the modelled scope, so no prediction is made."""

    def __init__(self, reason, detail):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


class CompositeKeyDisabled(Unsupported):
    """Lint L10: composite identity hashing is off (COMPILER_PIPELINE.md section 1)."""

    def __init__(self, detail):
        super().__init__(Reason.COMPOSITE_HASHING_DISABLED, detail)
