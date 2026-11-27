# WITNESS Compiler Pipeline — Flagsmith Environment Document to Z3

*Formal specification of how Flagsmith targeting configuration is compiled into SMT constraints*

| Field | Value |
|---|---|
| Status | Pre-event planning notes, written 2026-11-23. The hackathon starts 2026-11-26 08:00 IST. Rule 04 permits ideas, notes, sketches and research before the start; main coding and design work begins after it `[docs]`. This document contains no executable code; formulas are mathematical notation. |
| Parent document | [MASTER_BLUEPRINT.md](MASTER_BLUEPRINT.md) |
| Companion | [ORRERY_SPEC.md](ORRERY_SPEC.md) — tests this encoding against flagsmith-engine and the live API |
| Target semantics | flagsmith-flag-engine 11.x; the API declares `>=11.1.0,<12.0.0` `[code]`. The engine's latest changelog entry read was 11.1.2 (2026-11-04) `[code]`. The exact pinned version is fixed in S1. |

> **Evidence tags.** `[docs]` — stated in official Flagsmith or hackathon documentation, read 2026-11-23. `[code]` — observed by reading source on the default branches of `Flagsmith/flagsmith`, `Flagsmith/flagsmith-engine` and `Flagsmith/flagsmith-common` on 2026-11-23; not executed, and not yet checked against the pinned release (spike S1 re-verifies every `[code]` item). `[unmeasured]` — a target, estimate, hypothesis or behaviour not yet measured or verified in this project, including general Python and Z3 behaviour that has not been checked in this project. Untagged statements are design decisions of this project.

## Contents

1. Scope and correctness claims
2. Pipeline overview
3. Input acquisition and canonicalization
4. Intermediate representation
5. Semantic domains
6. Operator semantics and truth tables
7. Encoding rules
8. Query construction
9. Solving strategy
10. Extraction
11. Abstraction catalogue and soundness
12. Lints
13. Certificate fields produced by the compiler
14. Verification hooks
15. Probe list (P-01 to P-18)
16. References

---

## 1. Scope and correctness claims

**Input.** A Flagsmith environment document, or the equivalent evaluation context built inside the gate's transaction, plus a set of invariants (MASTER_BLUEPRINT.md §5).

Symbolic evaluation requires `use_identity_composite_key_for_hashing` to be enabled. When the setting is disabled, report the L10 platform-divergence finding (§12) and stop symbolic analysis for the environment. The API and Python SDK local evaluation selected different variants in this mode. [P-11](../reports/s1/P-11.json)

**Output.** For each feature, symbolic terms for its enabled state, value, variant and reason class; violation formulas for each invariant; and metadata — hash sites, the abstractions used, and the mapping from tracking literals back to configuration elements.

| Claim | Statement | How it is established |
|---|---|---|
| Fidelity (F) | For every concrete input (identifier, trait map) on path π, evaluating the encoding gives the same per-feature outputs as flagsmith-engine at the pinned version on π. | Empirical: G1 (SDK path against the engine), G2 (API path against the live API). |
| Soundness (S) | Every abstraction admits every concrete behaviour, so an unsatisfiable violation formula means no concrete identity violates the invariant — given F on the parts that are not abstracted. | By construction (§11), plus G3. |
| Completeness | Not claimed. Timeouts, abstractions that cannot be refined, and unconcretizable witnesses give UNKNOWN. | — |

**Not modelled:** caching, network behaviour, SDK default-flag handlers, and presentation filters such as `hide_disabled_flags` and `hide_server_key_only` `[code]`.

---

## 2. Pipeline overview

| Stage | Name | Input → output |
|---|---|---|
| 0 | Acquire | A source (HTTP, CLI, in-transaction) → raw document |
| 1 | Canonicalize | Raw document → canonical JSON and its hash |
| 2 | Parse | Canonical JSON → IR (§4) |
| 3 | Analyze | IR → annotated IR: constant casts, trait references, regex translations, experiment annotations, lint findings |
| 4 | Encode | Annotated IR and path π → per-feature output terms (§7) |
| 5 | Query | Output terms and invariants → violation formulas (§8) |
| 6 | Solve | Formulas → SAT, UNSAT or UNKNOWN (§9) |
| 7 | Extract | Model → witness inputs; unsat core → explanation (§10) |
| 8 | Certify | Everything above → certificate fields (§13) |

---

## 3. Input acquisition and canonicalization

### 3.1 Sources

| Source | How | Authentication | State seen | Evidence |
|---|---|---|---|---|
| SDK endpoint | `GET /api/v1/environment-document/` | `X-Environment-Key` with a server-side key (prefix `ser.`) | Committed | `[code]` `[docs]` |
| Admin endpoint | `GET …/environments/<api_key>/document` | User authentication | Committed | `[code]` |
| CLI | `flagsmith environment document` | CLI authentication | Committed | `[docs]` |
| In-transaction | The API's own mappers, called by the gate on its database connection | In-process | Uncommitted (the proposed change) | Mappers `[code]`; feasibility `[unmeasured]` (S2) |

- The document is produced by `map_environment_to_sdk_document`: the engine's environment model, dumped with some fields excluded. Identity overrides are included when `use_identity_overrides_in_local_eval` is on, which is the default `[code]`. The exact top-level keys are confirmed in S1 `[unmeasured]`.
- The API's remote evaluation builds its context with a different mapper, `map_environment_to_evaluation_context` `[code]`. The two mappers are compared empirically in G2 (ORRERY_SPEC.md §11).
- The environment-document accessor serves from a cache when `CACHE_ENVIRONMENT_DOCUMENT_SECONDS > 0` or in PERSISTENT mode `[code]`, so the gate calls the mappers directly.

### 3.2 Canonicalization

- **Order is preserved everywhere.** Evaluation order is observable in three places:
  - ties between overrides keep the first segment in context order `[code]`;
  - variants are walked by priority, so their order among equal priorities matters `[code]`;
  - `all` and `any` short-circuit, which decides whether a condition that raises is reached at all (§7.10).
- **Normalized:** object key order, insignificant whitespace, string escapes.
- **Not normalized:** JSON number types. `1` and `1.0` stay distinct, because Python treats them as different types.
- The canonical hash (SHA-256 of the canonical serialization) identifies the document in caches and certificates.

---

## 4. Intermediate representation

The IR is described as records. Field names are descriptive; the concrete representation is chosen after the start.

| Record | Fields | Evidence and notes |
|---|---|---|
| Environment | `key`, `name`, `use_identity_composite_key_for_hashing`, `identity_overrides_in_local_eval`, `features`, ordered `segments`, `identity_overrides` | The two settings default to true `[code]`. The composite setting is retained for the L10 finding and the compilation precondition. [P-11](../reports/s1/P-11.json) |
| Feature | `name`, `id`, `type`, `default` payload, ordered `overrides` | — |
| Payload | `enabled`, `value` (JSON-typed), ordered `variants`, `hashing_key` | The API key and the key emitted in the SDK environment document matched the value source's `mv_hashing_seed`. [P-11](../reports/s1/P-11.json) |
| Variant | `key`, `value`, `weight` (float), `priority` | Walked in ascending priority `[code]` |
| Override | `segment` reference, `priority` (number or none), `position` (order index), payload | Lowest priority number wins; ties keep the first-seen candidate `[code]` |
| Segment | `key` (string), `name`, ordered `rules`, `is_system_segment`, `managed_by` | The API uses `str(pk)` as the segment key `[code]` |
| Rule | `type` ∈ {ALL, ANY, NONE}, ordered `conditions`, ordered `rules` | `[code]` |
| Condition | `operator` (one of 14), `property` (trait key, empty, or a `$.` context path), `value` (string or null) | The API evaluation mapper converts null to `""` `[code]`. SDK mapping preserves null. [F6](../orrery/reference/tests/test_findings.py) |
| Identity override | `identifier`, per-feature payload | Precedence confirmed in P-17 |
| Dependency edge | (feature, referenced feature) | Read from `$.flags.<name>.enabled` (§7.13). [P-16](../reports/s1/P-16.json) |
| Experiment annotation | experiment id, rollout segment, rollout percentage, frozen audience subtree, override | Read the audience subtree from the rollout segment (§7.14). [P-12](../reports/s1/P-12.json) |

