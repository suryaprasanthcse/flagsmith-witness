# Orrery

WP05's grammar emits a document and 20 identities per index by default.
The coverage run replays the same seed and index prefix to reproduce its
feedback choices. Use the pinned reference dependencies.

```text
python -m orrery.run_grammar --seed 20261127 --output reports/wp05/coverage.json
```

The report records reached condition cells, document shapes, verified bucket
boundaries, refusals, and any minimized SDK-oracle disagreement.

WP16 provides an adapter entry point for G1–G4 and G7, typed discrepancy
triage, regression minimization and an isolated worker that stops on timeout.
Gate adapters supply the measured result. The harness enforces the G1 case
counts. A missing adapter produces an `[unmeasured]` report and exit code 2.

```text
python -m orrery.harness G1 --mode smoke --adapter module:function --output runs/g1.json
```

`synthesis.from_model` concretizes a compiled query's typed model and
identity bucket intervals. `synthesis.synthesize` also accepts explicit
trait-hash requirements and successive typed assignments. A budget failure
returns the named `concretization` result for the query layer.

`reference/` holds oracle O-R, the reference evaluator (WP04). How to run it and what it has been measured against: [reports/wp04/WP04_REPORT.md](../reports/wp04/WP04_REPORT.md).
