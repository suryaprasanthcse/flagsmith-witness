# WP04 reference specification (oracle O-R)

Run on 2026-11-26 IST with Python `3.12.14`, `flagsmith-flag-engine` `11.1.2` and the Flagsmith Python SDK `6.7.0` (used by O-E only).

**Full G0 (0 disagreements on at least 100,000 generated cases) is [unmeasured] until WP05.** The numbers below come from the interim generator written for this work package. They meet the interim WP04 exit and nothing more.

## What exists

| Path | Contents |
| --- | --- |
| `orrery/reference/` | The evaluator: `values.py`, `hashing.py`, `operators.py`, `model.py`, `evaluator.py`. It imports neither the engine, the SDK nor the compiler (a test checks this). It does use `semver` and `jsonpath-rfc9535`, which the engine also uses. |
| `orrery/reference/tests/parity.py` | O-R against O-E, the S1 case loader and a shrinker for disagreements |
| `orrery/reference/tests/generator.py` | Seeded random cases, `wp04-interim-3`. Not the WP05 grammar generator. |
| `orrery/reference/tests/mutation_check.py` | Plants 23 misreadings in the reference and checks that parity reports each one |
| `orrery/reference/tests/test_*.py` | 179 pytest tests, all passing |

The entry point is `orrery.reference.evaluate(document, identifier, traits)`.

**In scope:** the fourteen operators, rules and segments, override precedence, identity overrides, multivariate and percentage-split hashing, composite identity keys, dotted context paths, and acyclic flag dependencies. The last two and identity overrides are needed by the S1 cases P-12, P-16 and P-17.

**Refused with `Unsupported`, so no prediction is made.** Each refusal carries a named reason (`Reason` in `errors.py`):

| Reason | Input |
| --- | --- |
| `composite-hashing-disabled` | Composite identity hashing is off (lint L10) |
| `circular-flag-dependency` | A cycle of flag dependencies |
| `unsupported-jsonpath` | JSONPath beyond dotted names |
| `unmodelled-context-root` | `$.features` or `$.segments` |
| `flag-metadata` | A flag's `metadata` |
| `integer-out-of-range` | A MODULO operand too large for a float, or an integer or `:semver` part with more than 4,300 digits (F4) |

**Not modelled:**

- the API path. [ORRERY_SPEC §3](../../docs/ORRERY_SPEC.md) now lists it as a follow-up after WP02's extractor.
- evaluation without an identity;
- the SDK's lazy per-flag read, which can avoid an error that bulk evaluation raises (S1 P-10).

## Parity results

Each comparison covers, per feature, the enabled state, the value with its JSON type, the variant key and the reason class. It also compares the ordered list of matched segments, which is stricter than ORRERY_SPEC §3. Where the engine raises, the reference must raise the same exception type, or refuse as `integer-out-of-range`. Such a refusal counts as a disagreement unless the engine raises `OverflowError` or `ValueError`, or `semver` hits the digit limit inside it. A case where it hits the limit and the reference does not refuse is a disagreement too.

| Set | Total | Compared | Agree | Disagree | Refused |
| --- | --- | --- | --- | --- | --- |
| S1 captures | 67 | 65 | 65 | 0 | 2 |
| Random, seed `20261126` | 20,000 | 19,755 | 19,755 | 0 | 245 |

Refused cases are not compared and, by decision, do not count toward G0.

| Set | Refusal reason | Cases | Rate of all cases |
| --- | --- | --- | --- |
| S1 | `composite-hashing-disabled` | 2 | 3.0% |
| Random | `integer-out-of-range` | 245 | 1.2% |

The random rate is a property of this generator, which targets long integers and version parts and makes no dependency cycles or complex JSONPath. It says nothing about how often real configurations are refused.

- **S1.** The 67 are the 62 primary cases, the P-09 reversed order, the P-10 case before the override was attached and the three P-12 cases before the edits. The two refused are P-11 `composite_off` (L10).
- **Recordings.** Three replays differ from the recorded engine result because the captures redact the environment key, which composite identity keys hash. For each, a stand-in key reproduces the recording; where the case is in scope, the reference matches it too. [parity_s1.json](parity_s1.json)
- **Random.** One case is one document and one identity. The run repeated with the same corpus hash and counts. Among compared cases, both sides raised in 265: `re.error` 114, `ZeroDivisionError` 59, `KeyError` 40, `AttributeError` 26, `TypeError` 26. Condition coverage by operator, operand kind and outcome is in [parity_random.json](parity_random.json).
- **Disagreements.** None in the saved runs, so [disagreements.json](disagreements.json) is empty and nothing needed shrinking.
- **Sensitivity.** All 23 planted faults were reported by the random set, including one that refuses too much. The S1 set alone reported 12. The weakest signal was "`:semver` applies to every kind", with 3 random cases. [mutation_check.json](mutation_check.json)