Analysis (stage 3) adds to each condition: the semver flag, its constant cast once per trait kind (§6.2), its regex translation or abstraction marker (§7.4), its parsed IN set (§6.6), its parsed MODULO pair (§6.7) and its split threshold (§7.8).

---

## 5. Semantic domains

### 5.1 Identity and identity key

- The identifier `id` is a string.
- The modeled identity key is κ = `env_key` ++ `"_"` ++ `id` on both paths. [P-11](../reports/s1/P-11.json)
- With composite hashing disabled, the API used the database ID for a stored identity and the bare identifier for a new transient identity. SDK local evaluation still derived the composite key. This configuration produces L10 before symbolic analysis. [P-11](../reports/s1/P-11.json)
- Where nothing in the configuration reads κ or `id` as a string, κ appears only inside hash sites (§7.8).
- A condition that reads `$.identity.identifier` gets the identifier after scalar normalization (§6.1): `"007"` is the integer 7. Engine: [in-process tests](../orrery/reference/tests/test_findings.py). API: `[code]`, the same engine function.

### 5.2 Trait values

Each referenced trait key k takes a value in

V = Missing | Str(s) | Int(n) | Float(x) | Bool(b).

Python's `bool` is a subclass of `int`. The engine's casting function handles booleans separately `[code]`; whether MODULO's numeric check accepts booleans is checked in P-13.

### 5.3 Path parameter π ∈ {SDK, API}

| Aspect | SDK path | API path | Probe |
|---|---|---|---|
| Number-like JSON strings | Normalized to Int or Float when the engine resolves condition operands | Retained as strings in the raw trait context and converted by the same operand normalization | [P-07](../reports/s1/P-07.json) |
| Segment order used for ties | Order in the document's context mapping | Order produced by the API's evaluation mapper | P-09 |
| Feature hashing key | Document key matched `mv_hashing_seed` | `mv_hashing_seed` | [P-11](../reports/s1/P-11.json) |
| Identity overrides | In the document when enabled `[code]`. Matched by `$.identity.identifier IN [t]` after normalization, so some number-like identifiers never match (§7.12) | Loaded from stored identities, also for transient requests `[code]`, and guarded by `$.identity.key IS_SET` with no identifier comparison | P-17 · [F2](../reports/wp04/probes/F2.json) |
| Null condition value | Pass through null | Map to `""` `[code]` | [F6](../orrery/reference/tests/test_findings.py) |

Each difference is a parameterized rule. Wherever the probes show no difference, the parameter collapses.

### 5.4 Strings and the Z3 alphabet

- Python strings are sequences of Unicode code points (0 to 0x10FFFF), compared by code point `[unmeasured]`.
- Z3's string theory with Unicode encoding represents code points up to a maximum M (believed to be 0x2FFFF by default) `[unmeasured]`.
- **Substitution argument.** Flagsmith conditions compare one symbolic string with constants. Let every constant contain only code points below M; constants that contain M or higher are routed to abstraction. Replace each code point above M in a symbolic string by M. This preserves:
  - equality with a constant;
  - substring containment, prefix and suffix tests with a constant;
  - lexicographic order against a constant — the first differing position compares the same way, because both the original code point and M exceed every code point in the constant;
  - regular-expression membership for patterns whose character classes do not single out code points above M.
- The invariant DSL has no trait-to-trait comparisons, so no relation between two symbolic strings depends on the substitution. Concatenating κ with constants is unaffected.
- G1 includes cases with code points above M to test this argument (ORRERY_SPEC.md §4.2).

### 5.5 Numbers

- **Int** → Z3 integers: unbounded, like Python `int`.
- **Float** → Z3 floating point with an 11-bit exponent and 53-bit significand (IEEE binary64), round-to-nearest-even. Python float equality and ordering follow IEEE semantics: comparisons with NaN are false, and +0.0 = −0.0 `[unmeasured]`.
- **JSON input.** How the API's JSON parser turns numbers into Python `int` or `float`, and whether it accepts `NaN` or `Infinity` tokens, is checked in P-18.

### 5.6 Outputs

For each feature f:

| Term | Sort | Meaning |
|---|---|---|
| en_f | Boolean | Enabled |
| val_f | Tagged JSON value: string, integer, float, boolean or null | Value |
| var_f | Enumeration over the variant keys ∪ {control, none} | Variant; `control` when variants exist but none was selected `[code]` |
| rc_f | Enumeration: TARGETING_MATCH, SPLIT, DEFAULT, STATIC, ERROR | Reason class `[code]` |

A global term **err** is true when evaluation raises an exception (§7.10).

---

## 6. Operator semantics and truth tables

### 6.1 Normalization of trait values

| JSON input value | SDK condition operand | API condition operand |
|---|---|---|
| String fully matching `-?[0-9]+` | Int | Int |
| String fully matching `-?[0-9]+\.[0-9]+` | Float | Float |
| Any other string | Str | Str |
| Integer | Int | Int |
| Float | Float | Float |
| `true` / `false` | Bool | Bool |
| `null`, or key absent | Missing | Missing; `null` handling checked in P-18 |
| Object | Read the SDK trait wrapper's `value` member, or raise `KeyError` if absent. [P-18](../reports/s1/P-18.json) | See P-18 |
| Array | Str(`str(value)`) `[code]` | See P-18 |

Normalization uses a full match. `"007"` becomes integer `7` and `"1.50"` becomes float `1.5`. A final newline, leading space, leading `+` or underscore kept the tested input as a string. The API diagnostic observed the original strings in the raw trait context before operand resolution. [P-07](../reports/s1/P-07.json)

A digit string with more than 4,300 digits, leading zeros included, raises `ValueError` here instead of converting (§8.9).

The encoding constrains Str-kind operands to exclude the converted language on both paths (§7.1). [P-07](../reports/s1/P-07.json)

### 6.2 Casting the condition constant

For EQUAL, NOT_EQUAL, the four ordering operators and CONTAINS, the engine casts c to the type of the trait value. A failed cast makes the condition false (failures of type `TypeError` and `ValueError` are suppressed) `[code]`.

SDK null passes through the ordinary casts. For a string operand, `str(None)` gives `"None"`. IN with null raises `AttributeError`, including when the operand is missing. PERCENTAGE_SPLIT with null and a present operand raises `TypeError`. A null stored in the database reached the SDK document as null and the API evaluation mapper as `""`. In the same fixture, the admin segment serializer stored the string `"None"` for both an omitted value and explicit JSON null. [F6 engine](../orrery/reference/tests/test_findings.py) · [F6 document](../reports/wp04/probes/F6.json)

All casts apply to constants, so the compiler computes them once per trait kind at compile time, with the same Python functions the engine uses. Their exact parsing rules are inherited rather than re-implemented.

| Trait kind | Cast of c | Notes |
|---|---|---|
| Str | c | `[code]` |
| Int | `int(c)`, or ⊥ on failure | Python accepts surrounding whitespace and underscores; `int("7.5")` fails `[unmeasured]` |
| Float | `float(c)`, or ⊥ on failure | `float("nan")` gives NaN and `float("inf")` gives +∞ `[unmeasured]` |
| Bool | c ∉ {`"False"`, `"false"`} | `"FALSE"`, `"0"` and `""` all cast to true `[code]` |

Notation: K_int(c), K_float(c), K_bool(c) are these cast results; ⊥ means the cast failed.

### 6.3 Truth table per operator

Notation: dec(n) is Python `str(n)` for an integer; repr(x) is Python `str(x)` for a float; Set(c) is the IN parse (§6.6); pm(P, s) means `re.match(P, s)` succeeds; valid(P) means P compiles.

