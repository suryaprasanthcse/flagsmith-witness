# Compiler

Use `extractor` to acquire the SDK document. `canonical.canonicalize` produces
canonical JSON bytes and `canonical.canonical_hash` gives their SHA-256. The
serializer preserves array order and the Python JSON numeric types.

`ir.load_environment` produces the compiler records from the extracted
document or its JSON encoding. Override positions follow source order. An
experiment annotation uses the SDK's experiment metadata and the materialized
rollout rules, including the frozen audience.

`conditions.compile_condition` supports individual Flagsmith conditions,
including the WP07 regex subset, MODULO, percentage splits and SemVer suffix.
The result provides match, exception and domain terms plus concrete interpreter
and Z3-substitution entry points. Percentage splits take the segment key and may
share the caller's symbolic identity residue. Unsupported regex constructs,
float MODULO and comparisons between distinct prereleases use abstract atoms
with concrete bindings for differential runs.

The Orrery smoke runner uses a one-feature environment. Rule and override
compilation belongs to WP08.

```text
python -m orrery.run_condition_smoke --extended --output reports/wp07/g1-extended.json
```
