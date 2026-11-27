# WITNESS — Master Blueprint

*Formal policy verification, counterexample confirmation and a save-time invariant gate for self-hosted Flagsmith*

| Field | Value |
|---|---|
| Status | Pre-event planning notes, written 2026-11-23. The hackathon starts 2026-11-26 08:00 IST. Rule 04 permits ideas, notes, sketches and research before the start; main coding and design work begins after it `[docs]`. This document contains no executable code. |
| Event and track | Toggle Wars: The Flagsmith Experimentation Hackathon — Track 03, *Build on Open Source Flagsmith* `[docs]` |
| Companion specifications | [ORRERY_SPEC.md](ORRERY_SPEC.md) — differential fuzzing, witness synthesis, confirmation, planted-fault benchmark · [COMPILER_PIPELINE.md](COMPILER_PIPELINE.md) — Flagsmith → IR → Z3 compilation |
| Planned platform pin | Open-source Flagsmith image at the release current on 2026-11-26 (v2.294.0 was the latest release on 2026-11-20 `[docs]`); flagsmith-flag-engine 11.x (the API declares `>=11.1.0,<12.0.0` `[code]`) |

> **Evidence tags.** `[docs]` — stated in official Flagsmith or hackathon documentation, read 2026-11-23. `[code]` — observed by reading source on the default branches of `Flagsmith/flagsmith`, `Flagsmith/flagsmith-engine` and `Flagsmith/flagsmith-common` on 2026-11-23; not executed, and not yet checked against the pinned release (spike S1 re-verifies every `[code]` item). `[unmeasured]` — a target, estimate, hypothesis or behaviour not yet measured or verified in this project. Untagged statements are design decisions of this project.

## Contents

1. Summary
2. Problem statement
3. Scope
4. Architecture
5. Invariant rule DSL
6. Enforcement surfaces
7. Experiment pre-check
8. Verification gates G0–G8
9. Day-1 spikes S1–S4
10. 84-hour build plan
11. Planned repository layout
12. Demo script
13. Compliance notes
14. Open questions
15. References

---

## 1. Summary

WITNESS checks a Flagsmith environment's targeting configuration against invariants that a team declares, for every possible identity at once.

1. The **compiler** turns the environment's configuration into SMT constraints (Z3) that encode flagsmith-engine's evaluation semantics, including its type-casting, number-like-string handling, missing-trait behaviour and MD5 bucketing ([COMPILER_PIPELINE.md](COMPILER_PIPELINE.md)).
2. The **prover** checks each invariant. An unsatisfiable violation query yields PROVED; a satisfiable one yields a candidate counterexample.
3. The **Orrery** turns a candidate into a concrete identity — trait values plus an identifier whose MD5 buckets land where the model requires — and confirms it with two independent evaluations: flagsmith-engine in-process, and Flagsmith's own API code path ([ORRERY_SPEC.md](ORRERY_SPEC.md)).
4. **Enforcement surfaces** apply the verdicts: a save-time gate inside self-hosted Flagsmith, a webhook watcher, a CLI, a GitHub Action, and deterministic proof certificates (§6).

Verdict classes:

| Verdict | Meaning | Can block a save |
|---|---|---|
| PROVED | The violation query is unsatisfiable under the encoding. Correctness depends on encoding fidelity (gates G1, G3) and on the abstractions being over-approximations (COMPILER_PIPELINE.md §11). | No |
| VIOLATED | A concrete identity violates the invariant, and both confirmation oracles agree. | Yes, for `block` invariants in enforcing environments |
| DIVERGENT | The two confirmation oracles disagree about a candidate identity. Reported as a platform or path finding, not as a violation. | No |
| UNKNOWN | Solver timeout, an abstraction that could not be refined, or a witness that could not be concretized within budget. | Only if the invariant sets `on_unknown: block` |

---

## 2. Problem statement

### 2.1 Configuration changes have no semantic pre-check in open-source Flagsmith

- Segment rule edits apply immediately, are not versioned, and affect every environment in the project, because segments are project-level rows `[code]`.
- Feature versioning v2 adds drafts and explicit publishing per environment; enabling it on an environment is irreversible `[docs]`. Versioning records changes; it does not evaluate their effect.
- Change Requests (multi-person approval) are available on the Scale-Up and Enterprise plans `[docs]`. In self-hosting they ship in the private Enterprise image as part of "Workflows" `[docs]`. The open-source settings expose no hook for validating configuration writes; optional apps load only when private packages are installed `[code]`.

### 2.2 Evaluation behaviours that are easy to misjudge

These behaviours motivate the tool. Each is re-verified on the pinned image during S1; probe definitions are in COMPILER_PIPELINE.md §15.

| ID | Behaviour | Evidence | Probe |
|---|---|---|---|
| B1 | Ordering operators on string traits compare lexicographically, so `"10.2.1" > "9.0.0"` is false unless the condition value carries the `:semver` suffix. | `[code]` | P-01 |
| B2 | For boolean traits, the condition value is cast as "not in {`False`, `false`}"; `"FALSE"`, `"0"` and `""` all cast to true. | `[code]` | P-02 |
| B3 | REGEX applies Python `re.match` to `str(value)`: anchored at the start only, not a full match. `.*@acme\.com` matches `x@acme.com.evil.io`. | `[code]` | P-03 |
| B4 | IN preserves whitespace when splitting CSV and tries JSON first for a value starting with `[`. JSON list members are stringified. `[1]` matches integer `1` and misses float `1.0` and boolean `true`. | Measured | [P-04](../reports/s1/P-04.json) |
| B5 | A missing trait makes every operator except IS_SET and IS_NOT_SET false — including NOT_EQUAL and NOT_CONTAINS. IN handles missing values on a separate code path; its result is confirmed in P-05. | `[code]` | P-05 |
| B6 | A condition value that fails to cast to the trait's type makes the condition false, including NOT_EQUAL. | `[code]` | P-06 |
| B7 | The API preserves incoming numeric strings in the raw trait context. The engine normalizes them when resolving condition operands on both evaluation paths. `"10"` becomes integer `10`, `"1.50"` becomes float `1.5`, and `"10\n"` remains a string. | Measured | [P-07](../reports/s1/P-07.json) |
| B8 | A segment with no rules never matches; a rule with neither conditions nor sub-rules matches everything, including a NONE-type rule. | `[code]` | P-08 |
| B9 | The lowest priority number wins across all matching segment overrides; ties keep the first segment in context order. | `[code]` | P-09 |
| B10 | REGEX compiles the pattern without catching `re.error`; what an invalid pattern does to API evaluation is unknown. | `[code]` + `[unmeasured]` | P-10 |
| B11 | Multivariate evaluation hashes the feature's `mv_hashing_seed` and the identity key. With composite hashing enabled, both paths used `"{env_key}_{identifier}"`. With it disabled, the API used the stored identity ID or the bare identifier for a new transient identity. SDK local evaluation still used the composite key and selected different variants for the tested identities. | Measured | [P-11](../reports/s1/P-11.json) |
| B12 | An experiment has a system segment `experiment-<id>-rollout` with an ALL rule for PERCENTAGE_SPLIT on `$.identity.key`. The tested rollout kept a frozen audience copy in a separate ALL wrapper. Its segment override carried the variant weights, and the default weights were already zero in the draft document. | Measured | [P-12](../reports/s1/P-12.json) |