| Operator | Str s | Int n | Float x | Bool b | Missing |
|---|---|---|---|---|---|
| EQUAL | s = c | K_int(c) ≠ ⊥ ∧ n = K_int(c) | K_float(c) ≠ ⊥ ∧ x = K_float(c) | b = K_bool(c) | false |
| NOT_EQUAL | s ≠ c | K_int(c) ≠ ⊥ ∧ n ≠ K_int(c) | K_float(c) ≠ ⊥ ∧ x ≠ K_float(c) | b ≠ K_bool(c) | false |
| GREATER_THAN | s > c in code-point order | K_int(c) ≠ ⊥ ∧ n > K_int(c) | K_float(c) ≠ ⊥ ∧ x > K_float(c) | b > K_bool(c) (false < true) | false |
| GREATER_THAN_INCLUSIVE | s ≥ c | … ≥ … | … ≥ … | b ≥ K_bool(c) | false |
| LESS_THAN | s < c | … < … | … < … | b < K_bool(c) | false |
| LESS_THAN_INCLUSIVE | s ≤ c | … ≤ … | … ≤ … | b ≤ K_bool(c) | false |
| CONTAINS | c is a substring of s; a `:semver` c follows §6.5 | false | false | false | false |
| NOT_CONTAINS | c is not a substring of s | false | false | false | false |
| REGEX | valid(c) ∧ pm(c, s) | valid(c) ∧ pm(c, dec(n)) | valid(c) ∧ pm(c, repr(x)) | valid(c) ∧ pm(c, "True" or "False") | false |
| IN | s ∈ Set(c) | dec(n) ∈ Set(c) | false | false | false |
| IS_SET | true | true | true | true | false |
| IS_NOT_SET | false | false | false | false | true |
| MODULO | false | M(c) ≠ ⊥ ∧ n % d = m | M(c) ≠ ⊥ ∧ x % d = m | per P-13 | false |
| PERCENTAGE_SPLIT | §7.8 | §7.8 | §7.8 | §7.8 | false |

Evidence and notes:

- Every row is `[code]`, with these exceptions:
  - IN uses a set of strings, with the Float and Bool cases measured in S1 (§6.6). [P-04](../reports/s1/P-04.json)
  - MODULO for Bool traits is `[unmeasured]` (P-13).
  - The effect of an invalid REGEX pattern is `[unmeasured]` (P-10). The pattern is compiled without a handler for `re.error` `[code]`, so the encoding treats ¬valid(c) as a raising condition (§7.10).
- CONTAINS on a non-string trait raises `TypeError`, which the engine suppresses, giving false. NOT_CONTAINS checks that the trait is a string first `[code]`.
- With a NaN constant: EQUAL is always false and NOT_EQUAL always true for float traits (IEEE semantics) `[unmeasured]`.
- A `:semver` suffix on c changes the Str column of the comparison operators (§6.5).
- Code-point order in Python and Z3's string order agree within Z3's alphabet `[unmeasured]`; G1 checks this.

### 6.4 Missing traits

A missing trait (`None`) makes every operator false except IS_NOT_SET, which is true `[code]`. This includes NOT_EQUAL and NOT_CONTAINS: "country ≠ US" does not match an identity with no country. IN handles `None` on a separate code path; its result is confirmed in P-05.

### 6.5 The `:semver` suffix

- c is a semver constant when its last seven characters are `:semver` `[code]`.
- **Str traits.** The trait is parsed with `semver.Version.parse`; if parsing fails, the condition is false `[code]`. The constant c′ (c without the suffix) is parsed at compile time; what happens when c′ fails to parse is checked in P-14. EQUAL, NOT_EQUAL and the four ordering operators compare by SemVer precedence.
- **CONTAINS with a `:semver` constant.** It searches the parts of the parsed version, so it is true exactly when c′ equals the whole pre-release string or the whole build string: `"1.2.3-rc.1"` CONTAINS `"rc.1:semver"` is true. It is false otherwise, including when the trait does not parse. c′ is not parsed. NOT_CONTAINS is unchanged: a plain substring test on the trait string. Engine: [in-process tests](../orrery/reference/tests/test_findings.py). API: `[unmeasured]`.
- **Oversized parts.** Converting a major, minor, patch or numeric pre-release identifier of more than 4,300 digits fails, and the engine answers false without raising. WITNESS models a failed conversion of c′ as false and flags the configured constant with L17. A failed conversion of the trait is handled under §8.9. Engine: [in-process tests](../orrery/reference/tests/test_findings.py). API: `[unmeasured]`.
- **Other kinds.** Normal casting applies to the whole string c. For Int and Float traits the cast fails, so the condition is false. For Bool traits K_bool(c) is true, so a boolean trait equal to true satisfies `EQUAL "1.2.3:semver"`.
- **Encoding.**
  - SemVer 2.0 is a regular language, encoded as Z3 regular-expression membership.
  - The numeric components come from the decomposition s = A ++ "." ++ B ++ "." ++ C ++ T, with A, B, C ∈ (0 | [1-9][0-9]*), and their values from string-to-integer conversion.
  - Precedence is exact when it is decided by (major, minor, patch, has-prerelease).
  - CONTAINS compares c′ with the pre-release and build components of the decomposition, exactly.
  - Comparing two prereleases (identifier by identifier: numeric identifiers before alphanumeric ones, numeric by value, alphanumeric in ASCII order) is abstracted (§11).
  - The Python library's exact handling of build metadata and prerelease ordering is checked in P-14.

### 6.6 IN parsing and membership

- If c starts with `[`, the engine tries to parse it as JSON. It builds a frozenset of strings, keeping string members and applying Python `str()` to other members. `[[1]]` therefore contains the string `"[1]"`. A JSON parse error falls back to CSV splitting. [P-04](../reports/s1/P-04.json)
- CSV uses `c.split(",")` and preserves whitespace. `""` gives {`""`} and `"US, UK"` gives {`"US"`, `" UK"`}. [P-04](../reports/s1/P-04.json)
- The resulting set is tested against a Str operand directly and the canonical decimal string of an Int operand. Float and Bool operands remain typed and miss the string set. The `[1]` fixture matched integer `1` and missed float `1.0` and boolean `true`. [P-04](../reports/s1/P-04.json)

### 6.7 MODULO parsing

- c is split on `|` into two parts, both parsed as floats, giving (d, m); a parse failure makes the condition false `[code]`.
- The trait must be an Int or a Float `[code]`; for Bool see P-13.
- The engine evaluates `value % d == m` with Python semantics `[code]`. Because d is a float, the arithmetic is floating-point even for integer traits `[unmeasured]`.
- With d = 0, Python raises `ZeroDivisionError`, which the engine's `TypeError`/`ValueError` suppression would not catch `[unmeasured]` (P-13).
- An integer operand too large to convert to a float raises `OverflowError`. A numeric string or integer beyond Python's limit of 4,300 digits raises `ValueError` where it is converted. WITNESS models neither (§8.9). Engine: [in-process tests](../orrery/reference/tests/test_findings.py). API: `[unmeasured]`.

### 6.8 The fourteen operators

EQUAL, NOT_EQUAL, GREATER_THAN, GREATER_THAN_INCLUSIVE, LESS_THAN, LESS_THAN_INCLUSIVE, CONTAINS, NOT_CONTAINS, REGEX, IN, IS_SET, IS_NOT_SET, MODULO, PERCENTAGE_SPLIT `[code]`.

The project brief lists SEMVER as an operator. In the engine it is the `:semver` suffix (§6.5), not an operator.

---

## 7. Encoding rules

### 7.1 Variables

| Variable | Sort | Meaning |
|---|---|---|
| tag_k | Enumeration {MISS, STR, INT, FLT, BOOL} | Kind of trait k |
| s_k, n_k, x_k, b_k | String, integer, binary64 float, Boolean | The component selected by tag_k; the others are unconstrained |
| id | String | Identifier (materialized only when read as a string) |
| κ | String | Composite identity key `env_key` ++ `"_"` ++ `id`. [P-11](../reports/s1/P-11.json) |
| h_σ | Integer, 0 ≤ h_σ ≤ 9997 | Residue at hash site σ (§7.8) |

