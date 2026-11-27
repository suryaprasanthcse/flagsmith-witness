# The Orrery — Differential Fuzzing, Witness Synthesis and Confirmation

*Specification of WITNESS's verification engine*

| Field | Value |
|---|---|
| Status | Pre-event planning notes, written 2026-11-23. The hackathon starts 2026-11-26 08:00 IST. Rule 04 permits ideas, notes, sketches and research before the start; main coding and design work begins after it `[docs]`. This document contains no executable code. |
| Parent document | [MASTER_BLUEPRINT.md](MASTER_BLUEPRINT.md) |
| Companion | [COMPILER_PIPELINE.md](COMPILER_PIPELINE.md) — the encoding this engine tests |
| Gates owned | G1, G2, G3, G4, G7; supports G0 and G5 (MASTER_BLUEPRINT.md §8) |

> **Evidence tags.** `[docs]` — stated in official Flagsmith or hackathon documentation, read 2026-11-23. `[code]` — observed by reading source on the default branches of `Flagsmith/flagsmith`, `Flagsmith/flagsmith-engine` and `Flagsmith/flagsmith-common` on 2026-11-23; not executed, and not yet checked against the pinned release (spike S1 re-verifies every `[code]` item). `[unmeasured]` — a target, estimate, hypothesis or behaviour not yet measured or verified in this project. Untagged statements are design decisions of this project.

## Contents

1. Purpose and the three orbits
2. Ground truth and discrepancy policy
3. Oracles
4. Generator
5. Continuous fuzz loop (G1)
6. Witness synthesizer
7. Dual confirmation and refinement
8. Delta-debugging minimizer
9. Planted-fault benchmark (G4, G7)
10. Small-scope exhaustive checker (G3)
11. Live API orbit (G2)
12. Artifacts and reports
13. Interfaces with other components
14. Risks and limitations
15. References

---

## 1. Purpose and the three orbits

The Orrery keeps WITNESS's model of Flagsmith aligned with Flagsmith itself. It places two ground truths — flagsmith-engine running in-process, and the live self-hosted Flagsmith API — next to the compiler, and checks them against each other continuously. It has three parts, called orbits:

| Orbit | Job | Gates | When it runs |
|---|---|---|---|
| Differential fuzz orbit | Generate edge-case configurations and identities; compare the compiled Z3 encoding with flagsmith-engine; shrink any discrepancy to a minimal regression case | G1 (supports G0) | Continuously during the build; a smoke run per commit; a full run nightly |
| Witness and confirmation orbit | Turn a solver model into a concrete identity and confirm it through two oracles before any VIOLATED verdict is emitted; run the live-API differential | G2, G5 | On every candidate violation in production; G2 daily |
| Planted-fault orbit | Measure detection recall and proof latency on 200 realistic misconfigurations and 50 clean controls; run the small-scope exhaustive check | G3, G4, G7 | Daily and on each release candidate |

The witness and confirmation code is the same code the save-time gate, CLI and watcher use in production. The Orrery exercises it at volume.

---

## 2. Ground truth and discrepancy policy

When sources disagree, they rank as follows:

1. **Deployed API behaviour** on the pinned image — what clients using remote evaluation receive.
2. **flagsmith-engine at the pinned version, with SDK-style context mapping** — what Python clients using local evaluation receive.
3. **The reference specification** (G0) — an independent reading of the source, used to triangulate.
4. **The compiler's encoding** — must match source 2, and source 1 wherever the two paths agree.

| Disagreement | Classification | Action |
|---|---|---|
| Compiler ≠ engine (same path, same input) | Compiler defect | Blocking. Minimize (§8), add to the regression corpus, fix before merging. |
| Engine with SDK mapping ≠ API, on the same document and input | Platform divergence (local versus remote) | Record a minimized case. For composite-hashing environments, use the compiler's path parameter (COMPILER_PIPELINE.md §5.3). With composite hashing disabled, report L10 and skip symbolic analysis. [P-11](../reports/s1/P-11.json) |
| Reference specification ≠ engine | Reference-spec defect, or a version mismatch | Fix the reference specification, or correct the pin |
| The same oracle gives different answers on repeated runs | Environment defect (caching or state) | Investigate; G2 runs with caches disabled (§11) |