**Correction to the project brief.** The brief lists SEMVER among the 14 operators. In the engine source, semver is a `:semver` suffix on the condition value that changes how comparison operators parse the trait, and the 14th operator is PERCENTAGE_SPLIT `[code]`. Both are covered in COMPILER_PIPELINE.md §6.

---

## 3. Scope

**In scope (v1)**

- Self-hosted open-source Flagsmith at the pinned image, with flagsmith-flag-engine 11.x.
- Identity-level evaluation semantics on two paths: the remote API path and the Python SDK local-evaluation path. The API's remote evaluation calls flagsmith-engine; no separate Django-level matcher exists on that path `[code]`.
- Symbolic evaluation uses composite identity keys. A disabled `use_identity_composite_key_for_hashing` setting is an environment-level platform-divergence finding (L10 in COMPILER_PIPELINE.md §12). WITNESS stops symbolic analysis for that environment. [P-11](../reports/s1/P-11.json)
- Invariants over flag enabled state, value and variant, traits, identifiers and Flagsmith segments (§5).
- Experiment pre-checks for API and Python SDK local assignment, using the rollout segment's frozen audience copy (§7). [P-12](../reports/s1/P-12.json)
- Lints that need no invariants (COMPILER_PIPELINE.md §12).

**Out of scope (v1)**

- Local-evaluation engines in non-Python SDKs (JS, Go, Java, .NET, Ruby, Rust, …). Their semantics may differ and are not modelled.
- Edge API and DynamoDB deployments.
- Enforcement on Flagsmith Cloud. Cloud users get watch mode only (§6.2).
- Analysis of application code that consumes flags.
- Environment-level (identity-less) evaluation, except as a lint.

---

## 4. Architecture

### 4.1 Components

| ID | Component | Responsibility | Runs in | Specification |
|---|---|---|---|---|
| C1 | Extractor | Obtains environment documents or evaluation contexts: HTTP (server-side key), CLI, or in-transaction from the API's own mappers | Sidecar; gate middleware | COMPILER_PIPELINE.md §3 |
| C2 | Compiler | Builds the IR and the Z3 encoding | Sidecar; CLI | COMPILER_PIPELINE.md §4–7 |
| C3 | Prover | Runs `prove`, `diff`, `explain` and `init` queries; caches compiled fragments | Sidecar; CLI | COMPILER_PIPELINE.md §8–10 |
| C4 | Witness synthesizer | Renders trait values and searches identifiers that hit the required MD5 buckets | Sidecar; CLI | ORRERY_SPEC.md §6 |
| C5 | Confirmation oracles | Oracle A: flagsmith-engine in-process. Oracle B: the API's evaluation service (in-transaction at save time; HTTP otherwise) | Sidecar (A); gate middleware or HTTP (B) | ORRERY_SPEC.md §7 |
| C6 | Save-time gate | Django middleware in a derived Flagsmith image | Flagsmith API container | §6.1 |
| C7 | Watcher | Receives audit-log webhooks and re-proves | Sidecar | §6.2 |
| C8 | CLI | `witness init`, `prove`, `diff`, `explain` | Developer machine; CI | §6.4 |
| C9 | GitHub Action | CI wrapper around the CLI | GitHub runners | §6.3 |
| C10 | Orrery | Differential fuzzing, exhaustive checks, planted-fault benchmark, performance runs | Developer machine; CI | ORRERY_SPEC.md |

### 4.2 Deployment topology

The official repository's compose file defines `postgres`, `migrate-db`, `flagsmith` (the `serve` command, port 8000) and `flagsmith-task-processor` (the `run-task-processor` command), with `TASK_RUN_METHOD=TASK_PROCESSOR` and `EXPERIMENTATION_ENABLED=true` `[code]`. WITNESS adds a compose override (planned) that:

1. Replaces the image of `flagsmith` — and of `flagsmith-task-processor`, so both run the same code — with a derived image: the pinned official image plus the gate package and a settings module (§6.1.1).
2. Adds a `witness` sidecar service: compiler, prover, witness synthesizer, Oracle A, watcher and certificate store.
3. Sets the cache controls `CACHE_FLAGS_SECONDS`, `CACHE_ENVIRONMENT_DOCUMENT_SECONDS` and `GET_IDENTITIES_ENDPOINT_CACHE_SECONDS` to 0 in test instances. These settings exist `[code]`; their defaults are `[unmeasured]`.

The solver runs only in the sidecar. The middleware stays thin: it builds contexts, calls the sidecar and runs Oracle B.

### 4.3 Diagram

```text
  Dashboard or admin API client
              |  POST / PUT / PATCH / DELETE  (admin authentication)
              v
  +------------------ flagsmith (derived image) ------------------------+
  |  WITNESS gate middleware                                            |
  |   1. open transaction; take per-project advisory lock               |
  |   2. build BEFORE contexts from the database (cache bypassed)       |
  |   3. run the unchanged Flagsmith view                               |
  |   4. build AFTER contexts                                           |
  |   5. call sidecar /verify  ------------------------------+          |
  |   6. Oracle B: API evaluation service, in-transaction    |          |
  |   7. commit, or roll back and return 409                 |          |
  +----------------------------------------------------------|----------+
                                                             v
  +------------------------- witness sidecar ---------------------------+
  |  Extractor -> Compiler (IR -> Z3) -> Prover -> Witness synthesizer   |
  |  -> Oracle A (flagsmith-engine)      Watcher      Certificate store  |
  +---------------------------------------------------------------------+

  SDK traffic (X-Environment-Key authentication) bypasses the gate.
```

### 4.4 Data flows

