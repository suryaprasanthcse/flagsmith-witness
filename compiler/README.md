# Compiler

Use `extractor` to acquire the SDK document. `canonical.canonicalize` produces
canonical JSON bytes and `canonical.canonical_hash` gives their SHA-256. The
serializer preserves array order and the Python JSON numeric types.

`ir.load_environment` produces the compiler records from the extracted
document or its JSON encoding. Override positions follow source order. An
experiment annotation uses the SDK's experiment metadata and the materialized
rollout rules, including the frozen audience.