Known platform divergence: an identity override on `"007"`, `"1.50"` or `"-0"` applies on the API and not under SDK mapping (COMPILER_PIPELINE.md §7.12). [F2](../reports/wp04/probes/F2.json)

---

## 3. Oracles

| Oracle | What it is | Path | Used by |
|---|---|---|---|
| O-C | The compiler's encoding, evaluated on a concrete input | SDK or API (path parameter) | G1, G3, G4 |
| O-E | flagsmith-engine in-process at the pinned version; context built from the environment document with SDK-style mapping | SDK | G0, G1, G3; Oracle A |
| O-A | The live self-hosted API over HTTP: `POST /api/v1/identities/` with `transient: true` | API, committed state | G2; Oracle B outside save time |
| O-T | The API's own evaluation service (`api/evaluation/services.py` `[code]`), called inside the gate's transaction on an unsaved identity | API, uncommitted state | Oracle B at save time |
| O-R | The reference specification (G0) | SDK for now; the API path is a follow-up after the extractor (MASTER_BLUEPRINT.md §10.2) | Triangulation |

**O-R refusals.** O-R makes no prediction for some inputs and names why: `composite-hashing-disabled`, `circular-flag-dependency`, `unsupported-jsonpath`, `unmodelled-context-root`, `flag-metadata` and `integer-out-of-range` (COMPILER_PIPELINE.md §10.4). Refused cases are counted by name and reported with the refusal rate per name. An `integer-out-of-range` refusal counts as a disagreement unless O-E raises `OverflowError` or `ValueError`, or `semver` hits Python's digit limit while converting a trait operand. A case where that trait conversion hits the limit and O-R does not refuse is also a disagreement. Oversized configured constants are modeled and flagged by L17.

**O-C has two evaluation modes.**

- *IR interpreter.* Fast; used as a pre-filter and for coverage feedback.
- *Z3 substitution.* Authoritative for G1. Every input variable is fixed to the case's concrete value. The check passes when the formula is satisfiable with exactly the engine's outputs, and unsatisfiable with any other outputs — that is, the encoding is functional at that input.
- The two modes are also compared with each other; a mismatch between them is itself a compiler defect.

**O-E** uses the mapping the Python SDK uses for local evaluation, built on `flag_engine.context.mappers` `[code]`. The exact entry point is fixed in S1 after reading the pinned SDK `[unmeasured]`.

**O-A** uses transient identities. The identities serializer has `transient = BooleanField(default=False)`; with `transient: true` the API does not persist the incoming data but still loads stored overrides and traits `[code]`. Per-trait `transient` flags also exist `[code]`. For GET requests, any non-empty `transient` query value — including `"false"` — is treated as true `[code]`; WITNESS therefore uses POST.

**O-T** exists because at save time the change is still uncommitted, so the HTTP API cannot see it. O-T runs the API's evaluation code inside the same transaction, so it sees the proposed state. Feasibility is checked in S2 `[unmeasured]`.

**Comparing outputs.**

- Each feature is compared on its enabled state (boolean), its value (JSON type and value) and its variant key.
- Reason strings are compared by class only — TARGETING_MATCH, SPLIT, DEFAULT, STATIC or ERROR — because they embed segment names and weights `[code]`.
- Features hidden on the API path by `hide_disabled_flags` or `hide_server_key_only` `[code]` are excluded from the comparison and noted in the case record.

---

## 4. Generator

### 4.1 What is generated

Each case is an environment document plus K identities (default K = 20). Default size limits per document, all tunable:

| Element | Range |
|---|---|
| Features | 1–12, of types boolean, string, integer, float and multivariate |
| Variants per multivariate feature | 0–5, with weight sums below, equal to and above 100 |
| Segments | 0–10 |
| Rule depth / fan-out | At most 3 / at most 4; types ALL, ANY, NONE; empty rules included |
| Conditions per rule | 0–5 |
| Segment overrides per feature | 0–6, with tied and missing priorities included |
| Identity overrides | 0–5 |
| Experiment system segments | 0–1, with a frozen audience subtree in the rollout segment. Exercise API and Python SDK local assignment (MASTER_BLUEPRINT.md B12). [P-12](../reports/s1/P-12.json) |
| Flag dependencies | Acyclic dependencies using `$.flags.<name>.enabled`. [P-16](../reports/s1/P-16.json) |
| Traits per identity | 0–6 keys: referenced keys, including keys named like `$.` context paths, plus unreferenced noise keys |

