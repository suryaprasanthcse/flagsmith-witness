# S1 evaluation semantics

Run on 2026-11-26 IST against Flagsmith `2.295.2` and `flagsmith-flag-engine` `11.1.2`. The API image ran Python `3.13.18`. The in-process engine and Flagsmith Python SDK `6.7.0` ran in the workspace Python `3.12.14` virtual environment with the same engine dependency versions as the API. [Image pin](../../deploy/README.md) · [Measured versions](versions.json)

The harness evaluated 62 primary identity cases across 21 versioning-v2 environments. It sent `POST /api/v1/identities/` with `transient: true`, built the in-process context through `LocalEvaluation.from_environment_document(...).get_identity_context(...)` and passed it to `flag_engine.engine.get_evaluation_result`, and called the Python SDK in offline local-evaluation mode with the same document. The SDK results were materialized with `all_flags()`. Follow-up measurements include a single-flag SDK read for P-10 and a before/after audience edit for P-12.

Each evidence file includes fixture inputs, the environment document, the HTTP request body and response status and body, and the local returns or exceptions. Credentials and their occurrences in composite identity keys and request paths are redacted. Nonfinite Python values are tagged in the JSON captures. Their literal wire tokens appear in the HTTP request bodies. API bucket values were computed from the actual mapped hash inputs inside the API container.

## Blueprint claims

| Claim | Status | Measured result | Evidence |
| --- | --- | --- | --- |
| B1 · String ordering | CONFIRMED | `"10.2.1" > "9.0.0"` was false and `> "9.0.0:semver"` was true on all three paths. | [P-01](P-01.json) |
| B2 · Boolean casting | CONFIRMED | `FALSE`, `0`, and the empty string matched `true`. Only `false` and `False` matched `false` in this fixture. | [P-02](P-02.json) |
| B3 · REGEX anchoring | CONFIRMED | The email prefix matched the longer suffix, `b` failed on `abc`, and `abc$` matched `"abc\n"`. | [P-03](P-03.json) |
| B4 · IN parsing | CORRECTED | CSV preserved whitespace and bracketed input used JSON first. The §6 JSON typing prediction was reversed for `[1]`, which matched integer `1` and missed float `1.0` and boolean `true`. A nested list matched its string form. | [P-04](P-04.json) |
| B5 · Missing traits | CONFIRMED | IS_NOT_SET was the only match among the fourteen operators. IN missed for `[null]`, CSV, and the empty CSV value. | [P-05](P-05.json) |
| B6 · Failed casts | CONFIRMED | Integer `NOT_EQUAL "abc"` and `GREATER_THAN "7.5"` were false. The valid constants `" 10\n"` and `"1_0"` both matched integer `10`. | [P-06](P-06.json) |
| B7 · Numeric strings | CORRECTED | API and both local paths agreed. The API passed numeric strings into the engine as strings. The engine converted them when resolving the condition operand. | [P-07](P-07.json) |
| B8 · Empty structures | CONFIRMED | A segment with no rules missed. Empty ALL, NONE, and ANY rules matched. ANY with an empty subrule list followed its conditions. | [P-08](P-08.json) |
| B9 · Priorities and ties | CONFIRMED | Lower numerical priority won. Equal priorities picked the first segment on all three paths. Reversing the in-process context reversed the tie winner. In this fixture, the API context and document listed matching segments in creation order. | [P-09](P-09.json) |
| B10 · Invalid REGEX | CONFIRMED | The API saved `[` with HTTP 201. With an attached override and a present trait, the API returned HTTP 500 and both local paths raised `re.error`. The missing-trait control returned normally on every path. | [P-10](P-10.json) |
| B11 · Hash keys | CORRECTED | With composite hashing on, all paths agreed. With it off, the API used the database ID for the stored identity and the bare identifier for a new transient identity. Both local paths still used the composite key and selected a different variant. The emitted feature hashing key and the API key matched `mv_hashing_seed`. | [P-11](P-11.json) |
| B12 · Experiment rollout | CONFIRMED | The system segment had `managed_by=experiment`, an ALL rule splitting on `$.identity.key`, and a separate ALL wrapper around the frozen audience rules. Its override carried weights `35/65`. The environment default weights were already zero in the draft document. | [P-12](P-12.json) |

## P-07 · Number-like strings

`"10" > "9"` was true on the live API, in-process engine, and Python SDK. The API mapping diagnostic preserved the string `"10"` in the raw identity context and observed the integer `10` when the engine read the condition property. The same diagnostic resolved `"007"` to `7` and `"1.50"` to `1.5`. [P-07](P-07.json)

| Trait input | Engine operand on the tested paths | `GREATER_THAN "9"` |
| --- | --- | --- |
| `"10"` | Integer `10` | true |
| `"10\n"` | String `"10\n"` | false |
| `" 10"` | String `" 10"` | false |
| `"+10"` | String `"+10"` | false |
| `"1_000"` | String `"1_000"` | false |
| `"007"` | Integer `7` | false |
| `"1.50"` | Float `1.5` | false |
| `10` | Integer `10` | true |

