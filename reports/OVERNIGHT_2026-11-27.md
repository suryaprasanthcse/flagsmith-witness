# WITNESS overnight run · 2026-11-27 IST

Step A and all six scheduled Step B work packages reached their exit gates.
`dev` received the WP04 merge. WP02, WP03, WP05, WP06, WP07 and WP16 are in
their own worktrees for the verifier.

## Step A

| Step | Status | Branch and commit | Measured result |
|---|---|---|---|
| A1 · Approved WP04 decisions | Passed | `codex/wp04` · `dac1ffe` | 180 reference tests passed. S1 replay agreed on 65 of 67 cases, with 2 named composite-hashing refusals and 0 disagreements. The interim random replay agreed on 101,015 of 102,000 cases, with 985 named integer-range refusals and 0 disagreements. [S1 replay](overnight/wp04/parity_s1.json) · [Random replay](overnight/wp04/parity_random.json) · [Disagreements](overnight/wp04/disagreements.json) |
| A2 · Merge WP04 | Done | `dev` · `bbb94c7` | No-fast-forward merge with parents `faf460e` and `dac1ffe`. |

The spec commit applies F5–F9 and the P-16 dependency correction. It defines
`raises` as its own query outcome and makes it a violation only for
`always`. `never`, `split` and the EXP checks record **evaluation can raise**
with a witness. L17 flags configured digit runs longer than 4,300 digits
while the compiler continues to model them. [WP04 recommendations](../reports/wp04/WP04_REPORT.md)
· [Compiler spec](../docs/COMPILER_PIPELINE.md)

The F6 probe confirmed HTTP 200 from the SDK document endpoint. A stored null
reached the SDK document as JSON null and mapped to an empty string in API
evaluation. The admin segment serializer stored the string `"None"` for
both an omitted value and explicit JSON null in that fixture. The same pinned
serializer rejected a 4,301-digit value under its default 1,000-character
limit. Other write paths and non-default limits are [unmeasured].
[F6 probe evidence](../reports/wp04/probes/F6.json)

## Step B

| Work package | Status | Branch · commit · parent | Exit gate and evidence |
|---|---|---|---|
| WP02 · Extractor | Passed | `codex/wp02` · `e05dabc` · `bbb94c7` | 7 of 7 live round-trip checks passed, and 190 tests passed in the branch suite. HTTP and CLI v2.0.0 agreed with the committed transaction snapshot. The in-transaction mapper saw a proposed write, concurrent HTTP saw committed state, and rollback restored the original document. [Live checks](../reports/wp02/roundtrip.json) · [Round-trip tests](../compiler/tests/test_extractor.py) |
| WP03 · IR and canonicalizer | Passed | `codex/wp03` · `04d778e` · `e05dabc` | 17 focused checks passed, including 15 canonicalization tests. The full branch suite passed 207 tests. [Canonical hash tests](../compiler/tests/test_canonical.py) · [IR tests](../compiler/tests/test_ir.py) |
| WP06 · Comparisons, containment, IN and presence | Passed | `codex/wp06` · `200ae43` · `04d778e` | G1 SDK smoke compared 10,000 cases across 11 operators in 5.844 s. The interpreter, Z3 substitution, reference and engine agreed on all cases, including 181 raising evaluations. Zero refusals or disagreements. The branch suite passed 225 tests. [Smoke report](../reports/wp06/g1-smoke.json) |
| WP05 · Grammar generator | Passed | `codex/wp05` · `f19dc04` · `04d778e` | Coverage run generated 5,200 documents and 104,000 SDK evaluations in 30.587 s. It reached 125 of 210 cells, covering all 125 cells classified as reachable. Each of the five split, variant and rehash boundary categories had 19 verified hits. The three grammar tests passed. [Coverage report](../reports/wp05/coverage.json) |
| WP16 · Orrery harness skeleton | Passed | `codex/wp16` · `961406f` · `f19dc04` | 12 harness self-tests passed. They exercised timeout cleanup and restart, G1 thresholds, typed-output triage, minimization and missing-adapter reporting. The full branch suite passed 222 tests. [Harness self-tests](../orrery/test_harness.py) |
| WP07 · REGEX, MODULO, percentage split and SemVer | Passed | `codex/wp07` · `6a38b6d` · `200ae43` | G1 SDK smoke compared 10,000 extended cases in 15.797 s, and replayed all 10,000 WP06 cases in 6.852 s. Both comparisons had 0 disagreements and 0 refusals. The extended smoke included 280 raising evaluations. All 36 focused tests and all 261 branch tests passed. [Extended smoke](../reports/wp07/g1-extended.json) · [WP06 replay](../reports/wp07/g1-wp06-regressions.json) |

WP02's initial transaction comparison differed only in `updated_at`. The
extractor now uses the pinned endpoint's Pydantic renderer and document
queryset on the transaction's connection. The final round trip passed all
seven assertions. The CLI binary was checked against the release asset digest.
[Live round-trip evidence](../reports/wp02/roundtrip.json)
· [Flagsmith CLI v2.0.0](https://github.com/Flagsmith/flagsmith-cli/releases/tag/v2.0.0)

The compiler smoke runs use one condition per environment. They bind abstract
atoms on concrete inputs where the specs call for abstraction. The 10,000-case
WP06 corpus included 150 cases whose condition has an out-of-alphabet string
branch. Full rule, output and override compilation is WP08.
[WP06 smoke](../reports/wp06/g1-smoke.json)
· [WP07 compiler interface](../compiler/README.md)

## Gate totals and remaining measurements

- **G0 passed on the WP05 grammar.** O-R and O-E agreed on 103,997 generated
  SDK evaluations. The other 3 were `integer-out-of-range` refusals
  (0.0029% of 104,000), excluded from the comparison count.
  [G0 and coverage evidence](../reports/wp05/coverage.json)
- **G1 smoke passed for WP06 and WP07.** The 1,000,000-case release gate and
  its per-cell coverage targets are [unmeasured].
- **G2, G3, G4, G5, G6, G7 and G8** are [unmeasured] in this run. WP02
  measured live extraction and rollback. WP16 measured the harness using
  self-test adapters.

Measurements used Python 3.12.14, flagsmith-engine 11.1.2 and the Python SDK
6.7.0. The compiler smokes used Z3 4.15.4. The live probes used the pinned
Flagsmith 2.295.2 image.

## Open questions and next steps

No gate is blocked. Two §11 abstraction rows still describe the pre-probe
specification. The follow-up records the conflicting sections, options and
recommendation. [Open questions](OPEN_QUESTIONS.md)

The verifier can review and merge the independent WP branches in dependency
order. The next compiler package is WP08. The API-path reference follow-up
and live differential runs remain [unmeasured].

## Cleanup

The run's only Compose project, `flagsmith-witness-overnight-20261127`,
used loopback port 18127. `docker compose down` removed its containers and
network. `docker ps` and `docker ps -a` showed zero containers for the
project. One project volume was retained. The remaining running containers
were the seven pre-existing Switchyard containers. All execution sessions
opened for the run had exited. [Docker cleanup evidence](overnight/docker-cleanup.json)