Two generation modes are mixed: 70% realistic templates (plans, countries, app versions, email domains, tenant ids, percentage rollouts) and 30% adversarial tokens from §4.2.

### 4.2 Edge-token catalogue

| Category | Example tokens | What they exercise |
|---|---|---|
| Number-like strings | `"10"`, `"-0"`, `"007"`, `"1.50"`, `"+5"`, `"1e5"`, `" 5"`, `"5 "`, `"10\n"`, `"1_000"`, `"٣"` (an Arabic-Indic digit) | Normalization of trait strings (P-07); parsing of condition constants |
| Boolean-like strings | `"true"`, `"True"`, `"TRUE"`, `"false"`, `"False"`, `"FALSE"`, `"0"`, `"1"`, `""` | Boolean casting (P-02) |
| Semver-like strings | `"1.2.3"`, `"10.2.1"`, `"1.2.3-rc.1"`, `"1.2.3+build.5"`, `"1.2"`, `"v1.2.3"`, `"01.2.3"` | Lexicographic order; the `:semver` suffix (P-01, P-14) |
| Emails and domains | `"x@acme.com"`, `"x@acme.com.evil.io"`, `"X@ACME.COM"`, `"x@sub.acme.com"` | Prefix-anchored REGEX (P-03) |
| CSV-like condition values | `"US,UK"`, `"US, UK"`, `" US"`, `"US,"`, `","`, `"a,,b"` | IN splitting without trimming (P-04) |
| JSON-like condition values | `["a","b"]`, `[1,2]`, `[true]`, `[[1]]`, `[`, `[]` | IN member stringification, integer operand conversion, and CSV fallback. [P-04](../reports/s1/P-04.json) |
| Regex patterns | Anchored and unanchored; `$` before a trailing newline; classes; quantifiers; lookahead; backreferences; invalid (`[`); catastrophic (`(a+)+$`) | REGEX translation, abstraction paths, invalid patterns (P-10); catastrophic patterns only under the timeout in §5.4 |
| MODULO values | `"2\|0"`, `"2.5\|0.5"`, `"-3\|1"`, `"0\|0"`, `"a\|b"`, `"2"` | MODULO parsing and arithmetic (P-13) |
| PERCENTAGE_SPLIT values | `"0"`, `"100"`, `"33.333"`, `"50"`, `"-1"`, `"abc"`, and boundary values derived from the bucket grid (COMPILER_PIPELINE.md §7.8) | Thresholds and boundaries (P-15) |
| Unicode | NFC versus NFD forms, combining marks, right-to-left text, emoji, astral-plane characters, code points above the Z3 alphabet's maximum | String ordering and the Z3 alphabet (COMPILER_PIPELINE.md §5.4) |
| Integers | 0, ±1, 2³¹, 2⁵³, 2⁵³+1, 2⁶³, very large values | Integer versus float precision in MODULO and comparisons |
| Floats | 0.0, −0.0, 0.1, 1e16, 1e308, 5e−324 | Float comparisons; `str()` of floats in REGEX |
| JSON edge values | `null` trait values, `NaN` / `Infinity` tokens, nested objects or arrays as trait values | Ingestion and mapping (P-18) |
| Properties | Trait keys with Unicode and spaces; the empty property (legacy identity key for PERCENTAGE_SPLIT); `$.identity.key`, `$.identity.identifier`, unknown `$.` paths | Context-path properties (P-15, P-16) |
| Identifiers | ASCII, Unicode, identifiers containing commas, very long identifiers | Hash inputs |

The hash input is the ids joined with `","` `[code]`, so an identifier containing commas can produce the same hash input as a different tuple of ids. This is deterministic, and it is reproduced exactly because WITNESS calls the engine's own hash function.

### 4.3 Coverage-guided scheduling

- **Coverage cells:** operator (14) × trait kind (string, integer, float, boolean, missing) × outcome (true, false, error) = 210 cells. Additional cells: the semver suffix; rule type × emptiness; tied versus distinct priorities; hits on variant boundaries; hits on PERCENTAGE_SPLIT boundaries; normalization cases per path.
- **Scheduling:** a simple bandit raises the sampling weight of cells that are uncovered or recently divergent.
- **Targets:** every reachable cell hit at least 1,000 times per full G1 run `[unmeasured]`. Unreachable cells are documented — for example, CONTAINS on an integer trait is always false `[code]`.