**F1 — save-time.** An admin write enters the middleware; the middleware builds before and after contexts inside one transaction; the sidecar compiles only the invariants and features affected by the change (cone-of-influence slicing, COMPILER_PIPELINE.md §8.7), returns candidate violations with synthesized witnesses already confirmed by Oracle A; the middleware runs Oracle B; the verdict decides commit or rollback (§6.1.3).

**F2 — watch.** An audit-log webhook arrives; the watcher verifies its HMAC signature, fetches the affected environment documents, proves the invariants against them, compares the result with the last proven state, then alerts and optionally reverts (§6.2).

**F3 — CLI and CI.** An environment document is read from a file or fetched live; the CLI runs `prove` or `diff`, writes a certificate and exits with a status code (§6.3, §6.4).

### 4.5 Failure handling

| Condition | Advisory environment | Enforcing environment |
|---|---|---|
| Sidecar unreachable, or `/verify` exceeds `T_gate` (default 3 s `[unmeasured]`) | Commit; warning header and log entry | Per-environment `on_unavailable`: `deny` (default; HTTP 503, code `witness_unavailable`) or `allow` |
| Context build error | Commit; warning | Deny (HTTP 503, code `witness_error`) |
| Verdict UNKNOWN | Commit; warning | Per invariant `on_unknown`: `warn` (default) or `block` (HTTP 409, code `witness_unknown`) |
| Verdict DIVERGENT | Commit; warning and divergence report | Commit; warning and divergence report |
| Verdict VIOLATED, `block` invariant | Commit; warning | Roll back; HTTP 409, code `witness_violation` |
| Verdict VIOLATED, `warn` invariant | Commit; warning | Commit; warning |

Break-glass: a container environment variable disables the gate entirely, at the cost of a restart. Writes to the WITNESS control project are never blocked (§6.1.6).

---

## 5. Invariant rule DSL

### 5.1 Principles

- Invariants state intent in WITNESS's own exact semantics, not in Flagsmith's operator semantics. Comparing intent against configuration is only meaningful if the two are expressed independently.
- There are three kinds of invariant: `never`, `always` and `split`.
- The host file format (YAML-hosted expressions are planned) is fixed after the start. This section defines fields, grammar and meaning, not a file schema.

### 5.2 Invariant record fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Stable identifier, used in certificates and 409 responses |
| `kind` | yes | `never`, `always` or `split` |
| `environments` | yes | Environment names or keys the invariant applies to |
| `within` | no | An expression that restricts the quantified identities |
| `expr` | for `never` / `always` | Boolean expression (§5.3) |
| `split` | for `split` | Feature name, variant→weight map, tolerance |
| `on_violation` | no | `block` (default) or `warn` |
| `on_unknown` | no | `warn` (default) or `block` |
| `paths` | no | Evaluation paths checked: `api` (default), `sdk`, or both (§7 of ORRERY_SPEC.md) |
| `trusted_traits` | no | An explicit assumption that no trait is named like a `$.` context path. Off by default. Recorded in the certificate (COMPILER_PIPELINE.md §8.8) |
| `description`, `owner` | no | Human context, shown in reports |

### 5.3 Expression grammar (draft notation)

```text
expr        := implication
implication := disjunction [ "implies" implication ]
disjunction := conjunction { "or" conjunction }
conjunction := negation { "and" negation }
negation    := "not" negation | atom
atom        := "true" | "false" | "(" expr ")"
             | "enabled(" FEATURE ")"
             | "value(" FEATURE ")" cmp literal
             | "variant(" FEATURE ")" ( "==" | "!=" ) STRING
             | "variant(" FEATURE ")" "in" list
             | "set(" TRAIT ")"
             | "trait(" TRAIT ")" trait_pred
             | "identifier" string_pred
             | "segment(" SEGMENT ")"
trait_pred  := cmp literal | "in" list | string_pred
             | "semver" cmp STRING | "is" kind
string_pred := "startswith" STRING | "endswith" STRING | "contains" STRING
             | "matches" STRING
cmp         := "==" | "!=" | "<" | "<=" | ">" | ">="
kind        := "string" | "int" | "float" | "bool"
literal     := STRING | INTEGER | FLOAT | "true" | "false"
list        := "[" literal { "," literal } "]"
```

### 5.4 Typing and evaluation rules

| Construct | Rule |
|---|---|
| `trait(K) cmp INTEGER\|FLOAT` | True only if K holds an integer or float and the numeric comparison holds. No string-to-number coercion. |
| `trait(K) cmp STRING` | True only if K holds a string; `<` and `>` use code-point order. |
| `trait(K) == true\|false` | True only if K holds a boolean equal to the literal. |
| String predicates | Apply only to string-valued traits. `matches` uses full-match semantics, deliberately unlike Flagsmith's prefix-anchored REGEX. |
| `semver` | True only if K holds a string that parses as SemVer 2.0 and the comparison holds; the parser library is chosen after the start `[unmeasured]`. |
| `value(F) cmp literal` | Compares the evaluated value with a JSON-typed literal; a type mismatch gives false. |
| `segment(S)` | True if the identity matches Flagsmith segment S under Flagsmith's semantics. This is the one place an invariant deliberately uses Flagsmith semantics, typically for scoping. |
| Missing traits | Every trait atom is false for a missing trait, except `not set(K)`. |

### 5.5 Meaning of each kind

The domain of quantification is every identifier string combined with every trait map over the referenced keys, where each key is either missing or holds a string, integer, float or boolean. The referenced keys include the `$.` properties that referenced conditions read, unless the invariant declares `trusted_traits` (COMPILER_PIPELINE.md §8.8). The scalar normalization in COMPILER_PIPELINE.md §6.1 applies to both evaluation paths before the DSL compares these typed values. Identity overrides are checked separately by enumeration, because they form a finite list. [P-07](../reports/s1/P-07.json)

| Kind | Holds when | Violation query |
|---|---|---|
| `never E` | No identity in scope satisfies E | Scope(x) ∧ ¬raises(x) ∧ E(x) is satisfiable |
| `always E` | Every identity in scope evaluates without raising and satisfies E | Scope(x) ∧ (raises(x) ∨ ¬E(x)) is satisfiable |
| `split F {v: w, …} tolerance t` | For every trait assignment in scope, each variant's share of the identity-key bucket grid is within t of its weight | Some trait assignment τ in scope and some variant v have \|m_v(τ) − w_v\| > t (COMPILER_PIPELINE.md §8.3) |

The `split` measure assumes MD5-derived buckets are uniformly distributed over identity keys `[unmeasured]`.

