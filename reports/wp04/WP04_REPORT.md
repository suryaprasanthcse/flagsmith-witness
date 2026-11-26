# WP04 reference specification (oracle O-R)

Run on 2026-11-26 IST with Python `3.12.14`, `flagsmith-flag-engine` `11.1.2` and the Flagsmith Python SDK `6.7.0` (used by O-E only).

**Full G0 (0 disagreements on at least 100,000 generated cases) is [unmeasured] until WP05.** The numbers below come from the interim generator written for this work package. They meet the interim WP04 exit and nothing more.

## What exists

| Path | Contents |
| --- | --- |
| `orrery/reference/` | The evaluator: `values.py`, `hashing.py`, `operators.py`, `model.py`, `evaluator.py`. It imports neither the engine, the SDK nor the compiler (a test checks this). It does use `semver` and `jsonpath-rfc9535`, which the engine also uses. |
| `orrery/reference/tests/parity.py` | O-R against O-E, the S1 case loader and a shrinker for disagreements |
| `orrery/reference/tests/generator.py` | Seeded random cases, `wp04-interim-1`. Not the WP05 grammar generator. |
| `orrery/reference/tests/mutation_check.py` | Plants 21 misreadings in the reference and checks that parity reports each one |
| `orrery/reference/tests/test_*.py` | 160 pytest tests, all passing |

The entry point is `orrery.reference.evaluate(document, identifier, traits)`.

**In scope:** the fourteen operators, rules and segments, override precedence, identity overrides, multivariate and percentage-split hashing, composite identity keys, dotted context paths, and acyclic flag dependencies. The last two and identity overrides are needed by the S1 cases P-12, P-16 and P-17.

**Refused with `Unsupported`, so no prediction is made:**

- composite identity hashing disabled (lint L10);
- circular flag dependencies;
- JSONPath beyond dotted names, `$.features`, `$.segments` and flag `metadata`.

**Not modelled:**

- the API path. [ORRERY_SPEC §3](../../docs/ORRERY_SPEC.md) lists O-R as "SDK, plus API where it differs".
- evaluation without an identity;
- the SDK's lazy per-flag read, which can avoid an error that bulk evaluation raises (S1 P-10).

## Parity results

Each comparison covers, per feature, the enabled state, the value with its JSON type, the variant key and the reason class. It also compares the ordered list of matched segments, which is stricter than ORRERY_SPEC §3. Where the engine raises, the reference must raise the same exception type.

| Set | Evaluations | Agree | Disagree | Refused |
| --- | --- | --- | --- | --- |
| S1 captures | 67 | 65 | 0 | 2 |
| Random, seed `20261126` | 20,000 | 20,000 | 0 | 0 |

- **S1.** The 67 are the 62 primary cases, the P-09 reversed order, the P-10 case before the override was attached and the three P-12 cases before the edits. The two refused are P-11 `composite_off` (L10).
- **Recordings.** Three replays differ from the recorded engine result because the captures redact the environment key, which composite identity keys hash. For each, a stand-in key reproduces the recording; where the case is in scope, the reference matches it too. [parity_s1.json](parity_s1.json)
- **Random.** One case is one document and one identity. The run repeated with the same corpus hash and counts. In 263 cases both sides raised: `re.error` 118, `ZeroDivisionError` 55, `KeyError` 41, `AttributeError` 37, `TypeError` 11, `OverflowError` 1. Condition coverage by operator, operand kind and outcome is in [parity_random.json](parity_random.json).
- **Disagreements.** None in the saved runs, so [disagreements.json](disagreements.json) is empty and nothing needed shrinking.
- **Sensitivity.** All 21 planted faults were reported by the random set. The S1 set alone reported 12. The weakest signal was "`:semver` applies to every kind", with 2 random cases. [mutation_check.json](mutation_check.json)

Found and fixed while building, before the saved runs:

- The reference assumed strict RFC 9535 names. `jsonpath-rfc9535` 0.2.0 also accepts `-`, so the reference refused `$.a-b` paths. A unit test caught it. The reference was wrong.
- The first generator never made a `:semver` CONTAINS true, so that planted fault survived. The generator was extended.
- The reference did not convert `Decimal` values as the engine's mapper does. JSON input cannot produce one. Found by rereading the source.

### Limits of this evidence

One author read the engine source, then wrote both the reference and the generator. Agreement shows the transcription matches the engine on these inputs. It does not show that the generator reaches every behaviour. The generator has no coverage-guided scheduling and makes no dependency cycles, complex JSONPath or catastrophic regexes.

## Where the spec and the engine disagree

The specs are unchanged. Each row was measured on the in-process engine by [test_findings.py](../../orrery/reference/tests/test_findings.py) (test names start with the id). F2 and the F3 trait replacement were also checked on the offline Python SDK. **Live API behaviour is [unmeasured] for every row.** Section numbers are from [COMPILER_PIPELINE.md](../../docs/COMPILER_PIPELINE.md).

| Id | Spec says | Engine 11.1.2 does |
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

## Open questions for the human lead

1. **F2.** Should the compiler model the dropped identity override on the SDK path? §7.12's `id ∉ dom(T)` is wrong for these identifiers. Should the live API be probed first?
2. **F3.** Should the compiler treat `$.` properties as possibly trait-supplied? If trait senders are not trusted, should this go to Flagsmith privately before any public demo, as §12 provides for P-10?
3. **F1 and F4.** Model them exactly, or mark them unsupported?
4. Should O-R model the API path, and in which work package?
5. G0 on WP05 cases: is refusing dependency cycles and complex JSONPath acceptable, or must O-R model them?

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

The saved parity files record code commit `205a31c`. No Docker container was used.