### 4.4 Bucket-boundary targeting

- For each multivariate boundary and PERCENTAGE_SPLIT threshold, search for identifiers whose residue lands exactly at the boundary: the last residue inside the interval and the first residue outside it. COMPILER_PIPELINE.md §7.8–7.9 define the exact integer bounds.
- **Rehash case:** identifiers whose first MD5 residue mod 9999 equals 9998, which forces the engine's second hash iteration `[code]`. They are found by search; the probability is about 1 in 9999 per try.

### 4.5 Determinism

- Every case can be reproduced from (generator version, seed, index). A counter-based pseudo-random generator is chosen after the start.
- Corpus snapshots are hashed and stored with their reports.

---

## 5. Continuous fuzz loop (G1)

### 5.1 Pipeline

1. Generate a document and K identities.
2. Canonicalize the document and compile it once; compiled bundles are cached by canonical hash.
3. For each identity, evaluate with the O-C interpreter, then O-E, then O-C Z3 substitution.
4. Compare. Agreement records coverage; disagreement goes to triage (§5.3).

```text
           +--------- Generator (seeded, coverage-guided) <------------+
           |                                                           |
           v                                                           | coverage
   case = (document, identity, traits)                                 | feedback
           |---> O-C  compiler: IR interpreter, then Z3 substitution   |
           |---> O-E  flagsmith-engine in-process (SDK mapping)        |
           +---> O-A  live API, transient identity (G2 subset only)    |
                        |                                              |
                   comparator --+-- agree ---------------------------->+
                                +-- disagree --> minimizer --> regression corpus
```

### 5.2 Volume, throughput and schedules

- A full G1 run is 1,000,000 cases — for example 50,000 documents × 20 identities `[unmeasured: final split]`.
- **Throughput target:** a full run in under 2 hours on the local CPU with 4–8 worker processes `[unmeasured]`. Z3 substitution is expected to dominate the cost `[unmeasured]`. The GPU is not used.
- **Schedules:**
  - a 10,000-case smoke run on every compiler commit (target at most 5 minutes `[unmeasured]`);
  - a full run every night;
  - a full run on the frozen release candidate, which the gate requires.
- **Pass criterion:** zero compiler defects (compiler ≠ engine) in the full run on the release candidate.

### 5.3 Triage

- Deduplicate by signature: the operators involved, the trait kinds, and the mismatch type (enabled, value, variant or error).
- Minimize each new signature (§8).
- Add the minimized case to the regression corpus, which runs in full on every commit.
- Block compiler merges while any compiler-defect signature is open.

### 5.4 Sandboxing

- Each worker evaluates the engine under a per-case wall-clock limit enforced at process level, which contains catastrophic regex backtracking.
- A timeout is recorded as the outcome `engine-timeout`. It is excluded from the equality check, counted, reported, and fed to lint L11 (COMPILER_PIPELINE.md §12).
- For an invalid pattern, the engine's behaviour is recorded as the outcome `error` (P-10), and the compiler must predict `error` for the same input.

---

## 6. Witness synthesizer

### 6.1 Input

The input comes from compiler extraction (COMPILER_PIPELINE.md §10.1):

- A typed trait assignment: for each referenced key, its kind (missing, string, integer, float or boolean) and its value.
- Hash-site requirements: for each site σ (a segment key or a value-source hashing seed, plus the hashed source), an allowed set R_σ of residues in {0, …, 9997}, given as a union of integer intervals.
- String constraints on the identifier or the identity key, when conditions reference `$.identity.identifier` or `$.identity.key`.
- Traits named like `$.` paths are ordinary trait assignments. A witness sets one only as COMPILER_PIPELINE.md §8.8 allows, and `$.identity.*` string constraints apply to the trait when one is set.
- The evaluation path (API or SDK) and the environment key used to form the composite identity key. Environments with composite hashing disabled produce L10 before synthesis. [P-11](../reports/s1/P-11.json)

### 6.2 Step 1 — render traits

| Kind | API path | SDK path |
|---|---|---|
| Missing | Key omitted | Key omitted |
| Integer | JSON number | JSON number |
| Float | JSON number in a representation that round-trips exactly | Same |
| Boolean | JSON `true` / `false` | Same |
| String | JSON string outside the converted numeric language | Same |

