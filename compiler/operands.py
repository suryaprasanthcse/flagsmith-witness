"""The condition operand domain described in COMPILER_PIPELINE §§5–7."""

import ctypes
import re
import struct
from dataclasses import dataclass
from enum import IntEnum

import z3

MAX_CODE_POINT = 0x2FFFF
_INTEGER = re.compile(r"-?[0-9]+")
_DECIMAL = re.compile(r"-?[0-9]+\.[0-9]+")


class Kind(IntEnum):
    MISSING = 0
    STRING = 1
    INTEGER = 2
    FLOAT = 3
    BOOL = 4


class UnsupportedOperand(ValueError):
    """An input for which the compiler does not predict an outcome."""


def normalize(raw, path):
    if path == "sdk" and isinstance(raw, dict):
        raw = raw["value"]
    if isinstance(raw, str):
        if _INTEGER.fullmatch(raw):
            try:
                return Kind.INTEGER, int(raw)
            except ValueError:
                raise UnsupportedOperand("integer-out-of-range") from None
        if _DECIMAL.fullmatch(raw):
            return Kind.FLOAT, float(raw)
    if raw is None:
        return Kind.MISSING, None
    if isinstance(raw, bool):
        return Kind.BOOL, raw
    if isinstance(raw, int):
        return Kind.INTEGER, raw
    if isinstance(raw, float):
        return Kind.FLOAT, raw
    return Kind.STRING, str(raw)


def string_term(text):
    """Use code points directly so backslashes and NUL remain literal."""
    code_points = (ctypes.c_uint * len(text))(*(min(ord(char), MAX_CODE_POINT) for char in text))
    context = z3.main_ctx()
    return z3.SeqRef(z3.Z3_mk_u32string(context.ref(), len(text), code_points), context)


def float_term(value):
    bits = int.from_bytes(struct.pack(">d", value), "big")
    return z3.fpBVToFP(z3.BitVecVal(bits, 64), z3.Float64())


@dataclass(frozen=True)
class Operand:
    tag: z3.ArithRef
    string: z3.SeqRef
    integer: z3.ArithRef
    floating: z3.FPRef
    boolean: z3.BoolRef

    @classmethod
    def fresh(cls, name="trait"):
        return cls(
            z3.Int(f"{name}.kind"),
            z3.String(f"{name}.string"),
            z3.Int(f"{name}.int"),
            z3.FP(f"{name}.float", z3.Float64()),
            z3.Bool(f"{name}.bool"),
        )

    def domain(self):
        digits = z3.Plus(z3.Range("0", "9"))
        prefix = z3.Concat(z3.Option(z3.Re("-")), digits)
        numeric = z3.Union(prefix, z3.Concat(prefix, z3.Re("."), digits))
        return z3.And(
            self.tag >= Kind.MISSING, self.tag <= Kind.BOOL,
            z3.Implies(self.tag == Kind.STRING, z3.Not(z3.InRe(self.string, numeric))),
        )

    def bind(self, kind, value):
        bindings = [(self.tag, z3.IntVal(kind))]
        if kind == Kind.STRING:
            bindings.append((self.string, string_term(value)))
        elif kind == Kind.INTEGER:
            bindings.append((self.integer, z3.IntVal(value)))
        elif kind == Kind.FLOAT:
            bindings.append((self.floating, float_term(value)))
        elif kind == Kind.BOOL:
            bindings.append((self.boolean, z3.BoolVal(value)))
        return bindings
