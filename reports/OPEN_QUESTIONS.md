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

**Status** · Resolved on 2026-11-28 IST. The human lead approved option 1.
The fixed pool protocol is in ORRERY_SPEC §7.3.1.

**Question** · What evidence should let `split` and EXP-3 produce a confirmed
violation? Their witness is an assignment of traits and a bucket distribution.
G5 requires two oracles, and one identity reveals only one bucket outcome.

**Options**

1. Define an aggregate confirmation run that replays the same reproducible
   identity pool through both oracles and checks the measured denominator and
   tolerance.
2. Publish the symbolic split mismatch as an advisory finding and reserve
   confirmed violations for checks that can be replayed with one identity.

**Decision** · Use the fixed 1,000-identity, two-oracle protocol with the
predeclared denominator and tolerance. Incomplete replays remain UNKNOWN.

**Evidence** · [Split measure](../docs/COMPILER_PIPELINE.md#83-the-measure-for-split),
[Dual confirmation](../docs/ORRERY_SPEC.md#73-outcomes),
[Aggregate gate](aggregate-confirmation/gate.json), [Sidecar behavior](../sidecar/verify.py).

## Q3 · Deterministic proof certificate timing

**Status** · Resolved by the human lead. Option 1 was approved.

**Question** · Where should measured per-invariant wall-clock latency appear
when repeated runs must emit identical certificate bytes?

**Options**

1. Write the canonical proof certificate and its two oracle records as a stable
   artifact. Keep measured wall-clock latency in a companion run report.
2. Include deterministic work counts and solver budgets in the certificate
   timing field. Report measured wall-clock latency alongside the artifact.

**Decision** · Write the canonical proof certificate with both oracle records.
Record measured wall-clock latency in a companion run report. G8 compares the
certificate bytes across three live replays.

**Evidence** · [Certificate fields](../docs/MASTER_BLUEPRINT.md#65-proof-certificates),
[G8 criterion](../docs/MASTER_BLUEPRINT.md#8-verification-gates-g0g8),
[Three live denials](run-2026-11-28/g8-live-replays.json).

## Q4 · Z3 disagreement on a flag dependency cycle

**Status** · Resolved by the human lead. Option 2 was approved for the
submission. All six prior bounded F15 fixtures produced an unconfirmed
compiler-disagreement finding. A minimal SDK case has two feature flags,
two rules, and one synthetic trait. The engine, reference and interpreter
agree on the affected flag. Z3 selects the default state for it.

**Question** · Should the next compiler change implement and verify the
dependency-cycle path before the release candidate?

**Options**

1. Align Z3's dependency-cycle handling with the pinned evaluator and add
   the minimized case to the release differential.
2. Explicitly refuse the affected cyclic topology and define how that refusal
   is surfaced before revisiting support.

**Decision** · Refuse cyclic flag dependency graphs with the named reason
`circular-flag-dependency` and document the scope in the spec and README.
Implement engine-aligned cycle semantics after the hackathon.

**Evidence** · [Bounded results](run-2026-11-28/g4-bounded.json),
[Minimized differential](run-2026-11-28/g4-minimal-dependency.json),
[Flag dependencies](../docs/COMPILER_PIPELINE.md#713-flag-dependencies).