Found and fixed while building, before the saved runs:

- The reference assumed strict RFC 9535 names. `jsonpath-rfc9535` 0.2.0 also accepts `-`, so the reference refused `$.a-b` paths. A unit test caught it. The reference was wrong.
- The first generator never made a `:semver` CONTAINS true, so that planted fault survived. The generator was extended.
- The reference did not convert `Decimal` values as the engine's mapper does. JSON input cannot produce one. Found by rereading the source.
- A refusal test for flag `metadata` read the feature's own flag, so it was refused as a cycle and never tested metadata. Naming the reasons exposed it. Commit `0798ac4` has that failing test; `a6f8ad3` fixes it.

### Limits of this evidence

One author read the engine source, then wrote both the reference and the generator. Agreement shows the transcription matches the engine on these inputs. It does not show that the generator reaches every behaviour. The generator has no coverage-guided scheduling and makes no dependency cycles, complex JSONPath or catastrophic regexes.

## Where the spec and the engine disagree

Each row was measured on the in-process engine by [test_findings.py](../../orrery/reference/tests/test_findings.py) (test names start with the id). F2 and the F3 trait replacement were also checked on the offline Python SDK. These rows are about the in-process engine. The specs were later updated for F1 to F4 (`e128501`, `2bb0555`); F5 to F9 are not applied. **F2 and F3 were then probed on the live API** ([below](#live-api-probes-f2-and-f3)). F6 on the API side is read from source only. Live API behaviour for F1, F4, F5, F7, F8 and F9 is [unmeasured]. Section numbers are from [COMPILER_PIPELINE.md](../../docs/COMPILER_PIPELINE.md).

| Id | Spec said | Engine 11.1.2 does |
| --- | --- | --- |
| F1 | §6.3, §6.5: CONTAINS with a `:semver` constant is false | It can be **true**. A parsed version is iterable, so CONTAINS matches a whole pre-release or build part: `"1.2.3-rc.1"` CONTAINS `"rc.1:semver"`. |
| F2 | §5.1, §7.12, §7.15: `$.identity.identifier` is the identifier string; overrides apply to identifiers in the table | The identifier is normalized like a trait. `"007"` reads as integer 7. **Identity overrides for `"007"`, `"1.50"` or `"-0"` are silently not applied** in local evaluation. `"42"` works. |
| F3 | §7.15: `$.` properties resolve from the context | A trait with the same name as the path wins. A `$.identity.key` trait replaces the input of an identity-key percentage split, which experiment rollouts use (§7.14). A `$.identity.identifier` trait can remove the identity's own override. Variant selection still uses the real key. |
| F4 | §7.7, §7.10: errors come from invalid patterns and a zero divisor | MODULO on an integer too large for a float raises `OverflowError`. A trait of 5,000 digits raises `ValueError` when a condition reads it. |
| F5 | §7.10: the order of conditions and sub-rules is [unmeasured] | Conditions first, then sub-rules. Sub-rules run even when the conditions failed, so `err` does not depend on the conditions' result. |
| F6 | §4: the API maps a null condition value to `""` | The SDK-style mapping passes null through. EQUAL null matches `"None"`; IN raises `AttributeError`; PERCENTAGE_SPLIT raises `TypeError`. Whether a real document can carry null is [unmeasured]. |
| F7 | §7.11 table: a winning payload with variants and an identity key has class SPLIT | SPLIT only when a variant is selected. Control keeps TARGETING_MATCH, DEFAULT or STATIC. |
| F8 | §7.8: the trait site hashes `str(value)` | `value` is the normalized operand: trait `"007"` hashes as `"7"`. A clarification more than a conflict. |
| F9 | §6.1 table: an SDK object value becomes `Str(str(value))` | The SDK path reads a dict as a trait wrapper and raises `KeyError` without a `value` key. S1 P-18 measured this; the table was not updated. |

§7.13 also still says the dependency representation has not been read. S1 P-16 measured `$.flags.<name>.enabled`.

## Live API probes (F2 and F3)

Run on 2026-11-26 IST against Flagsmith `2.295.2` in its own Compose project (`flagsmith-witness-wp04`, loopback port 18040), then taken down with the volume kept. Client-key requests are signed with the environment's public client-side key. Captures hold each request body, status and response, with keys redacted. [Probe script](../../examples/run_wp04_probes.py) · [versions](probes/versions.json) · [fixture](probes/fixture.json)

### F2: identity overrides for number-like identifiers

**The two paths differ.** The API served the identity override for every identifier tried. Local evaluation of the same document dropped it for three. [F2.json](probes/F2.json)

| Identifier with an override | API (server key; client key POST, persisting POST, GET) | Engine, Python SDK and O-R on the document |
| --- | --- | --- |
| `007`, `1.50`, `-0` | identity override | **segment override** (identity override dropped) |
| `42`, `wp04-plain-name` | identity override | identity override |

Why, read from the pinned API source: `evaluation/mappers.py` takes the overrides from the stored identity and guards them with `$.identity.key IS_SET`, not with an identifier match. So no normalization applies.

### F3: path-named traits sent with a client-side key

**Reproduced.** A client-side key holder changed segment membership and experiment assignment.

| Check | Before | With the trait | Capture |
| --- | --- | --- | --- |
| Rollout 50%, identity outside it, trait `$.identity.key` | `control` (DEFAULT) | `blue` (SPLIT) | [F3-experiment.json](probes/F3-experiment.json) |
| Rollout 50%, identity inside it, trait `$.identity.key` | `green` (SPLIT) | `control` (DEFAULT) | same |
| Segment on `$.identity.identifier` | not matched | matched | [F3-segments.json](probes/F3-segments.json) |
| Segment on `$.identity.key` | not matched | matched | same |
| Segment on `$.environment.name` | not matched | matched | same |
| Segment on `$.flags.f3_paid.enabled`, with that flag off | not matched | matched | same |

- The probe chose split trait values using the rollout segment's id, read from the server-side document. A client finding a value by trial and error is [unmeasured].
- A transient trait affected only its own request. A persisting identify request, or `POST /traits/`, stored it, and later requests without traits kept the new assignment. After the identify write this included a **server-key request**. `"trait_value": null` removed it.
- The variant did not move: six trait values that each kept one identity enrolled all gave `blue`.
- Server-side local evaluation without the trait was unaffected.
- On the API, a `$.identity.identifier` or `$.identity.key` trait did **not** remove an identity override. On the SDK path the `$.identity.identifier` trait does.
- A split with an empty property ignored the trait.
- With `allow_client_traits` off, client identify traits were ignored and `POST /traits/` returned 400. A trait stored before the switch still applied, and a server key could still send one. [F3-client-traits-off.json](probes/F3-client-traits-off.json)

The first run of the switched-off check was invalid and was replaced. The probe changed the setting from another process, and the API caches environments in memory for 60 seconds, so the old setting still applied. The probe now waits 65 seconds.

[unmeasured]: Flagsmith SaaS, the Edge API and DynamoDB identity storage, client-side SDKs (requests were plain HTTP), exposure events, the dashboard.

> **Before this repository is pushed or made public:** F3 is described in this report, in the specs (`e128501`, `2bb0555`), in the probe captures and script, and in `test_findings.py`. Decide on the private report to Flagsmith first. A draft is at `reports/wp04/PRIVATE_F3_DRAFT.md`, which git ignores. Nothing was sent.

## Decisions from the human lead (2026-11-26)

1. F2: decide after the probe. The compiler models the SDK and API paths separately, each as it actually behaves.
2. F3: the compiler treats `$.`-named properties as possibly trait-supplied. The probe then showed they are.
3. F1: model exactly. F4: unsupported, with a named reason.
4. API-path modelling in the reference: later, after WP02's extractor.
5. Refusing circular dependencies and complex JSONPath is acceptable for G0 if every refusal is counted and the compiler refuses the same inputs by name.
6. F3 and invariants: VIOLATED by default when the only witness uses a `$.`-named trait, labelled "via context-path trait (F3)". An invariant may opt out with an explicit trusted-traits assumption, recorded in its certificate.
7. F4: UNKNOWN only when the answer depends on an out-of-range input.
8. F4 covers the `ValueError` beyond 4,300 digits. The reference refuses those cases under the same reason.
9. Refused cases do not count toward G0's 100,000. They are reported separately, with the rate per reason.
10. The F3 default, label and `trusted_traits` opt-out apply to `split` and the experiment checks too.
11. An evaluation that raises is a counterexample to `always`, reported with the outcome `raises` and the exception class.
12. An oversized `:semver` part is treated like F4: UNKNOWN only when the answer depends on it. The reference refuses it.
13. F5 to F9 wait for approval.

## Spec changes

Applied in `e128501` (decisions 1 to 9) and `2bb0555` (10 to 12), to COMPILER_PIPELINE.md, ORRERY_SPEC.md and MASTER_BLUEPRINT.md. F5 to F9 are not applied.

Choices made while writing them, for you to check:

- The opt-out is an invariant field named `trusted_traits` (MASTER §5.2).
- "Only witness" is implemented as a two-step solve: first without `$.` traits, then with them (COMPILER §8.8).
- "Depends on an out-of-range input" is a two-step solve too: restricted to the supported range, then unrestricted (§8.9).
- New lints L15 (dropped identity override) and L16 (segment steerable through a `$.` property).
- An oversized `:semver` part uses the F4 name, `integer-out-of-range`.
- `raises` is an outcome of its own that blocks and exits like VIOLATED.
- The opt-out and label cover EXP-1, EXP-2, EXP-3 and EXP-5. EXP-4 and EXP-6 search for no witness.

## F5 to F9: recommendations awaiting approval

| Id | Recommended decision | Evidence |
| --- | --- | --- |
| F5 | Adopt: conditions, then sub-rules, which run even when conditions fail. Make `err` exact in §7.10, since `raises` now decides verdicts. | [test_findings.py](../../orrery/reference/tests/test_findings.py) (`test_f5`) |
| F6 | Adopt per path: the API maps null to `""` (read from API source), the SDK path passes null through. Probe whether a document can carry null. | [test_findings.py](../../orrery/reference/tests/test_findings.py) (`test_f6`) |
| F7 | Adopt: the class is SPLIT only when a variant is selected. | [P-11.json](../s1/P-11.json) |
| F8 | Adopt as a clarification: the split hashes the normalized operand. | [test_findings.py](../../orrery/reference/tests/test_findings.py) (`test_f8`) |
| F9 | Adopt: on the SDK path a dict without `value` raises `KeyError`; correct the §6.1 row. | [P-18.json](../s1/P-18.json) |

§7.13 also still calls the dependency representation unread. I recommend correcting it from [P-16.json](../s1/P-16.json).

## Open questions for the human lead

1. **Raising and the other kinds:** decision 11 names `always`. The specs do not yet say how a raising evaluation counts for `never`, `split` or the EXP checks.
2. **Long constants:** a condition constant with more than 4,300 digits still gives silent answers, for example NOT_EQUAL false against an integer trait. This depends only on the configuration, so the compiler can compute it exactly, and the reference still models it. Whether the API accepts such a constant is [unmeasured].

## Replay

From the repository root, in PowerShell.

```powershell
uv venv --python 3.12 .venv
```

```powershell
uv pip sync --python .venv\Scripts\python.exe orrery/reference/requirements.txt
```

```powershell
.\.venv\Scripts\python.exe -m pytest
```

```powershell
.\.venv\Scripts\python.exe -m orrery.reference.tests.run_parity --seed 20261126 --cases 20000
```

```powershell
.\.venv\Scripts\python.exe -m orrery.reference.tests.mutation_check --seed 20261126 --cases 20000
```

The saved parity files record code commit `8f39d7d`. Parity needs no Docker.

The live probes need the stack. Set a separate project and port first.

```powershell
$env:WITNESS_COMPOSE_PROJECT = "flagsmith-witness-wp04"; $env:WITNESS_PORT = "18040"
```

```powershell
.\.venv\Scripts\python.exe examples/bootstrap.py
```

```powershell
.\.venv\Scripts\python.exe examples/run_wp04_probes.py
```

```powershell
docker compose --project-name flagsmith-witness-wp04 --env-file .env -f deploy/compose.yml down
```