Trait variables exist only for keys referenced by a condition, an invariant atom or a `within` expression. A `$.` property that a condition reads is such a key, because a trait of that name replaces the context value (§7.15).

On both paths, `tag_k = STR ⇒ s_k ∉ L_num`, where `L_num` is the union of the fully matched integer and decimal languages in §6.1. [P-07](../reports/s1/P-07.json)

### 7.2 Encoding a condition

For a condition on trait k:

⟦cond⟧ = ⋁ over K ∈ {STR, INT, FLT, BOOL} of (tag_k = K ∧ Φ_op,K)

Φ_op,K is the cell of §6.3 for that operator and kind, with constants pre-cast. A cell whose constant failed to cast is the literal false and is dropped. tag_k = MISS contributes only to IS_NOT_SET.

A condition that can raise (an invalid pattern, or MODULO with d = 0 if P-13 confirms raising) also contributes a raise term (§7.10).

### 7.3 String operators

| Flagsmith or DSL construct | Z3 string theory |
|---|---|
| Equality with a constant | String equality |
| Code-point order against a constant | The theory's lexicographic order (`str.<`, `str.<=`) |
| CONTAINS, NOT_CONTAINS | Containment test and its negation |
| DSL `startswith`, `endswith`, `contains` | Prefix, suffix and containment tests |
| Concatenation (κ) | String concatenation |

CONTAINS with a `:semver` constant is not a containment test (§6.5).

### 7.4 REGEX translation

**Compile-time steps.**

1. Compile c with Python `re`. A failure means ¬valid(c), a raising condition (§7.10).
2. Parse c into a regular-expression syntax tree using Python's own regex parser semantics.
3. Translate the supported constructs to a Z3 regular expression; mark anything unsupported for abstraction.

**Supported subset.**

| Construct | Translation |
|---|---|
| Literal character | The character |
| `.` | Any character except `"\n"` (DOTALL is off) |
| `[set]`, `[^set]`, ranges | Union, or complement within the alphabet |
| `\d`, `\w`, `\s` | Explicit code-point sets with Python's Unicode semantics for string patterns, computed at compile time on the Python version the engine runs `[unmeasured]` |
| `\D`, `\W`, `\S` | Complements of the above |
| Concatenation, alternation | Concatenation, union |
| Groups (capturing, non-capturing, named) | The inner expression; captures do not affect membership |
| `*`, `+`, `?`, `{m}`, `{m,}`, `{m,n}`, and their lazy forms | Star, plus, option, bounded loop; laziness does not affect membership |
| `^` at the start of the pattern; `\A` | Start anchor (redundant under `re.match`) |
| `$` at the end of the pattern; `\Z` | End of string; `$` also allows one final `"\n"` `[unmeasured]` |

**Unsupported, so abstracted (§11).** Lookahead, lookbehind, backreferences, conditional groups, inline flags (`(?i)`, `(?m)`, `(?s)`, `(?x)`, `(?a)` and others), word boundaries `\b` and `\B`, atomic groups and possessive quantifiers, `^` or `$` anywhere other than the pattern's ends, and characters above the Z3 maximum.

**Membership semantics** for `re.match`, which anchors at the start only:

| Pattern ending | Language over whole strings |
|---|---|
| No end anchor | L(R) · Σ* |
| Final `$` | L(R) · {ε, "\n"} |
| Final `\Z` | L(R) |

**Subject string for non-string traits.**

- Int: dec(n), built from integer-to-string conversion, with a `"-"` prefix for negative values. Exact.
- Bool: the constants `"True"` and `"False"`. Exact.
- Float: repr(x) is abstracted.

### 7.5 Numeric comparisons

- **Int:** exact integer arithmetic.
- **Float:** IEEE comparisons in floating-point theory — `fp.lt`, `fp.leq`, `fp.eq` — with NaN comparing false and the two zeros equal.
- **Bool ordering:** false < true, encoded through an if-then-else to 0 and 1.

### 7.6 IN

| Trait kind | Encoding |
|---|---|
| Str | ⋁ over e in Set(c) of (s_k = e) |
| Int | n_k ∈ {int(e) : e ∈ Set(c), e parses as an integer, and e equals the canonical decimal form of int(e)} |
| Float | false |
| Bool | false |
| Missing | false (P-05) |

`Set(c)` contains the strings produced by §6.6. [P-04](../reports/s1/P-04.json)

### 7.7 MODULO

**Exact integer encoding,** used when all of the following hold:

- tag_k = INT;
- d and m are integral, with |d| and |m| at most 2⁵³, and d ≠ 0;
- a guard |n_k| ≤ 2⁵³ is added.

Under these bounds, integer and floating-point arithmetic agree `[unmeasured]`; G1 checks this. Python's `%` takes the sign of the divisor:

