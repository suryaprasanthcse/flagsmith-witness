# Open questions

## Q1 · Remove the two superseded abstraction rows

**Status** · Resolved on 2026-11-27 IST. The human lead approved option 1,
and the two superseded rows were removed from §11.

**Question** · Should the next spec edit remove the §11 rows about uncertain error
ordering and unconfirmed flag dependencies?

**Options**

1. Remove both rows and rely on §7.10 for error ordering, §7.13 for the measured
   flag dependency form, and §10.4 for the named refusals.
2. Keep the rows with a narrower scope if there are additional cases the human
   lead wants the compiler to abstract. Name those cases and their evidence.

**Recommendation** · Option 1. The new §7.10 requires exact reachability and
§7.13 defines `$.flags.<name>.enabled`. The two §11 rows still present the
pre-probe behavior.

**Evidence** · [Compiler pipeline §7.10](../docs/COMPILER_PIPELINE.md#710-rules-segments-and-error-propagation),
[§7.13](../docs/COMPILER_PIPELINE.md#713-flag-dependencies),
[§11](../docs/COMPILER_PIPELINE.md#11-abstraction-catalogue-and-soundness),
[F5 reference test](../orrery/reference/tests/test_findings.py),
[P-16 capture](../reports/s1/P-16.json).

## Q2 · Confirmation for aggregate split findings

**Status** · Open. The M2 denial used a single-identity invariant.

**Question** · What evidence should let `split` and EXP-3 produce a confirmed
violation? Their witness is an assignment of traits and a bucket distribution.
G5 requires two oracles, and one identity reveals only one bucket outcome.

**Options**

1. Define an aggregate confirmation run that replays the same reproducible
   identity pool through both oracles and checks the measured denominator and
   tolerance.
2. Publish the symbolic split mismatch as an advisory finding and reserve
   confirmed violations for checks that can be replayed with one identity.

**Recommendation** · Keep aggregate candidates at `UNKNOWN` until an aggregate
confirmation rule is approved. Use the bounded, bin-complete split fixture as
a starting point for option 1.

**Evidence** · [Split measure](../docs/COMPILER_PIPELINE.md#83-the-measure-for-split),
[Dual confirmation](../docs/ORRERY_SPEC.md#73-outcomes),
[Bounded G3 split fixture](wp09/g3-fixtures.json), [Sidecar behavior](../sidecar/verify.py).