Map the rendered JSON back through operand normalization and check that it equals the typed assignment. Both paths convert the same full-match numeric strings, which the compiler excludes from the Str kind (COMPILER_PIPELINE.md §6.1). [P-07](../reports/s1/P-07.json)

### 6.3 Step 2 — identifier search

- **Identity key.** Compute `"{env_key}_{identifier}"` for both paths. When composite hashing is disabled, the API can use the database ID of a stored identity even for `transient: true`, or the bare identifier for a new identity. The local paths still use the composite key. Treat this mode as the L10 finding. [P-11](../reports/s1/P-11.json)
- **Candidate identifiers.**
  - By default, `w-<counter in base 36>`, with an optional user prefix.
  - When string constraints apply, variations of the solver's identifier that keep those constraints, with further solver models obtained through blocking clauses when needed.
- **Acceptance.** For each candidate, compute every site's residue with the engine's own hash function, and accept the first candidate whose residues all fall in their R_σ. Using the engine's function inherits its exact behaviour, including the rehash when the first residue is 9998 `[code]`.
- **Cost.** Expected trials ≈ ∏_σ (9998 / |R_σ|).
- **Budget.** 2 × 10⁶ trials per witness by default `[unmeasured: wall-clock cost]`. If the expected number of trials exceeds the budget, the verdict is UNKNOWN (reason: concretization), never VIOLATED.

### 6.4 Trait-sourced hash sites

When PERCENTAGE_SPLIT reads a trait instead of the identity key, the residue depends on `str(operand)` after trait normalization. The synthesizer then searches trait values that the other constraints allow through fresh solver models with blocking clauses or by varying the unconstrained parts of a string. [F8](../orrery/reference/tests/test_findings.py)

### 6.5 Output

A witness record contains:

- the identifier and the trait JSON exactly as sent;
- the outputs the model expects;
- the residue for each site;
- the path;
- the label **via context-path trait (F3)**, when it sets a `$.`-named trait;
- search statistics.

---

## 7. Dual confirmation and refinement

### 7.1 Oracles by mode

| Mode | Oracle A | Oracle B |
|---|---|---|
| Save time (gate) | O-E on the AFTER document, in the sidecar | O-T, inside the gate's transaction |
| Committed state (CLI, watcher, CI with live access) | O-E on the fetched document | O-A over HTTP |
| Offline (CLI on a document file) | O-E | Not available. The verdict is UNKNOWN (reason: Oracle B unavailable), with the witness confirmed by Oracle A attached. |

### 7.2 Evaluation paths

Each invariant names the evaluation paths it covers, through its `paths` field: `api` by default, `sdk`, or both (MASTER_BLUEPRINT.md §5.2).