Every query records an evaluation that raises with the outcome `raises`, its exception class and its witness. It blocks and exits like a violation for `always`. For `never`, `split` and the EXP checks, it produces the separate lint **evaluation can raise** (COMPILER_PIPELINE.md §8.1, §12). The API returned HTTP 500 in the measured case (B10).

### 5.6 Examples

| Id | Kind | Expression or specification | Intent |
|---|---|---|---|
| `admin-panel-staff-only` | always | `enabled(admin_panel) implies trait(email) endswith "@acme.com"` | Only staff addresses see the admin panel |
| `checkout-needs-payments` | never | `enabled(new_checkout) and not enabled(payments_v2)` | The new checkout never runs without the new payments service |
| `eu-no-ai-recs` | never | `trait(country) in ["DE","FR","IT","ES","NL"] and enabled(ai_recs)` | AI recommendations stay off for the listed countries |
| `v10-gets-checkout` | always | `(trait(app_version) semver >= "10.0.0") implies enabled(new_checkout)` | Every app version from 10.0.0 receives the new checkout |
| `checkout-cta-split` | split | `checkout_cta {control: 50, cta_v1: 50}`, `within segment("all-users")`, tolerance 0.5 | The split matches the configured weights |

---

## 6. Enforcement surfaces

### 6.1 Save-time transactional gate (self-hosted)

#### 6.1.1 Packaging and loading

- The derived image starts from the pinned official image, published as `flagsmith/flagsmith:<tag>` `[docs]`.
- The official image sets `DJANGO_SETTINGS_MODULE=app.settings.production` as an image environment variable, and the CLI entrypoint only applies a default with `setdefault`, so a different value set at runtime is honoured `[code]`.
- `app.settings.production` imports the common settings and changes only the page size `[code]`. The WITNESS settings module imports the production settings and inserts one middleware.
- Position: after `AuthenticationMiddleware` (the gate needs `request.user`), and before `telemetry.middleware.ClientUsageLoggerMiddleware` (commented "must come last") and before the Axes middleware that is appended when `ENABLE_AXES` is on (default on; commented "must be the last item") `[code]`.
- The open-source image runs as the `nobody` user `[code]`, so the gate's files must be world-readable.
- This is a settings-module override, not a supported plugin API; no plugin hook exists `[code]`. Settings paths may change between releases, so the image is pinned and the override is re-checked on every upgrade.
- **D1 requires `TASK_RUN_METHOD=TASK_PROCESSOR`.** The gate's settings guard refuses startup in other task modes. [Gate requirements](../admission/README.md) · [S2 rollback evidence](../reports/s2/S2_REPORT.md)

#### 6.1.2 Request classification

- **Gated:** POST, PUT, PATCH and DELETE requests authenticated as a user session, user token or organisation API key.
- **Bypassed:** requests authenticated with an environment key. The SDK views for the environment document and for events use `EnvironmentKeyAuthentication` `[code]`; that the identities, flags and traits views do the same is `[unmeasured]` and checked in S3. Also bypassed: GET, HEAD and OPTIONS, and writes to the WITNESS control project.
- Classification uses the authentication class first and the URL second, which is more robust than a list of paths.
- **Affected environments.** Derived from URL parameters: an environment key or id maps to that environment; a project, feature or segment id maps to every environment in that project. An unmapped mutating endpoint maps to every environment that has invariants in the same organisation. The cost of that fallback is `[unmeasured]`.

#### 6.1.3 Transaction protocol

1. Open `transaction.atomic()` around the view call. Flagsmith does not enable `ATOMIC_REQUESTS` `[code]`, so the gate owns the outermost transaction, and atomic blocks inside views become savepoints.
2. Take a PostgreSQL advisory transaction lock keyed by project id. This serializes gated writes per project and prevents write skew between concurrent saves under the configured READ COMMITTED isolation level `[code]`.
3. Build the BEFORE contexts for the affected environments directly from the database. The environment-document accessor uses a cache when `CACHE_ENVIRONMENT_DOCUMENT_SECONDS > 0` or in PERSISTENT mode `[code]`, so the gate calls the mappers directly.
4. Run the unchanged Flagsmith view.
5. If the response is not 2xx, roll back and return the response unchanged.
6. Build the AFTER contexts on the same connection, which sees the uncommitted state.
7. Call the sidecar's `/verify` with the environment ids, canonical before and after documents, the invariant set version and request metadata (user, endpoint).
8. The sidecar returns per-invariant verdicts. Candidate violations carry witnesses already confirmed by Oracle A.
9. The middleware runs Oracle B: the API's own evaluation service (`api/evaluation/services.py` `[code]`), applied to each witness as an unsaved identity inside the transaction. Whether that service can be called from middleware is checked in S2 `[unmeasured]`.
10. Decide per §4.5: roll back with HTTP 409, or commit. On commit, attach warnings to a response header and record the certificate.

#### 6.1.4 Rollback residue

| Side effect | Mechanism | Rolled back with the gate's transaction | Evidence |
|---|---|---|---|
| Feature, feature-state, segment and override rows | ORM writes | Yes | `[code]` |
| Segment revision clone on update | ORM write inside the serializer's atomic block | Yes | `[code]` |
| Audit-log rows, plus the hook that updates `Environment.updated_at` and enqueues `process_environment_update` | ORM writes and task enqueue | Yes | `[code]` |
| Task-processor tasks (document rebuild, webhooks, audit tasks) | With `TASK_PROCESSOR`, `.delay()` inserts a task row in the current transaction | Yes, in the compose setup (`TASK_RUN_METHOD=TASK_PROCESSOR`) | `[code]` |
| Same, with `SEPARATE_THREAD` | Threads start on commit | Yes, never started | `[code]` |
| Same, with `SYNCHRONOUSLY` | Runs inline before commit | **No** — enforcing mode refuses to start under this setting | `[code]` |
| History records (`simple_history`) | ORM writes | Yes | `[code]` |
| Version-publish signal receivers | Task enqueue via `.delay()` | Yes, under `TASK_PROCESSOR` | `[code]` |
| GitHub/GitLab integration calls | Synchronous HTTP | **No** — documented limitation; disabled in the demo | `[code]` |
| DynamoDB writes (Edge) | External store | **No** — out of scope | `[code]` |

#### 6.1.5 HTTP 409 response contract

