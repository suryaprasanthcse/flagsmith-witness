# Orrery

WP05's grammar emits a document and 20 identities per index by default.
The coverage run replays the same seed and index prefix to reproduce its
feedback choices. Use the pinned reference dependencies.

```text
python -m orrery.run_grammar --seed 20261127 --output reports/wp05/coverage.json
```

The report records reached condition cells, document shapes, verified bucket
boundaries, refusals, and any minimized SDK-oracle disagreement.

Reserved for the generator, fuzzing, minimization, witness synthesis, oracles, and benchmarks.

`reference/` holds oracle O-R, the reference evaluator (WP04). How to run it and what it has been measured against: [reports/wp04/WP04_REPORT.md](../reports/wp04/WP04_REPORT.md).