## Remaining probes

| Probe | Measured result | Evidence |
| --- | --- | --- |
| P-13 · MODULO | `true` matched `2\|1`, `3.5` matched `2\|1.5`, and `3` matched `-2\|-1`. An invalid constant missed. Divisor zero produced HTTP 500 and `ZeroDivisionError` on both local paths. | [P-13](P-13.json) |
| P-14 · SemVer edges | `bad:semver` missed for string traits, including under NOT_EQUAL. `alpha.10` ranked above `alpha.2`. Equality ignored build metadata. The tested boolean remained subject to boolean casting. | [P-14](P-14.json) |
| P-15 · Split boundaries | All paths accepted the exact computed trait-source bucket and rejected its immediately lower floating-point cutoff. A nonzero bucket missed at zero, an exact zero bucket matched at zero, and the tested identities matched at 100. A missing trait source missed. The empty property also worked as an identity-key source. | [P-15](P-15.json) |
| P-16 · Context paths | The tested key and identifier resolved, the unknown `$.x` was missing, and `$.environment.name` resolved. A downstream feature's segment read the upstream result at `$.flags.identifier.enabled` on all three paths. Cycle behavior was [unmeasured]. | [P-16](P-16.json) |
| P-17 · Transient overrides | With identity overrides in the document, all paths served the stored override over the matching segment's value. With document overrides disabled, the API still served the stored override and both local paths served the segment value. The transient request left the stored trait intact and the new identifier absent from storage. | [P-17](P-17.json) |
| P-18 · JSON edges | All paths treated null as missing, matched the array's string form, and compared `2^80 + 1` exactly. The API treated JSON objects as strings. Both SDK-style paths raised `KeyError('value')` for an ordinary dictionary and unwrapped a dictionary containing `value`. The API rejected bare `NaN`, `Infinity`, and `-Infinity` with HTTP 400. Both local paths evaluated the corresponding native Python floats as set. | [P-18](P-18.json) |

## Spec corrections for human approval

- **IN, Compiler §6.3, §6.6 and §7.6.** The JSON list entries observed in P-04 were coerced to strings. The integer candidate is stringified. Float and boolean candidates remain typed, so `[1]` missed for both. A nested list was matched as the string `"[1]"`. [P-04](P-04.json)
- **Scalar normalization, Compiler §5.3, §6.1 and §7.1.** The pinned engine applies the same numeric-string normalization when reading conditions for either path. The tested newline, whitespace, leading `+`, and underscore inputs remained strings. [P-07](P-07.json)
- **Error reachability, Compiler §7.10.** The API returned HTTP 200 for the invalid segment before any override referenced it. The document included that segment, so in-process and SDK bulk evaluation raised. A single-flag SDK read returned `STATIC`. Error reachability depends on the segments each entry point evaluates. [P-10](P-10.json)
- **Container inputs, Compiler §5.5 and §6.1.** Array stringification agreed in the fixture. The raw engine value mapper stringified the test objects, while the SDK entry point interpreted dictionaries as trait wrappers before the engine saw them. Preserve the API/SDK distinction if the compiler admits object-valued input. Transient wide-integer evaluation passed. Persistence of values above the database column range was [unmeasured]. [P-18](P-18.json)
- **Identity hash key, Blueprint B11, Compiler §5.1 and §7.8–§7.9, and Orrery §6.3.** With composite hashing disabled, the API maps stored and new transient identities to different key forms. A request marked `transient: true` can still resolve a stored identity. The pinned local paths used the composite form under both settings. The document's emitted hashing key entered the tested engine path as `mv_hashing_seed=73017`, distinct from the feature state row ID. [P-11](P-11.json) · [P-17](P-17.json)
- **Experiment scope, Blueprint §7 and Compiler §7.14.** The pinned Python SDK allocated the audience fixture and returned `in_experiment` metadata in local evaluation. Editing the system segment returned HTTP 404. Editing the source audience segment returned HTTP 200, and the running rollout continued using its copied rules. The isolated override priority was `0`. Priority against competing overrides and exposure event delivery were [unmeasured]. [P-12](P-12.json)

Gate runs were [unmeasured] in S1.

## Questions for the human lead

- Approve the IN and shared scalar normalization corrections for the compiler?
- Should the compiler support SDK trait wrappers and both non-composite API identity key forms, or mark those inputs unsupported where their behavior differs?
- Should experiment pre-checks include the measured Python SDK local assignment path and account for the frozen audience copy?

## Replay

With the local stack running and the Python 3.12 `.venv` set up, use PowerShell from the repository root.

```powershell
uv pip sync --python .venv\Scripts\python.exe reports/s1/requirements.txt
.\.venv\Scripts\python.exe examples/run_s1.py --output .data/s1-replay
```

Add probe IDs such as `P-07 P-11` to run a subset. Each replay creates an isolated fixture organization in the local database. Generated IDs and hash values can vary between runs. The harness chooses discriminating identities again from the new data.