| Field | Content |
|---|---|
| `code` | `witness_violation` (or `witness_unknown` when `on_unknown: block`) |
| `invariant` | Invariant id and description |
| `environment` | Environment name and key |
| `witness` | Identifier and trait values exactly as sent to the oracles, labelled `via context-path trait (F3)` when it sets a `$.`-named trait |
| `observed` | Per relevant feature: enabled, value, variant and reason, from Oracle A and from Oracle B; for `raises`, the exception class or HTTP status from each |
| `region` | A human-readable summary of the violating identities, e.g. "email matches `.*@acme\.com` and does not end with `@acme.com`" (COMPILER_PIPELINE.md §10.2) |
| `certificate` | Certificate id |
| `proof_certificate` | Canonical certificate contents for the confirmed denial (§6.5) |
| `proof_run` | Companion measurements for the invariant and oracle confirmation |
| `reason` | Reason for a blocked UNKNOWN, including a named compiler refusal when one applies |
| `mode` | The environment's mode at decision time |

The stock dashboard showed a generic error toast in S2. D1 uses the sidecar's notification channel to show the structured denial details after rollback. The demo shows the notification beside the dashboard. [S2 screenshot](../reports/s2/dashboard-409.png) · [S2 response body](../reports/s2/dashboard.json)

#### 6.1.6 Mode control through a Flagsmith flag

- A dedicated project, `witness-control`, holds a multivariate flag `witness_mode` with the values `off`, `advisory` and `enforcing`.
- The gate evaluates it in-process, through the same API evaluation service used for Oracle B, with the target environment's key as the identity and the project and environment names as traits. Per-environment modes are set with segment overrides or identity overrides. Reading the mode does not depend on the sidecar, so an administrator can always switch an environment to advisory.
- The value is cached per request. The default for an environment with no override is `advisory`.
- Writes to `witness-control` are never blocked, which prevents lockout.
- Built-in advisory invariants check the control project itself, for example a warning when a production environment is set to `off`.

#### 6.1.7 Choke points (confirmed in S3)

| Change type | Endpoint | Notes |
|---|---|---|
| Version create (with `publish_immediately`) | `POST …/environments/{env}/features/{feature}/versions/` | Already atomic internally `[code]`; path shape per docs `[docs]` |
| Version publish | `POST …/versions/{uuid}/publish/` | Not atomic internally; the gate's transaction makes it atomic `[code]` |
| Legacy feature-state writes | feature-state endpoints | Return 400 on v2 environments `[docs]`; gated in non-v2 environments |
| Segment create, update, delete | project segment endpoints | Atomic, immediate and project-wide `[code]` |
| Segment overrides and priorities | feature-segment endpoints | Atomic in the service layer; GitHub/GitLab dispatch happens outside it `[code]` |
| Multivariate options | project-level option endpoints | Affect every environment in the project |
| Feature create and delete; environment settings that change semantics | various | Gated by the catch-all classification |
| Identity overrides | admin identity endpoints | Gated; identity overrides apply immediately even where Change Requests exist `[docs]` |

A version scheduled for the future (`live_from`) is verified as if it were live, and the certificate records `live_from`. The publish receivers delay the document rebuild until `live_from` `[code]`.

#### 6.1.8 Performance budget

- Gate overhead for admin writes: p95 < 1.5 s `[unmeasured]`.
- Overhead on SDK requests, which only pass the classification check: p95 < 5 ms `[unmeasured]`.

### 6.2 Watch mode (Cloud and fallback)

- **Input.** Audit-log webhooks: one POST per audit event, optionally signed with HMAC-SHA256 in `X-Flagsmith-Signature` `[docs]`. The payload carries no previous or new values `[docs]`, so the watcher keeps the last proven document for each environment.
- **On each event.** Debounce per environment (default 2 s), then fetch the document from `GET /api/v1/environment-document/` with a server-side key (`ser.` prefix, `X-Environment-Key` header) `[code]` `[docs]`. Prove the invariants, diff against the last proven state, and alert through Slack or a GitHub issue.
- **Optional auto-revert** (off by default). On v2 environments, republish the previous version; on legacy environments, restore the previous feature states through the admin API.
- **Self-hosting.** Webhooks to private-network targets need `SSRF_ALLOWED_HOSTS` `[docs]`.
- **Cloud.** Whether audit-log webhooks are available on each SaaS plan is not stated `[docs]`. The alternative is polling the environment document (SDKs poll every 60 s by default `[docs]`). The environment-document endpoint counts towards Cloud request quotas `[docs]`.

### 6.3 CI mode (GitHub Action)

- **Inputs:** the environment-document source (a live fetch with a secret server-side key, or a file produced by a flags-as-code workflow), the path to the invariant file, and the mode.
- **Outputs:** a certificate artifact, a job summary listing verdicts and witnesses, and an exit status.
- The Flagsmith CLI v2 provides `environment document`, and CI authentication through OIDC with `Flagsmith/setup-cli` `[docs]`.

### 6.4 CLI

| Command | Input | Output | Exit status |
|---|---|---|---|
| `witness init` | Environment document(s) | Candidate invariants mined from the current configuration, for a person to curate | 0 |
| `witness prove` | Environment document(s) and invariants | A certificate with a verdict per invariant | 0 all proved · 1 any violated · 2 unknown only · 3 error |
| `witness diff` | Two environment documents, or one environment at two versions | Transition classes (which identities change flags, and how), each with a witness and a region summary; optionally a count of stored identities affected | 0 no change · 1 changes found · 3 error |
| `witness explain` | Environment document, identifier, traits | A per-segment, per-condition evaluation trace including each cast, cross-checked against the engine's reason string | 0 · 3 error |

- **Mining templates for `init`.** Implication `enabled(a) implies enabled(b)`; exclusion `not (enabled(a) and enabled(b))`; trait gating `enabled(a) implies P`, with P drawn from the segments that guard `a`; variant ranges. A candidate is kept only if it is PROVED on the current document. Candidates are ranked by how many configuration elements support them; a person accepts or rejects each one.
- **Reasons available from the engine:** `TARGETING_MATCH; segment=<name>`, `SPLIT; weight=<w>`, `DEFAULT`, `STATIC`, `ERROR; code=CIRCULAR_DEPENDENCY` `[code]`.

### 6.5 Proof certificates

| Field | Content |
|---|---|
| Certificate id | Hash of the certificate's canonical contents |
| Versions | WITNESS, Flagsmith, flagsmith-flag-engine and Z3 versions; encoding version |
| Inputs | SHA-256 of each canonical environment document; hash of the invariant set |
| Solver settings | Random seed, timeouts, abstraction set in use |
| Per invariant | Verdict, abstractions involved, assumptions (`trusted_traits`), witness with its label and both confirmation records (VIOLATED), unsat-core summary (PROVED), reason (UNKNOWN; refusals by name), outcome `raises` with the exception class where it applies |
| Replay | The command and inputs needed to recompute the certificate |

