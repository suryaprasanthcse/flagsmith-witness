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
