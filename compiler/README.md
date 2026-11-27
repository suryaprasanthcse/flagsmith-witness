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

WP08 exposes `environment.compile_environment` for a full SDK document.
Its interpreter and Z3 substitution entry points return typed flag results,
matched segments, a raising outcome or a named refusal. The symbolic theory
provides typed trait inputs, identity hash sites, and selected flag outputs.

```text
python -m orrery.run_condition_smoke --extended --output reports/wp07/g1-extended.json
python -m orrery.run_environment_smoke --output reports/wp08/g1-smoke.json
```

WP09 parses the invariant expressions independently of Flagsmith conditions.
`queries.check` accepts one invariant record and a path-specific theory.
A satisfiable counterexample is a candidate for confirmation. The split
queries use rational bucket counts and state the independence assumption
in their findings. `queries.diff`, `queries.mine` and
`queries.experiment_checks` reuse the same symbolic outputs.