Certificates use canonical ordering and fixed seeds, so the same inputs give byte-identical output (gate G8).
Compute the ID from the canonical JSON contents with the ID field omitted.
Record measured per-invariant wall-clock latency in a companion run report keyed
by the certificate ID. The admission response exposes the confirmed denial's
certificate and companion measurements as separate objects. To replay that
certificate, rerun the protected write against the before snapshot identified
by its hash, using the same invariant set and settings.

---

## 7. Experiment pre-check

**Basis.**

- Experiments are stored as a system segment plus a segment override, and the default variant weights are zeroed when the rollout is created. For a configured audience, use the system segment's frozen copy of the audience rules (B12). In the running fixture, an edit to the source audience was accepted and the rollout continued to use its original copy. A direct edit to the system segment returned HTTP 404. [P-12](../reports/s1/P-12.json)
- A flag can be in only one active experiment, and its configuration is locked while it runs `[docs]`.
- Pre-checks cover assignment through both the API and Python SDK local evaluation. The tested SDK returned the assigned variant and `in_experiment` metadata. [P-12](../reports/s1/P-12.json)
- Exposure event delivery is `[unmeasured]`. [P-12](../reports/s1/P-12.json)

| Check | Statement | Method |
|---|---|---|
| EXP-1 | Within the rollout bucket and the frozen audience, no higher-precedence override pre-empts the experiment. | `never` query over the precedence chain on each path. [P-12](../reports/s1/P-12.json) |
| EXP-2 | Identities outside the frozen audience or rollout bucket receive control. | `always` template on the effective variant, including ordinary overrides. Raising evaluations produce the separate lint. [S4 assignments](../reports/s4/assignments.json) |
| EXP-3 | The variant split among identities assigned by the rollout override matches the experiment's configured weights. | `split` query over the joint rollout and variant buckets, conditioned on the rollout override winning. [S4 rollout](../reports/s4/running-document.json) |
| EXP-4 | Identity overrides on the experiment flag are listed; each one can contaminate the experiment. | Enumerate stored identities and inspect their effective assignment on each path. [S4 assignments](../reports/s4/assignments.json) |
| EXP-5 | While an experiment runs, segment edits that would change the results of EXP-1 to EXP-3 are denied (enforcing) or reported (advisory). | Compare both effective precedence chains before and after the edit, with the materialized audience copy. [S4 segment edits](../reports/s4/S4_REPORT.md#segment-edits) |
| EXP-6 | The environment uses the composite identity key for hashing. | L10 finding when composite hashing is disabled. [P-11](../reports/s1/P-11.json) |

EXP-1, EXP-2, EXP-3 and EXP-5 follow COMPILER_PIPELINE.md §8.8: a finding that needs a `$.`-named trait is labelled **via context-path trait (F3)**, and a pre-check may opt out with an explicit `trusted_traits` assumption, recorded in its certificate. [F3 experiment](../reports/wp04/probes/F3-experiment.json)

In S4, the system override had priority 2, and ordinary overrides at priorities 0 and 1 took precedence when their rules matched. Read the effective override chain for each path. Other priority arrangements are `[unmeasured]` by S4. [S4 rollout](../reports/s4/running-document.json) · [S4 assignments](../reports/s4/assignments.json)

---

## 8. Verification gates G0–G8

All thresholds are targets `[unmeasured]`. The Verifier owns the gate reports (§10.1).

| Gate | What it checks | Pass criterion | Cadence | Artifact |
|---|---|---|---|---|
| G0 | An executable reference specification, written from the pinned engine source, agrees with flagsmith-engine | 0 disagreements on ≥ 100,000 generated cases. Refused cases do not count toward the 100,000; they are reported separately, with the refusal rate per reason | From Day 1, continuous | Reference-spec report |
| G1 | 1,000,000 generated cases: the compiled Z3 encoding against flagsmith-engine (ORRERY_SPEC.md §5) | 0 divergences | 10,000-case smoke run per compiler commit; full run nightly and on each release candidate | G1 report and regression corpus |
| G2 | 10,000 cases against the live self-hosted API, using transient identities (ORRERY_SPEC.md §11) | 0 unexplained divergences; every API-versus-engine difference classified as a platform divergence | Daily | G2 report |
| G3 | Small-scope exhaustive check: in bounded domains, every PROVED verdict has no counterexample and every witness confirms (ORRERY_SPEC.md §10) | 0 contradictions | Each release candidate | G3 report |
| G4 | Planted-fault benchmark: 200 faulted configurations and 50 clean controls (ORRERY_SPEC.md §9) | Recall ≥ 98% on faults that truly violate an invariant; 0 false VIOLATED reports; every control PROVED | Daily and on each release candidate | Benchmark report |
| G5 | Every VIOLATED verdict has confirmation records from Oracle A and Oracle B | 100% | Every run | Verdict audit log |
| G6 | Gate integration: a subset of Flagsmith's own API tests with the gate enabled; allow, deny, timeout and mode tests; rollback residue; SDK overhead | All pass; zero residue; SDK p95 overhead < 5 ms | Each gate commit | Integration report |
| G7 | Proof latency on 100 features, 50 segments and 20 invariants | p95 < 1.5 s per invariant | Daily | Performance report |
| G8 | The scripted demo scenario run three times | Byte-identical certificates | Each release candidate | Hash list |

**Gate policy.** Merging to the main branch requires the per-commit subset (the G1 smoke run, G5, and G6 where the gate code changed). A release candidate requires every gate. A failing gate blocks the demo recording.

---

## 9. Day-1 spikes S1–S4

All times are IST on Thursday 2026-11-26.

| Spike | Objective | Method | Exit criterion | Time box | Fallback |
|---|---|---|---|---|---|
| S1 | Confirm or correct every `[code]` semantic claim | Run probes P-01 to P-18 (COMPILER_PIPELINE.md §15) against the pinned image three ways: the API with transient identities, flagsmith-engine in-process with SDK-style mapping, and Python SDK local evaluation. The results become the first G0 fixtures. | Every B-item confirmed or corrected; P-07 answered | 08:30–10:30 | Update the truth tables before any compiler work on an affected operator |
| S2 | Prove the save-time gate is feasible | Build the derived image with the settings override and a deny-everything middleware. Check zero residue (audit rows, task rows, `updated_at`, history rows), how the dashboard shows a 409, that Oracle B can run in-transaction, and SDK overhead. | Everything passes by 14:00 (hour 6) | 10:00–14:00 | (1) By 18:00: a reverse-proxy gateway that forwards writes and immediately compensates violations — on v2 environments by republishing the previous version. It is not atomic; the exposure window is `[unmeasured]`. (2) Otherwise: watch mode plus CI only. |
| S3 | Classify every mutating endpoint the dashboard uses | Record the dashboard's network calls for the demo flows in a v2 environment: segment edit, override add and reorder, weight change, publish, scheduled publish. Confirm the URL-to-environment mapping and the authentication classes. | Every mutating call classified | 10:00–12:00 | Fall back to the catch-all mapping (§6.1.2) |
| S4 | Pin down the experiment representation | Create an experiment through the API; inspect the environment document (system segment, override priority, default weights); try segment edits while it runs. | EXP-1 to EXP-5 queries finalized, or their scope reduced | 12:00–14:00 | Ship EXP-2, EXP-3, EXP-4 and EXP-6 only |

---

## 10. 84-hour build plan

The window runs from Thursday 2026-11-26 08:00 IST to Sunday 2026-11-29 20:00 IST, and late submissions are not accepted `[docs]`. That is 16 + 24 + 24 + 20 = 84 hours.

### 10.1 Roles

| Role | Who | Responsibilities | May not |
|---|---|---|---|
| Builder | Codex agents, one per work package, each in an isolated git worktree | Implement work packages against the cited spec sections; write unit tests | Change gate thresholds; merge their own work |
| Verifier | A separate Claude Opus 5.5 session | Review each diff against the spec; run gates; accept or reject; keep gate reports | Edit builder branches |
| Human lead | Team | Spec decisions; interpreting probes; walkthroughs so the team understands and can explain all code (Rule 07 `[docs]`); demo recording; submission | — |

No agent both builds and verifies the same work package.

### 10.2 Work packages

| WP | Scope | Depends on | Exit gate |
|---|---|---|---|
| WP01 | Repository, compose stack with the pinned image, demo environment (v2 versioning on) | — | Stack starts |
| WP02 | Extractor: HTTP, CLI, in-transaction mapper | WP01 | Round-trip tests |
| WP03 | IR and canonicalizer | WP02 | Canonical-hash stability tests |
| WP04 | Reference specification (G0) | S1 results | G0 |
| WP05 | Grammar-based generator | WP03 | Coverage report |
| WP06 | Compiler: comparison operators, CONTAINS, NOT_CONTAINS, IN, IS_SET, IS_NOT_SET | WP03, S1 | G1 smoke on these operators |
| WP07 | Compiler: REGEX subset, MODULO, PERCENTAGE_SPLIT, semver suffix | WP06 | G1 smoke |
| WP08 | Compiler: rules, segments, override precedence, multivariate, identity overrides, dependencies | WP06 | G1 smoke |
| WP09 | Query layer: `never` / `always` / `split`, `diff`, mining, EXP checks | WP07, WP08 | G3 on fixtures |
| WP10 | Witness synthesizer | WP08 | Concretization tests |
| WP11 | Confirmation oracles and refinement loop | WP10 | G5 |
| WP12 | Gate middleware and derived image | S2 | G6 |
| WP13 | Watcher | WP09 | Webhook tests |
| WP14 | CLI and certificates | WP09, WP11 | G8 |
| WP15 | GitHub Action | WP14 | CI run |
| WP16 | Orrery harness (G1–G4, G7) | WP05 | Harness self-tests |
| WP17 | Demo fixture project and invariants | WP09, WP12 | Demo dry run |
| WP18 | README, module explainers, video | All | Rule 08 checklist `[docs]` |

WP04 follow-up, after WP02's extractor: model the API path in the reference specification, including its identity-override mapping (COMPILER_PIPELINE.md §7.12).

### 10.3 Timeline (IST)

| When | Activity | Milestone |
|---|---|---|
| Thu 08:00–08:30 | WP01: repository, compose stack, pinned image, demo environment, server-side key | M0 stack up |
| Thu 08:30–14:00 | S1 → S2, S3, S4 in parallel | — |
| Thu 14:00 | Decide the gate path from S2 | D1 |
| Thu 14:00–24:00 | WP02–WP06 in parallel worktrees; WP16 skeleton; first G1 smoke by 22:00 | M1 first G1 smoke |
| Thu night | G1 smoke loops; failures queued for the morning | — |
| Fri 08:00–14:00 | WP07, WP08, WP10 | — |
| Fri 14:00–20:00 | WP09, WP11, WP12 | M2 first end-to-end denial with a confirmed witness |
| Fri night | Full G1 (1M), first G2 and G4 runs | — |
| Sat 08:00–20:00 | WP13, WP14, WP15, WP17; EXP checks; G3, G7 | M3 feature complete |
| Sat night | Full gate suite on release candidate 1 | — |
| Sun 08:00–12:00 | Defect fixes only → release candidate 2 | — |
| Sun 12:00 | Feature freeze; G8 | M4 freeze |
| Sun 12:00–14:00 | README and module explainers | — |
| Sun 14:00–16:00 | Record the demo (two takes) | — |
| Sun 16:00–18:00 | Edit, upload, submit | M5 submitted |
| Sun 18:00–20:00 | Buffer; submissions close at 20:00 `[docs]` | — |

The human lead checks in at 08:00, 13:00, 18:00 and 23:00 each day.

### 10.4 Verifier protocol

1. Check the diff against the spec sections the work package cites, including evidence tags in any documentation it changes.
2. Run the gate subset for the work package.
3. Reject on any failing gate or unexplained deviation from the spec. A deviation needs a spec change approved by the human lead.
4. Record the decision and its evidence in the gate log.
5. Each night run full G1, G2, G4 and G7, and deliver a morning report.

### 10.5 Risk register

| Id | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | The save-time gate is not feasible | Medium `[unmeasured]` | High | S2 time box; reverse-proxy fallback; watch mode plus CI |
| R2 | Local and remote evaluation can assign different variants when composite hashing is disabled. [P-11](../reports/s1/P-11.json) | Observed | Medium | Report L10 and restrict symbolic analysis to composite hashing. |
| R3 | Z3 string and regex queries are too slow | Medium | Medium | Slicing, per-query timeouts, abstraction with refinement |
| R4 | An encoding defect produces a false PROVED | Medium | High | G1, G3, G4 |
| R5 | The dashboard does not show the 409 body | Medium | Low | Notification channel; demo shows it |
| R6 | Time overrun | Medium | High | Cut list below |
| R7 | The team cannot explain parts of the code (Rule 07) | Medium | High | Daily walkthroughs; a plain-language explainer per module |
| R8 | The settings override breaks on upgrade | Low | Medium | Pinned image; override checked on upgrade |
| R9 | Catastrophic-backtracking regexes stall fuzzing | High | Low | Per-case process timeouts (ORRERY_SPEC.md §5.4) |

**Cut list,** in order, if time runs short: (1) GitHub Action, (2) watch-mode auto-revert, (3) breadth of `init` mining, (4) identity counts in `diff`, (5) EXP-5.

---

## 11. Planned repository layout

Nothing below exists yet; it is created after the start.

| Path | Contents |
|---|---|
| `compiler/` | IR, canonicalizer, Z3 encoding, query layer |
| `orrery/` | Generator, fuzz loop, minimizer, witness synthesizer, oracles, benchmarks |
| `admission/` | Gate middleware and settings module |
| `sidecar/` | Service wrapper: `/verify`, watcher, certificate store |
| `cli/` | `witness` command |
| `action/` | GitHub Action |
| `deploy/` | Compose override and derived-image recipe |
| `examples/` | Demo fixture project and invariant files |
| `docs/` | These specifications (moved here after the start) and module explainers |

---

## 12. Demo script (target ≤ 3:00)

**Setup.** The compose stack with the derived image; demo project "Acme" with fixture flags, segments and invariants; production set to enforcing; terminal and dashboard side by side.

| Time | Screen | Action | Narration (summary) | Flagsmith element shown |
|---|---|---|---|---|
| 0:00–0:15 | Dashboard and notification channel | Edit the `staff` segment's REGEX to add a contractor domain without an end anchor and save. The gate returns HTTP 409. | The notification names a witness who would get the admin panel. | Segment editor, generic toast and structured notification |
| 0:15–0:35 | Slides | B1, B3 and B4, one line each | Flag changes take effect immediately, and a few evaluation rules are easy to misjudge | — |
| 0:35–1:00 | Diagram | Section 4.3 | How the gate, compiler, prover and confirmation fit together | Self-hosted stack |
| 1:00–1:25 | Terminal, then dashboard | Send the witness to the live API as a transient identity → `admin_panel` is on. Add the end anchor → Save → accepted; certificate shows PROVED | The counterexample is real behaviour; the fix is proved for every identity | Identities API; save |
| 1:25–1:50 | Terminal | `witness init` on the demo project; accept some candidates | Invariants can be mined from today's configuration | Environment document |
| 1:50–2:15 | Terminal | `witness diff` on a rollout change | Which identities change flags, and how many stored identities are affected | Versioning |
| 2:15–2:35 | Terminal | EXP-1 catches an override that removes a trait-defined group from an experiment | Experiment enrolment checked before start | Experiments |
| 2:35–2:50 | Report | Gate summary (G1, G2, G4, G7) | Measured verification results | — |
| 2:50–3:00 | README | Compose override; watch mode for Cloud | How to reuse it | — |

**Demo rules.** Show only measured numbers. Make no claims beyond the gate results. If a segment is not ready, cut it rather than mock it. Use immediate publish in the dashboard flows. Scheduled publish is out of the demo, and activation at the scheduled time remains `[unmeasured]`. [S3 scheduling evidence](../reports/s3/S3_REPORT.md#demo-writes)

---

## 13. Compliance notes

| Rule | Requirement `[docs]` | How this plan handles it |
|---|---|---|
| R04 | Main coding and design work begins after the start; ideas, notes, sketches and research beforehand are fine | These documents are pre-event planning notes and contain no code. The README will say that pre-event planning notes exist and list them. All code, images, configuration files and the git repository are created after 08:00 IST on 2026-11-26. |
| R05 | Flagsmith is a core part of the project; one track | WITNESS models Flagsmith's semantics, runs inside Flagsmith and confirms through Flagsmith; entered in Track 03 only |
| R06 | Frameworks, open-source libraries and public APIs are allowed; work done during the hackathon is judged | Dependencies: Flagsmith, flagsmith-flag-engine, Z3 and others chosen after the start |
| R07 | AI coding assistants are allowed; the team must understand and be able to explain the code | Daily walkthroughs; a plain-language explainer per module |
| R08 | Public GitHub repository, README with setup steps and how Flagsmith is used, short demo video | WP18 checklist |

---

## 14. Open questions

1. For the Flagsmith team: does a derived image that adds middleware through a settings override count as a Track 03 plugin? Is there a video length limit? (The rules only say "short" `[docs]`.)
2. The experiment questions listed in §7. [P-12](../reports/s1/P-12.json)
3. Whether the dashboard shows the 409 body (S2).
4. Whether audit-log webhooks are available on each Cloud plan.

---

## 15. References

| Source | Used for | Tag |
|---|---|---|
| https://www.wemakedevs.org/hackathons/flagsmith and `/rules` | Tracks, judging criteria, rules, dates | `[docs]` |
| https://docs.flagsmith.com/managing-flags/feature-versioning | Versioning v2 behaviour and endpoints | `[docs]` |
| https://docs.flagsmith.com/advanced-use/change-requests | Change Request plan availability | `[docs]` |
| https://docs.flagsmith.com/deployment-self-hosting/enterprise-edition | Contents of the Enterprise image | `[docs]` |
| https://docs.flagsmith.com/administration-and-security/governance-and-compliance/audit-logs | Audit-log webhooks and signing | `[docs]` |
| https://docs.flagsmith.com/sdk-api/sdk-v-1-environment-document | Environment-document endpoint | `[docs]` |
| https://docs.flagsmith.com/experimentation | Experiment constraints | `[docs]` |
| https://github.com/Flagsmith/flagsmith/releases | Latest release (v2.294.0, 2026-11-20) | `[docs]` |
| https://github.com/Flagsmith/flagsmith (main): `api/evaluation/`, `api/experimentation/services.py`, `api/app/settings/`, `api/segments/`, `api/features/versioning/`, `api/environments/`, `Dockerfile`, `docker-compose.yml` | Evaluation path, experiments, settings, transactions, choke points | `[code]` |
| https://github.com/Flagsmith/flagsmith-engine (main): `flag_engine/segments/evaluator.py`, `flag_engine/utils/hashing.py`, `flag_engine/context/mappers.py` | Operator semantics, hashing, normalization | `[code]` |
| https://github.com/Flagsmith/flagsmith-common (main): `src/common/core/main.py`, `src/task_processor/decorators.py` | Settings-module handling, task enqueue semantics | `[code]` |