| Setting | Compiler semantics | Authoritative oracle | Cross-check |
|---|---|---|---|
| `api` | API path | Oracle B (Flagsmith's own API code: the deployed behaviour) | Oracle A |
| `sdk` | SDK path | Oracle A (flagsmith-engine with SDK-style mapping) | Oracle B |

If P-07 shows that the two paths agree, the two settings are equivalent.

### 7.3 Outcomes

| Oracle A | Oracle B | Verdict | Notes |
|---|---|---|---|
| Violates | Violates | VIOLATED | Emitted with both confirmation records |
| Does not violate | (not run) | Refine (§7.4) or compiler defect | If no abstraction was involved, the encoding disagrees with the engine: record a G1 regression case; the verdict for this run is UNKNOWN |
| Violates | Does not violate | DIVERGENT | A local-versus-remote (or engine-versus-API) difference for this identity; reported as a platform finding; never blocks |
| The oracle itself fails | — | UNKNOWN | Reason recorded |

Both oracles receive the witness's traits, including `$.`-named ones. A VIOLATED record keeps the label of §6.5.

Every query can return the outcome `raises` with its witness and exception class (COMPILER_PIPELINE.md §8.1). It is a violation for `always` and the separate lint **evaluation can raise** for `never`, `split` and EXP checks. Both oracles must raise to confirm the outcome. O-E and O-T give the class, and O-A shows HTTP 500.

#### 7.3.1 Aggregate split and EXP-3 confirmation

- **Pool.** Use exactly 1,000 distinct transient identities with the candidate's fixed, rendered trait assignment. Partition the 9,998-point grid into 1,000 bins by `floor(1000 × residue / 9998)`. Use the default payload's hashing seed for `split`, or the materialized rollout override's payload seed for EXP-3, as the pool's anchor. Search `w-aggregate-v1-<decimal counter>` from 0 through 249,999. Take the first non-stored identifier in each bin and replay in ascending bin order. Both oracles receive the same pool and traits. A missing bin or an unavailable composite key gives UNKNOWN. The pool digest and anchor are recorded before replay.
- **Denominator.** For `split`, use all pool identities that return normally and satisfy the invariant's `within` predicate (default true). For EXP-3, use all pool identities that return normally and whose winning payload is the materialized override of the specified experiment. Establish winning override from the evaluator's experiment enrollment metadata and experiment ID. Control counts if the rollout override won but selected no variant. Require at least 100 denominator members, with the same membership in both oracles. An evaluation that raises is excluded by both and recorded as L18. An oracle failure or missing required observation gives UNKNOWN. Membership or assignment differences give DIVERGENT.
- **Tolerance.** Freeze the expected weights and the invariant's configured tolerance in percentage points before either replay. EXP-3 uses 0.5 percentage points unless the experiment check explicitly supplies a tolerance before replay. Compare using exact rational counts. Both oracles must show the same variant outside tolerance in the same direction, using a strict greater-than comparison. Matching observations within tolerance leave the candidate unconfirmed. The finite pool confirms only the observed mismatch on those identities.
- **Gate.** Replay a drifted configuration and a clean negative control for each query kind. Each drifted candidate must confirm with two observations. Each negative control must remain unconfirmed. Keep refusals and divergences in the evidence. Save-time replay uses O-T within the existing transaction and gate budget. Committed-state replay uses O-A. An incomplete replay cannot confirm.

### 7.4 Refinement loop (CEGAR)

- If Oracle A refutes a candidate whose model relied on an abstraction (COMPILER_PIPELINE.md §11), add a lemma from the concrete evaluation — for example, "for the string s₀, the abstract REGEX atom equals its real value" — and solve again.
- At most 8 refinement rounds per invariant by default `[unmeasured]`. When they are exhausted, the verdict is UNKNOWN (reason: abstraction).

### 7.5 What "zero false positives" means, and what it does not

- VIOLATED is emitted only when both oracles reproduce the violation for the same concrete identity. A false VIOLATED would require both oracles to be wrong in the same way. On the API path, Oracle B is Flagsmith's own evaluation code, so its output is the deployed behaviour by definition.
- This does **not** bound false negatives (missed violations) or wrong PROVED verdicts. Those depend on encoding fidelity and on the soundness of the abstractions, which G1, G3 and G4 measure.

---

## 8. Delta-debugging minimizer

### 8.1 Input and predicate

- Input: a failing case (document, identity, traits) and its signature.
- Predicate: the same oracles still disagree, with the same signature.

### 8.2 Reduction passes

Passes are hierarchical and repeated until nothing changes:

1. Remove features outside the mismatch's cone of influence.
2. Remove segments, then overrides, then identity overrides.
3. Collapse rule trees: replace a rule by one of its children; drop conditions; drop sub-rules.
4. Simplify condition values and traits: shorten strings; replace values with a canonical edge token of the same class; move numbers towards 0.
5. Remove traits.
6. Simplify the identifier while keeping its residues in the same intervals (re-search with §6.3).

Each pass removes chunks of the list it targets, ddmin-style.

### 8.3 Output and guarantees

- The result is 1-minimal with respect to the passes: no single remaining removal step preserves the failure. It comes with a one-line summary.
- Budget: 2,000 predicate evaluations per case by default `[unmeasured]`.
- Minimized cases are stored with their signatures in the regression corpus.

---

## 9. Planted-fault benchmark (G4, G7)

### 9.1 Base projects

| Id | Domain | Main features |
|---|---|---|
| BP1 | E-commerce checkout | New checkout, payments service, country rollout |
| BP2 | B2B SaaS plans | Plan tiers, seat counts, enterprise-only features |
| BP3 | Mobile app versions | `app_version` gating with and without `:semver`; platform |
| BP4 | Internal tools | Staff email domains, admin panel |
| BP5 | EU compliance | Country lists, consent traits |
| BP6 | Experiments | System rollout segment, audience rules, competing overrides |
| BP7 | Gradual rollouts | Percentage splits, ring deployments |
| BP8 | Multi-tenant | Tenant id lists, MODULO sharding |

Each base project has an invariant set written in the DSL (MASTER_BLUEPRINT.md §5).

### 9.2 Fault taxonomy — 200 faulted configurations

| Id | Fault | Count | Related behaviour |
|---|---|---|---|
| F01 | Regex missing its end anchor | 16 | B3 |
| F02 | IN list written with spaces after the commas | 16 | B4 |
| F03 | Boolean condition value in non-canonical case (`"FALSE"`) | 12 | B2 |
| F04 | Version compared without `:semver` | 16 | B1 |
| F05 | NOT_EQUAL or NOT_CONTAINS on an optional trait | 12 | B5 |
| F06 | Boundary operator swap (`>` versus `>=`, `<` versus `<=`) | 16 | — |
| F07 | Priority swap, or a tie, between overlapping segment overrides | 16 | B9 |
| F08 | Variant weight drift (sum ≠ 100, wrong order) | 12 | B11 |
| F09 | PERCENTAGE_SPLIT boundary error, or overlapping rollouts | 12 | P-15 |
| F10 | Empty rule, or empty NONE rule, matching everything | 8 | B8 |
| F11 | Type confusion from shared normalization of number-like strings | 12 | B7 · [P-07](../reports/s1/P-07.json) |
| F12 | Identity override that contradicts an invariant | 8 | — |
| F13 | Experiment enrolment carved out by a higher-priority override | 12 | B12, EXP-1 |
| F14 | Unsatisfiable segment that makes an override dead | 8 | Lint L9 |
| F15 | Flag-dependency cycle | 6 | ERROR reason |
| F16 | MODULO misuse: string trait, float edge case, zero divisor | 8 | P-13 |
| F17 | CONTAINS on a number-like trait | 4 | B7 |
| F18 | Fall-through to control when variant weights sum below 100 | 6 | B11 |
| | **Total** | **200** | |

For the submission, report F15's compiler verdict as UNKNOWN with reason
`circular-flag-dependency`. Keep the six cases in the planted-fault evidence and
report their oracle truth and refusal counts. Engine-aligned cycle semantics
are deferred until after the hackathon.

### 9.3 Ground-truth labels

- Each faulted configuration is labelled violating or non-violating with respect to its base project's invariants. Some faults break no invariant; these are equivalent mutants.
- Labels come from the small-scope exhaustive check (§10) when the configuration fits within its bounds, and from review by two people otherwise.
- 50 clean configurations, with no planted fault, act as negative controls. Every invariant is expected to be PROVED on them.

### 9.4 Metrics and targets

| Metric | Definition | Target |
|---|---|---|
| Recall | VIOLATED on violating configurations ÷ number of violating configurations | ≥ 98% `[unmeasured]` |
| False VIOLATED | VIOLATED on a non-violating configuration or a control | 0 |
| UNKNOWN rate | UNKNOWN verdicts ÷ all verdicts | Reported; no target |
| Controls | PROVED on all 50 controls | 100% |
| Proof latency (G7) | Wall clock per invariant: compile (cached), solve, synthesize, Oracle A | p95 < 1.5 s at 100 features / 50 segments / 20 invariants `[unmeasured]` |
| Oracle B latency | Measured separately | Reported |

G7 runs on a scaled variant of BP1–BP8 sized to 100 features, 50 segments and 20 invariants.

---

## 10. Small-scope exhaustive checker (G3)

- **Bounded domains.**
  - Each referenced trait key draws from at most 8 tokens, including missing and edge tokens.
  - Identifiers come from a pool of 1,000, chosen by search so that, for each hash site in the configuration, their residues cover 1,000 equal bins of 0–9997. Coverage across several sites at once is approximate `[unmeasured]`.
- **Procedure.** Enumerate every (trait assignment, identifier) combination; evaluate each with O-E; compute each invariant's truth; compare with WITNESS's verdicts.
- **Contradictions.**
  - A PROVED verdict with any enumerated counterexample is a soundness defect, and blocking.
  - A VIOLATED witness that fails to confirm is a confirmation defect.
  - An enumerated violation for which WITNESS returned UNKNOWN counts against completeness, not soundness.
- Passing G3 is a necessary check, not a proof: the enumerated space is a subset of the real one.

---

## 11. Live API orbit (G2)

- **Fixtures.**
  - Generated configurations are created in the self-hosted instance (projects, environments, features, segments, overrides) through the admin API, using the Flagsmith CLI v2 `api` command or direct HTTP `[docs]`.
  - They are created in batches and torn down afterwards.
- **Caches off.** `CACHE_FLAGS_SECONDS`, `CACHE_ENVIRONMENT_DOCUMENT_SECONDS` and `GET_IDENTITIES_ENDPOINT_CACHE_SECONDS` are set to 0. These settings exist `[code]`.
- **Volume.** 10,000 identity evaluations across at least 200 configurations `[unmeasured: split and duration]`.
- **Comparison.**
  - For each fixture, fetch the environment document from the same instance (`GET /api/v1/environment-document/` `[code]`) and evaluate it with O-E; evaluate the same identities with O-A.
  - This compares two code paths in the API that can diverge `[code]`:
    - the API's evaluation mapper, `map_environment_to_evaluation_context`;
    - the document mapper, `map_environment_to_sdk_document`, followed by SDK-style mapping.
- **Pass criterion.** Every disagreement is either a compiler defect, fixed, or a classified platform divergence with a minimized case.

---

## 12. Artifacts and reports

| Artifact | Contents |
|---|---|
| Case record | Seed, generator version, canonical document, identity, traits, outputs per oracle, verdict |
| Regression corpus | Minimized defect cases with signatures; runs on every commit |
| Divergence log | Classified platform divergences, each with a minimized case |
| Benchmark corpus | BP1–BP8, the 200 faulted configurations, the 50 controls, labels |
| Gate reports | Results for G0–G4 and G7, with versions, seeds, durations and coverage |

Every report states the Flagsmith, flagsmith-engine, Z3 and WITNESS versions it ran against.

---

## 13. Interfaces with other components

The operation names are descriptive; signatures are fixed after the start.

| Operation | Input | Output | Provided by |
|---|---|---|---|
| compile | Canonical document, path | Compiled bundle | Compiler |
| evaluate | Bundle, concrete identity and traits | Outputs, by interpreter or by Z3 substitution | Compiler |
| extract | Satisfying model | Typed traits, residue sets, identifier constraints | Compiler |
| synthesize | Output of extract, hash-key mode | Witness record, or "budget exceeded" | Orrery |
| confirm | Witness, document or transaction handle, mode | One confirmation record per oracle | Orrery and gate |
| minimize | Failing case | Minimal case | Orrery |

---

## 14. Risks and limitations

| Risk | Effect | Mitigation |
|---|---|---|
| O-T cannot be called from middleware | No in-transaction Oracle B at save time | Checked in S2. Fallback: Oracle A only at save time, plus confirmation through O-A after commit in advisory mode |
| P-07 shows that the paths diverge | Two semantics to maintain | Path parameter; DIVERGENT verdict |
| Python `re` and Z3 regular expressions differ on some constructs | Spurious models, or a false PROVED | Abstraction for unsupported constructs; G1 cases with random strings for every translated pattern |
| The Z3 alphabet is smaller than Unicode | Code points above Z3's maximum cannot be represented | Substitution argument plus G1 tests with such code points (COMPILER_PIPELINE.md §5.4) |
| MD5 buckets assumed uniform and independent across sites | `split` measures are approximations | Stated as assumptions; measured empirically on the identifier pool |
| G2 is slow against the HTTP API | Long runs | Batching; daily cadence |
| The engine version drifts | Gate results are tied to one version | Pinned image; every report carries its versions |

---

## 15. References

| Source | Used for | Tag |
|---|---|---|
| https://github.com/Flagsmith/flagsmith-engine (main): `flag_engine/segments/evaluator.py`, `flag_engine/utils/hashing.py`, `flag_engine/context/mappers.py` | Operator semantics, hashing, rehash, normalization | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/evaluation/services.py`, `api/evaluation/mappers.py` | API evaluation path (O-T, O-A) | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/environments/sdk/serializers.py`, `api/environments/identities/views.py` | Transient identities | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/environments/sdk/views.py`, `api/util/mappers/sdk.py` | Environment-document endpoint and mapper | `[code]` |
| https://docs.flagsmith.com/sdk-api/sdk-v-1-environment-document | Environment-document endpoint | `[docs]` |
| https://github.com/Flagsmith/flagsmith-cli | CLI v2 `api` command | `[docs]` |