- d > 0: py_mod(n, d) = n mod d (Z3's Euclidean mod agrees for positive divisors);
- d < 0: py_mod(n, d) = −((−n) mod (−d)).

The condition is py_mod(n_k, d) = m.

**Everything else** is abstracted: float traits, values beyond 2⁵³, non-integral d or m. d = 0 follows P-13, as either a raising condition or false. Bool traits follow P-13. Integers too large for a float raise instead and are handled by §8.9.

### 7.8 PERCENTAGE_SPLIT and the bucket grid

Identity-key hash sites use the composite key from §5.1. [P-11](../reports/s1/P-11.json)

**The engine's computation** `[code]`:

- H = int(MD5(join(ids)), 16), where join(ids) is the ids converted to strings and joined with `","`.
- p = ((H mod 9999) / 9998) × 100, computed in floating point.
- If p = 100 — that is, H mod 9999 = 9998 — the computation repeats with the id list repeated, one more iteration.

**Exact grid.**

- The residues that can actually occur are n ∈ {0, …, 9997}.
- Define P(n) = fl(fl(n / 9998) × 100), the exact float the engine produces. The compiler computes it at compile time for all 9,998 residues.
- P is non-decreasing in n `[unmeasured]`; this is verified by enumeration at compile time.

**Condition `PERCENTAGE_SPLIT v`.**

- p ≤ K_float(v) holds exactly when n ≤ N(v), where N(v) = max{n : P(n) ≤ K_float(v)}, or −1 if no residue qualifies.
- The comparison is ≤, inclusive `[code]`.
- If v fails to parse as a float, the condition is false `[code]`.

**Hash sites.**

| Site | Hashed ids | Variable |
|---|---|---|
| PERCENTAGE_SPLIT, empty property | [segment key, κ] (legacy behaviour) `[code]` | h_σ, one per segment key |
| PERCENTAGE_SPLIT on `$.identity.key`, no trait of that name | [segment key, κ] `[code]` | The same h_σ as the empty property |
| PERCENTAGE_SPLIT on `$.identity.key`, with a trait of that name | [segment key, `str(operand)`] of the normalized trait; the empty property still hashes κ. [F3 experiment](../reports/wp04/probes/F3-experiment.json) · [F3 segments](../reports/wp04/probes/F3-segments.json) | As for a trait source |
| PERCENTAGE_SPLIT on a trait | [segment key, `str(operand)`] of the normalized trait, so `"007"` hashes as `"7"`. [F8](../orrery/reference/tests/test_findings.py) | An uninterpreted function H_seg(`str(operand)`); when the trait ranges over a finite set fixed by other conditions, the compiler enumerates the exact residues instead |
| Multivariate | [payload hashing key, κ] `[code]` | h_σ, one per payload hashing key |

A missing source value makes the condition false `[code]`.

**Independence.** Distinct sites get independent variables. This over-approximates, since real residues are all functions of the same κ, so it is sound for PROVED. Witness synthesis must then realize the joint residues (ORRERY_SPEC.md §6).

### 7.9 Multivariate selection

- Variants are taken in ascending priority `[code]`.
- Boundaries accumulate in floating point in the engine's order: B₀ = 0 and B_j = fl(B_{j−1} + w_j) `[code]`. The compiler replicates this at compile time.
- Variant j is selected when B_{j−1} ≤ p < B_j, a half-open interval `[code]`. In residues this becomes L_j ≤ h ≤ U_j, with:
  - L_j = min{n : P(n) ≥ B_{j−1}};
  - U_j = max{n : P(n) < B_j}.
- If no variant matches, the variant is `control` and the value is the payload's default value `[code]`.
- Weights summing to less than 100 leave the remainder to control; weights above 100 truncate later variants `[code]`.
- Variant selection applies only when an identity key exists `[code]`.
- The hash site uses the winning payload's hashing key and the composite identity key. In the fixture, both paths used the same `mv_hashing_seed` and agreed with composite hashing enabled. [P-11](../reports/s1/P-11.json)

### 7.10 Rules, segments and error propagation

**Rules.**

⟦rule⟧ = G_type(conditions) ∧ G_type(sub-rules)

| Rule type | G over a non-empty ordered list |
|---|---|
| ALL | conjunction |
| ANY | disjunction |
| NONE | negated disjunction |

- An empty condition list gives true, so a rule with neither conditions nor sub-rules matches everything, even a NONE rule `[code]`.
- An empty sub-rule list also gives true. [P-08](../reports/s1/P-08.json)

**Segments.**

⟦segment⟧ = (the rule list is non-empty) ∧ ⋀ ⟦rule⟧ over its rules

A segment with no rules never matches `[code]`.

**Error propagation.**

- Python's `all` and `any` short-circuit over generators, so a condition that raises only matters if it is reached.
- For an ordered list, reaching an element requires that every earlier element completed and returned true for ALL or false for ANY and NONE. Apply this reachability rule to conditions, sub-rules and the top-level conjunction of each segment.
- A rule evaluates the condition group first. If it completes, the sub-rule group runs regardless of the condition group's truth value. The raise term is err_conditions ∨ (¬err_conditions ∧ err_sub-rules). [F5](../orrery/reference/tests/test_findings.py)
- Evaluation visits segments in context order until a raise. Set **err** and report the first reached exception class (§8.1). The live API returned HTTP 500 for the tested invalid pattern. [P-10](../reports/s1/P-10.json)
- The out-of-range raises of §8.9 are not part of **err**.

### 7.11 Override precedence

- **Candidates for feature f:** all of f's segment overrides. A candidate wins if its segment matches and its priority is strictly lower than the incumbent's. Missing priority counts as +∞ (`DEFAULT_PRIORITY`). On a tie, the first-seen candidate in context order wins `[code]`. Overrides from all matching segments compete across segments `[code]`.
- **Encoding.** Sort the candidates by (priority, position) into o₁, …, o_r, then build a chain of if-then-else terms:

  out_f = ite(⟦seg(o₁)⟧, pay(o₁), ite(⟦seg(o₂)⟧, pay(o₂), … ite(⟦seg(o_r)⟧, pay(o_r), default_f)))

- **Reason class** `[code]`:

  | Situation | Reason class |
  |---|---|
  | Some candidate wins | TARGETING_MATCH |
  | f has candidates, but none matches | DEFAULT |
  | f has no candidates | STATIC |
  | A variant is selected from the winning payload | SPLIT |

  Control retains TARGETING_MATCH, DEFAULT or STATIC. [P-11](../reports/s1/P-11.json)

- **Ties.** Lint L7 flags them. Because the segment order may come from different mappers on the two paths (P-09), the tie order is a path parameter.

### 7.12 Identity overrides

- They form a finite exception table T: identifier → payload per feature.
- **dom_π(T)** is the set of identifiers whose override applies on path π.
  - API: every identifier in T. The override is taken from the stored identity. [F2](../reports/wp04/probes/F2.json)
  - SDK: the identifiers in T that are not number-like, or are canonical decimal integers. The match reads the normalized identifier (§5.1), so `"007"`, `"1.50"` and `"-0"` are dropped while `"42"` applies. [F2](../reports/wp04/probes/F2.json)
- **Symbolic queries** add id ∉ dom_π(T) as string disequalities. An identifier dropped on a path is an ordinary identity there.
- **Each identifier t in dom_π(T)** is checked by a separate query with id = t fixed and its payloads substituted; its traits stay symbolic, because other features may still depend on them.
- Identity overrides take precedence over segment overrides. [P-17](../reports/s1/P-17.json)
- **SDK path:** a trait named `$.identity.identifier` replaces the value the override's match reads, so it can remove the identity's own override. **API path:** it cannot, and neither can a `$.identity.key` trait. [in-process tests](../orrery/reference/tests/test_findings.py) · [F3 segments](../reports/wp04/probes/F3-segments.json)
- **API path:** overrides are loaded from stored identities, also for transient requests `[code]`. **SDK path:** they appear in the document when `use_identity_overrides_in_local_eval` is on `[code]`.

### 7.13 Flag dependencies

- Engine 11.1 added flag-dependency resolution and reports cycles as the reason `ERROR; code=CIRCULAR_DEPENDENCY` `[code]`.
- On segment update, the API validates segment flag dependencies and indexes segment flag references `[code]`.
- A condition reads another flag's effective enabled state through `$.flags.<name>.enabled`. An absent flag resolves to Missing. P-16 observed the dependent flag following the referenced flag's targeting result. [P-16](../reports/s1/P-16.json)
- **Submission scope.** An edge connects a flag to each existing flag referenced by a rule in one of its override segments, including nested rules. A cycle anywhere in this graph, including a self-reference, makes the environment UNKNOWN with reason `circular-flag-dependency` (§10.4). The topology check applies even when a particular identity would skip a rule or shadow a reference with a trait. The same refusal applies to both compiler evaluators, invariant queries and environment diffs. Engine-aligned cycle semantics are deferred until after the hackathon.
- A trait named like the dependency path, such as `$.flags.<name>.enabled`, replaces the read (§7.15). [F3 segments](../reports/wp04/probes/F3-segments.json)

### 7.14 Experiments

- An experiment's rollout is a system segment named `experiment-<id>-rollout`, with `is_system_segment` set and `managed_by=experiment`. It has an ALL rule with PERCENTAGE_SPLIT on `$.identity.key`. When an audience is configured, use the frozen subtree in the system segment. The tested rollout used a separate ALL wrapper for that subtree. [P-12](../reports/s1/P-12.json)
- Its segment override carries the enabled state, value and variant weights. The fixture's environment-default weights were zero in the draft document. An edit to the source audience left the running rollout's copied rules and observed assignments intact. [P-12](../reports/s1/P-12.json)
- Rollout eligibility hashes the value that `$.identity.key` resolves to, which a trait of that name replaces (§7.15). Variant selection hashes κ and is not affected. [F3 experiment](../reports/wp04/probes/F3-experiment.json)
- Encode the materialized rollout as an ordinary segment and override for API and Python SDK local assignment. Use the copied subtree for the EXP templates (§8.6). In S4, the system override at priority 2 followed ordinary overrides at priorities 0 and 1. All three evaluators measured the same ordinary override pre-emption. Exposure event delivery remains `[unmeasured]`. [S4 rollout](../reports/s4/running-document.json) · [S4 assignments](../reports/s4/assignments.json)

### 7.15 Context-path properties

| Property | Resolves to | Evidence |
|---|---|---|
| `$.identity.key` | κ | `[code]` (used by experiment rollouts) |
| `$.identity.identifier` | id, then scalar normalization (§5.1) | `[unmeasured]` (P-16) |
| Other `$.` paths | The corresponding value in the evaluation context, e.g. environment key and name constants | `[unmeasured]` (P-16) |
| Unknown `$.` paths | Missing | `[unmeasured]` (P-16) |
| Empty property (PERCENTAGE_SPLIT only) | κ | `[code]` |

**Trait precedence.** For every `$.` property p, on both paths, a trait named exactly p replaces the context value when it is present and not null:

value(p) = the trait p if tag_p ≠ MISS, otherwise the context value.

The result goes through scalar normalization (§6.1). The empty property is never replaced. The engine looks the trait up first `[code]`. A client-side key can set such traits on the live API, where a persisted one also applies to later requests that send no traits. [F3 segments](../reports/wp04/probes/F3-segments.json) · [F3 experiment](../reports/wp04/probes/F3-experiment.json) · [F3 client traits off](../reports/wp04/probes/F3-client-traits-off.json)

**Supported forms.** Dotted names under `$.identity`, `$.environment` and `$.flags`; the pinned JSONPath library accepts `-` after a name's first character `[code]`. A property starting with `$.` that is not valid JSONPath is only a trait name. The rest is refused by name (§10.4): other JSONPath syntax (`unsupported-jsonpath`), `$.features` and `$.segments` (`unmodelled-context-root`), and flag `metadata` (`flag-metadata`).

---

## 8. Query construction

### 8.1 `never` and `always`

- DSL atoms are translated to output terms and trait variables, using the DSL's own semantics (MASTER_BLUEPRINT.md §5.4).
- never E: the violation formula is Scope ∧ ¬err ∧ E.
- always E: the violation formula is Scope ∧ (err ∨ ¬E). An evaluation that raises did not return the value, so it is a counterexample. It is reported with its own outcome, `raises`, and the exception class, in place of observed flag values. `raises` counts as a violation for `on_violation` and exit status. The API returns HTTP 500 for such an evaluation. [P-10](../reports/s1/P-10.json)
- Every query records a raising evaluation as outcome `raises`, with its exception class and witness. For `never`, `split` and every EXP check, a violation requires evaluation to return values. Check for raises separately in scope and emit L18 **evaluation can raise** with the witness. This applies to EXP-2 when it uses an `always` template.
- SAT gives a candidate witness (ORRERY_SPEC.md §6–7); UNSAT gives PROVED; a timeout gives UNKNOWN.

### 8.2 Scope

- Each environment named by the invariant gets its own formula.
- A `within` expression is conjoined.
- Identity overrides are handled as in §7.12.

### 8.3 The measure for `split`

- **Assumption:** each hash site's residue is uniform on {0, …, 9997} and independent across sites `[unmeasured]`.
- **Fixed trait assignment τ.** Every payload P (the default, and each override with variants) has a guard G_P made of trait literals and bucket-interval literals at rollout sites. Its variant intervals I_{P,v} are constants (§7.9). Then:

  m_v(τ) = Σ over P of Pr[P wins | τ] × |I_{P,v}| / 9998

  Pr[P wins | τ] is computed exactly, as a rational, by enumerating the finite grid of site-interval cells induced by the precedence chain.
- **Quantifying over τ.** Partition trait space by the truth values of the trait literals in the relevant guards. Enumerate the satisfiable cells with AllSAT over those literals, and compute m_v exactly in each cell. There is a violation if any cell has |m_v − w_v| > t for some variant v.
- Track raising cells separately as L18. They furnish no variant values for the split comparison.
- Confirm a split or EXP-3 candidate with the fixed two-oracle pool protocol in ORRERY_SPEC §7.3.1.
- **Cost** grows exponentially with the number of relevant trait literals `[unmeasured]`; slicing (§8.7) keeps it small for typical experiments.
- A `$.`-named trait is part of τ. Where τ sets `$.identity.key`, a split on that property reads τ's value and no longer varies with the identity key. §8.8 sets the order of the search.

### 8.4 `diff`

- Compile the two documents, D¹ and D², with shared input variables.
- Δ = ⋁ over f of (out¹_f ≠ out²_f).
- Transition classes are the pairs of output vectors, restricted to the changed features; they are enumerated with AllSAT and blocking clauses.
- Include `raises` and its exception class as a distinct outcome for either document in a transition.
- Each class gets a witness (ORRERY_SPEC.md §6) and a region summary (§10.2).
- An optional identity count evaluates both documents on stored identities; this needs API or database access.

### 8.5 Mining templates for `init`

| Template | Query |
|---|---|
| Implication | always (enabled(a) implies enabled(b)) |
| Exclusion | never (enabled(a) and enabled(b)) |
| Trait gating | always (enabled(a) implies P), with P translated into DSL terms from the conditions guarding a's enabling payloads — for example, an end-anchored email REGEX becomes `endswith` |
| Variant range | always (variant(f) in V), with V the variants reachable today |

- A candidate is kept only if it is PROVED on the current document.
- Pairs (a, b) are limited to features that share segments or appear together in overrides; this keeps the number of queries below O(F²) in typical projects.

### 8.6 Experiment templates

E is the experiment flag, R its rollout segment with threshold N_R at site h_R, A the formula of R's frozen audience copy, and O_R the experiment's override in E's precedence chain. Let Q = A ∧ (h_R ≤ N_R) be intended eligibility and W_R be the condition that O_R wins on the path under evaluation. Evaluate EXP-1 through EXP-5 for API and Python SDK local assignment using each path's effective configuration. Handle finite identity exceptions as in §7.12 and list them in EXP-4. The `$.`-named trait default, witness label and opt-out of §8.8 apply to these checks. [S4 rollout](../reports/s4/running-document.json) · [S4 assignments](../reports/s4/assignments.json)

| Check | Violation formula, or method |
|---|---|
| EXP-1 | Q ∧ ¬W_R. Report the winning override and the trait region that pre-empts enrolment. |
| EXP-2 | ¬Q ∧ var_E ≠ control. Use the effective variant, including ordinary overrides outside the rollout. |
| EXP-3 | Condition the §8.3 split measure on W_R. Use the joint rollout and variant bucket cells, divide by the mass of W_R in each nonempty trait region, and compare with the configured weights at the existing tolerance. A region with no rollout winners has no split; EXP-1 checks pre-emption there. |
| EXP-4 | Enumerate stored identity overrides on E. Record the effective enabled state, value, variant and enrolment metadata on each path where available. |
| EXP-5 | Compare EXP-1 to EXP-3 before and after a segment write while the experiment runs, including changed witness regions or split results. Use the materialized rollout and effective precedence in each configuration. [S4 segment edits](../reports/s4/S4_REPORT.md#segment-edits) |
| EXP-6 | Emit the L10 finding if composite hashing is disabled. [P-11](../reports/s1/P-11.json) |

### 8.7 Slicing

The cone of influence of an invariant contains:

- the features its atoms reference, closed under dependencies;
- the segments used by those features' overrides;
- the traits those segments read.

Only the cone is encoded.

### 8.8 Context-path traits

Applies to `never`, `always`, `split` and the experiment checks that search for witnesses (EXP-1, EXP-2, EXP-3 and EXP-5, §8.6). Below, a witness for `split` or an EXP check is the trait assignment that shows the violation.

1. Solve with every `$.`-named trait missing. If SAT, report that witness.
2. Otherwise solve with those traits free (§7.15). If SAT, the verdict is VIOLATED. If UNSAT, it is PROVED.

- A reported witness that sets a `$.`-named trait is labelled **via context-path trait (F3)**. If step 1 was UNKNOWN, the label does not claim that no other witness exists.
- An invariant or an experiment pre-check may opt out with an explicit **trusted-traits assumption** (MASTER_BLUEPRINT.md §5.2, §7): no `$.`-named trait is ever set. Only step 1 runs, a PROVED verdict holds only under the assumption, and the certificate records it (§13).
- The assumption is the invariant author's statement. Turning `allow_client_traits` off does not establish it: stored traits still apply, and server-side keys can still send them. [F3 client traits off](../reports/wp04/probes/F3-client-traits-off.json)

### 8.9 Out-of-range integers

The engine raises on an integer MODULO operand too large for a float and on converting a trait operand with more than 4,300 digits (§6.7). WITNESS refuses these and `:semver` comparisons that fail to convert a trait version part beyond 4,300 digits (§6.5). An oversized configured constant is evaluated with the operator's ordinary semantics and reported as L17.

**Supported range.** A MODULO integer operand must convert to a float (magnitude below about 1.8 × 10³⁰⁸). Any integer that a condition reads, and any trait version part that a `:semver` comparison converts, must have at most 4,300 digits, Python's default limit. Whether the Flagsmith image changes the limit is `[unmeasured]`.

For each solve:

1. Restrict the affected integers to the supported range. If SAT, the witness stands: VIOLATED.
2. Otherwise solve again without the restriction. If UNSAT, the verdict is PROVED. If SAT, the answer depends on an out-of-range input: UNKNOWN, reason `integer-out-of-range`.

A MODULO condition therefore does not by itself make an invariant UNKNOWN. A VIOLATED witness from either §8.8 step takes precedence over this UNKNOWN. The raises described here are refusals, not `raises` counterexamples (§8.1).

---

## 9. Solving strategy

- **Theories:** strings (Unicode encoding), integers, floating point, enumerations.
- **Incremental solving:** one solver per environment; push and pop per invariant.
- **Case splitting:** on tag variables first, because their domain is small and finite. Conditions that are constant across all kinds are simplified at compile time.
- **Caching:** compiled segment formulas are cached by segment hash and shared across invariants.
- **Timeouts per query:** 1.0 s in the save-time gate and 30 s in the CLI by default `[unmeasured]`. A timeout gives UNKNOWN.
- **Parallelism:** invariants are solved in separate processes; environments in parallel.
- **Determinism:** canonical assertion order, fixed random seeds and a pinned Z3 version, as G8 requires.

---

## 10. Extraction

### 10.1 From a model to witness inputs

- **Traits:** tag_k and the component it selects.
- **Residues.** Each h_σ is generalized from a single value to the largest residue set consistent with the model's other choices. Because h_σ occurs only in interval literals, that set is the intersection of the intervals from the literals the model makes true. This gives R_σ.
- **Identifier constraints:** any string constraints on id or κ.
- The result is passed to the witness synthesizer (ORRERY_SPEC.md §6).

### 10.2 Region summaries

- Start from every guard literal (conditions as written, plus DSL atoms) that the model makes true.
- Drop literals one at a time while the remaining conjunction still implies the violation (checked by an UNSAT test of the conjunction with the violation negated).
- Render the remaining literals in the configuration's own terms. For example: "segment `staff`: email REGEX `.*@acme\.com` is true" and "email does not end with `@acme.com`".
- These summaries appear in 409 responses, `diff` reports and certificates.

### 10.3 Unsat cores

- Every configuration element — condition, rule, override, precedence fact, invariant clause — is asserted under a tracking literal.
- On UNSAT, the core is minimized by deletion within a budget and rendered as "the invariant holds because …", for certificates and `explain`.

### 10.4 Reasons for UNKNOWN

| Reason | Cause |
|---|---|
| Timeout | Solver limit reached |
| Abstraction | The model relies on abstract atoms that refinement could not settle (ORRERY_SPEC.md §7.4) |
| Concretization | The witness search exceeded its budget (ORRERY_SPEC.md §6.3) |
| Oracle B unavailable | Offline mode (ORRERY_SPEC.md §7.1) |
| Unsupported construct | For example, unconfirmed flag dependencies (§7.13) |

**Named refusals.** These names are shared with the reference specification (ORRERY_SPEC.md §3).

| Name | Refused input |
|---|---|
| `composite-hashing-disabled` | Composite identity hashing is off (L10) |
| `circular-flag-dependency` | A cycle of flag dependencies (§7.13) |
| `unsupported-jsonpath` | JSONPath beyond dotted names (§7.15) |
| `unmodelled-context-root` | `$.features` or `$.segments` |
| `flag-metadata` | A flag's `metadata` |
| `integer-out-of-range` | An integer or `:semver` part outside the supported range (§8.9) |

The reference specification refuses an input when evaluation reaches the construct. The compiler returns UNKNOWN, with the same name, for each invariant whose cone of influence contains it, so it covers every input the reference refuses; composite hashing disabled stops the whole environment, and `integer-out-of-range` follows §8.9.

---

## 11. Abstraction catalogue and soundness

| Construct | Abstraction | Why it is sound | Refinement |
|---|---|---|---|
| Unsupported REGEX construct | A fresh Boolean atom per (condition, subject term) | Any truth value is allowed, so every concrete behaviour is included | Lemma from the concrete evaluation of the model's string |
| REGEX on float traits (repr) | A fresh Boolean per (condition, x) | Same | Lemma for each concrete float |
| MODULO outside the exact-integer bounds | A fresh Boolean | Same | Lemma |
| SemVer precedence between prereleases | A fresh Boolean, constrained only by the (major, minor, patch) ordering | Same | Lemma |
| Independent hash sites | A free h_σ per site | Includes every realizable joint residue combination | None in the solver; a concretization failure gives UNKNOWN |
| PERCENTAGE_SPLIT on an unbounded trait source | An uninterpreted function of `str(value)` | Any function, including the real MD5-based one | Lemmas from concrete hashing |
| Code points above the Z3 maximum | Substitution by the maximum | Argument in §5.4 | G1 cases with such code points |
| Unknown context paths | Missing if P-16 confirms; otherwise a fresh value | Exact, or a superset | — |

**Soundness statement.** Suppose (i) every rule that is not abstracted is exact — fidelity F, which is empirical and measured by G1 and G2 — and (ii) every abstraction admits all concrete behaviours, which holds by construction for the rows above. Then an unsatisfiable abstract violation formula implies that no concrete identity violates the invariant.

---

## 12. Lints

Lints need no invariants. Their findings are warnings, unless an invariant or the gate configuration promotes them.

| Id | Lint | Detection | Basis |
|---|---|---|---|
| L1 | REGEX without an end anchor on a trait whose name suggests an email, domain or URL | Syntactic, plus a name heuristic | B3 |
| L2 | IN value with spaces around comma-separated elements | Syntactic | B4 |
| L3 | Condition on a boolean trait with a value other than `True`, `False`, `true` or `false` | Needs the trait's type, from invariant typing or observed traits | B2 |
| L4 | Ordering operator with a version-like constant and no `:semver` | Syntactic | B1 |
| L5 | NOT_EQUAL or NOT_CONTAINS on a trait that can be missing | Semantic: optionality from invariants or observed data | B5 |
| L6 | Empty rule, empty NONE rule, or segment without rules | Syntactic | B8 |
| L7 | Equal priorities among one feature's overrides | Syntactic | B9 |
| L8 | Variant weights that do not sum to 100 | Arithmetic | B11 |
| L9 | Dead segment (unsatisfiable) or shadowed override (can never win) | SMT: for an override o, ⟦seg(o)⟧ ∧ ¬(the guards of every higher-precedence candidate) is UNSAT | — |
| L10 | Composite identity hashing disabled. The API and Python SDK local evaluation picked different variants in the pinned fixture. | Check `use_identity_composite_key_for_hashing` before symbolic analysis. Emit a platform-divergence finding and stop symbolic analysis for the environment. | [P-11](../reports/s1/P-11.json) |
| L11 | Invalid REGEX, or a REGEX with catastrophic-backtracking structure | Python compile; structural heuristics, method chosen after the start `[unmeasured]` | B10 |
| L12 | MODULO with a zero, non-numeric or malformed value | Parse | P-13 |
| L13 | PERCENTAGE_SPLIT value outside [0, 100], or unparsable | Parse | P-15 |
| L14 | Condition constant that fails to cast for every kind the trait takes in observed data | Needs observed traits | B6 |
| L15 | Identity override on an identifier that SDK local evaluation drops, while the API applies it | Check the identifier against §7.12 | [F2](../reports/wp04/probes/F2.json) |
| L16 | A segment reads a `$.` property, so whoever sends traits can steer it | Syntactic | [F3 segments](../reports/wp04/probes/F3-segments.json) · [F3 experiment](../reports/wp04/probes/F3-experiment.json) |
| L17 | Condition constant contains more than 4,300 consecutive digits | Scan the configured constant during compilation and keep modeling its behavior | [WP04 report](../reports/wp04/WP04_REPORT.md#open-questions-for-the-human-lead). The default pinned admin serializer rejected a 4,301-digit value at its 1,000-character limit. [F6 document](../reports/wp04/probes/F6.json) |
| L18 | evaluation can raise | Search in scope during a `never`, `split` or EXP check. Record the witness and exception class. | §8.1 |

If P-10 shows that an invalid pattern can break evaluation for a whole environment, the finding is reported to Flagsmith privately before any public demo.

---

## 13. Certificate fields produced by the compiler

| Field | Content |
|---|---|
| Encoding version | Version of these rules, for replay |
| Path | SDK or API, for each invariant |
| Slicing summary | The features, segments and traits in each cone of influence |
| Abstractions used | For each invariant, which rows of §11 were involved |
| Query hashes | A hash of each serialized violation formula |
| Region summaries | For VIOLATED and DIVERGENT verdicts (§10.2) |
| Core summaries | For PROVED verdicts (§10.3) |
| Raises | Exception class and witness for outcome `raises`, with L18 where applicable (§8.1) |
| Assumptions | For each invariant, the trusted-traits assumption if it declares one (§8.8) |
| Witness labels | `via context-path trait (F3)` where it applies (§8.8) |
| Refusal reasons | For UNKNOWN from a refusal, its name (§10.4) |

The remaining certificate fields are listed in MASTER_BLUEPRINT.md §6.5.

---

## 14. Verification hooks

| Hook | Gate | What it checks |
|---|---|---|
| Reference-spec parity | G0 | The reference specification agrees with the engine; refusals are counted by name and reported separately |
| Substitution check | G1 | The encoding equals the engine on each concrete input (ORRERY_SPEC.md §3, §5) |
| Live parity | G2 | The API path agrees with the document path (ORRERY_SPEC.md §11) |
| Small-scope exhaustive | G3 | No UNSAT verdict has an enumerated counterexample (ORRERY_SPEC.md §10) |
| Planted faults | G4 | Recall on realistic faults (ORRERY_SPEC.md §9) |
| Determinism | G8 | Canonical query order and seeds give identical certificates |

---

## 15. Probe list (P-01 to P-18)

S1 ran against the pinned image using the API with transient identities, flagsmith-engine in-process with SDK-style mapping, and Python SDK local evaluation. Linked rows show approved measurements. The other rows retain the pre-event expectations.

| Probe | Behaviour | Method | Expected or measured | Spec sections |
|---|---|---|---|---|
| P-01 | String ordering (B1) | String trait `"10.2.1"` with GREATER_THAN `"9.0.0"`; then `"9.0.0:semver"` | false; then true `[code]` | Update §6.3 and §6.5 |
| P-02 | Boolean casting (B2) | Boolean trait true, EQUAL `"FALSE"`; boolean trait false, EQUAL `"0"` | true; false `[code]` | Update §6.2 |
| P-03 | REGEX anchoring (B3) | `.*@acme\.com` against `"x@acme.com.evil.io"`; `b` against `"abc"`; `abc$` against `"abc\n"` | true; false; true | Update §7.4 |
| [P-04](../reports/s1/P-04.json) | IN parsing (B4) | Test `"UK"` against `"US, UK"` and `["UK"]`. Test float 1.0, boolean true and integer 1 against `[1]`. Test a nested list. | CSV missed and the JSON string list matched. `[1]` matched only the integer. The nested list matched its string form. | §6.3, §6.6 and §7.6 |
| P-05 | Missing trait (B5) | Missing trait with every operator, including IN | false everywhere except IS_NOT_SET | Update §6.4 |
| P-06 | Cast failure (B6) | Integer trait, NOT_EQUAL `"abc"`; integer trait, GREATER_THAN `"7.5"` | false; false `[code]` | Update §6.2 |
| [P-07](../reports/s1/P-07.json) | Number-like strings (B7) | Test GREATER_THAN `"9"` with `"10"`, `"10\n"`, `" 10"`, `"+10"`, `"1_000"` and `"007"` on all three paths. | `"10"` compared true on all paths. The full-match conversion left the newline, space, plus and underscore inputs as strings. `"007"` became integer `7`. | §5.3, §6.1 and §7.1 |
| P-08 | Empty structures (B8) | Segment with no rules; rule with no conditions or sub-rules; empty NONE rule; ANY rule with conditions and no sub-rules | never matches; matches; matches; decided by its conditions | Update §7.10 |
| P-09 | Priority ties (B9) | Two matching overrides with equal priority, on each path | First in context order wins; order source per path unknown | Update §7.11 |
| P-10 | Invalid REGEX (B10) | Save a segment with REGEX `[` through the API; evaluate an identity | Unknown: rejected at save, an error reason, or an API error | Update §7.10 and lint L11 |
| [P-11](../reports/s1/P-11.json) | Hash keys (B11) | Compare buckets with composite hashing enabled and disabled. Compare the document key to `mv_hashing_seed`. | Buckets agreed with composite enabled. With it disabled, stored and fresh transient API identities diverged from SDK local variants. Both paths used `mv_hashing_seed`. | §5.1, §7.8, §7.9 and L10 |
| [P-12](../reports/s1/P-12.json) | Experiment shape (B12) | Create and start an experiment, compare assignments, and edit the source audience while it runs. | Both paths assigned variants. The rollout used the frozen audience copy after the source edit. Priority against competing overrides and exposure delivery are `[unmeasured]`. | §7.14 and §8.6 |
| P-13 | MODULO edges | Boolean trait; float trait; negative divisor; divisor 0 | Booleans may pass the numeric check; d = 0 may raise | Update §6.7 and §7.7 |
| P-14 | `:semver` edges | Invalid constant `"bad:semver"`; prerelease ordering; build metadata | Unknown | Update §6.5 |
| P-15 | PERCENTAGE_SPLIT boundaries | Values `"0"` and `"100"`; a value exactly equal to some P(n); a trait property as the source | Inclusive ≤ `[code]` | Update §7.8 |
| P-16 | Context paths | `$.identity.key`, `$.identity.identifier`, an unknown `$.x` | Resolved; resolved; Missing | Update §7.15 |
| P-17 | Identity overrides and transient identities | Identity override against a segment override; POST with `transient: true` for an identifier that has stored overrides | Identity override wins; stored overrides loaded `[code]` | Update §7.12 |
| P-18 | JSON edge values | Traits that are `null`, `NaN` / `Infinity` tokens, objects or arrays, very large integers | Unknown | Update §5.5 and §6.1 |

---

## 16. References

| Source | Used for | Tag |
|---|---|---|
| https://github.com/Flagsmith/flagsmith-engine (main): `flag_engine/segments/evaluator.py`, `flag_engine/segments/constants.py`, `flag_engine/utils/hashing.py`, `flag_engine/utils/types.py`, `flag_engine/context/mappers.py`, `flag_engine/context/types.py`, `CHANGELOG.md` | Operators, casting, rules, priorities, hashing, normalization, context schema, version | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/evaluation/services.py`, `api/evaluation/mappers.py` | API evaluation path and its mapper; `mv_hashing_seed`; identity hash keys | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/experimentation/services.py` | Experiment rollout representation | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/environments/sdk/views.py`, `api/environments/models.py`, `api/util/mappers/sdk.py` | Environment-document endpoint, cache behaviour, document mapper | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/environments/sdk/serializers.py`, `api/environments/identities/models.py`, `api/environments/identities/traits/models.py` | Transient identities; trait storage by JSON type | `[code]` |
| https://github.com/Flagsmith/flagsmith (main): `api/segments/serializers.py` | Segment flag-dependency validation | `[code]` |
| https://docs.flagsmith.com/sdk-api/sdk-v-1-environment-document | Environment-document endpoint | `[docs]` |
| https://github.com/Flagsmith/flagsmith-cli | `flagsmith environment document` | `[docs]` |
