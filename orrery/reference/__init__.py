"""Oracle O-R: an executable reference evaluator (ORRERY_SPEC.md section 3).

Independent of the engine, the SDK and the compiler.
"""

from .errors import CompositeKeyDisabled, Reason, Unsupported
from .evaluator import Flag, Result, evaluate

__all__ = ("CompositeKeyDisabled", "Flag", "Reason", "Result", "Unsupported", "evaluate")
