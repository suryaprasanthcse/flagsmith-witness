"""Measure local SDK endpoint latency with and without the S2 middleware."""

import csv
import hashlib
import http.client
import math
import statistics
from time import perf_counter_ns

from bootstrap import read_env
from run_s2 import MIDDLEWARE, OUTPUT, compose, in_container, port, write_json

WARMUP = 30
SAMPLES = 200
MODES = ("enabled", "disabled", "disabled", "enabled")
ENDPOINTS = {
    "flags": ("GET", "/api/v1/flags/", None),
    "identities": ("POST", "/api/v1/identities/",
                   '{"identifier":"s2-staff","transient":true,"traits":[{"trait_key":"role","trait_value":"staff"}]}'),
}


def percentile95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def sample(connection, name, headers):
    method, path, body = ENDPOINTS[name]
    start = perf_counter_ns()
    connection.request(method, path, body, headers)
    response = connection.getresponse()
    payload = response.read()
    elapsed = perf_counter_ns() - start
    return response.status, elapsed, hashlib.sha256(payload).hexdigest()


def benchmark():
    headers = {"Content-Type": "application/json", "X-Environment-Key": read_env()["FLAGSMITH_SERVER_KEY"]}
    raw_path = OUTPUT / "sdk-samples.csv"
    context = []
    measurements = {endpoint: {"enabled": [], "disabled": []} for endpoint in ENDPOINTS}
    fingerprints = {endpoint: set() for endpoint in ENDPOINTS}
    with raw_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["phase", "middleware", "endpoint", "sample", "warmup", "http_status", "elapsed_ns", "body_sha256"])
        for phase, mode in enumerate(MODES, 1):
            # Recreate only the HTTP service, keeping the image, database and port fixed.
            compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "--wait-timeout", "60", "flagsmith",
                    gate=mode, timeout=90)
            state = in_container("import django; django.setup()\nimport json\nfrom django.conf import settings\n"
                                 "print(json.dumps(list(settings.MIDDLEWARE)))")
            if (MIDDLEWARE in state) != (mode == "enabled"):
                raise SystemExit(f"Middleware presence did not match phase {phase}")
            context.append({"phase": phase, "mode": mode, "middleware_present": MIDDLEWARE in state})
            connection = http.client.HTTPConnection("127.0.0.1", port(), timeout=20)
            try:
                for index in range(-WARMUP, SAMPLES):
                    for endpoint in ENDPOINTS:
                        status, elapsed, fingerprint = sample(connection, endpoint, headers)
                        writer.writerow([phase, mode, endpoint, index, index < 0, status, elapsed, fingerprint])
                        if status != 200:
                            raise SystemExit(f"SDK {endpoint} returned HTTP {status} in phase {phase}")
                        if index >= 0:
                            measurements[endpoint][mode].append(elapsed / 1_000_000)
                            fingerprints[endpoint].add(fingerprint)
            finally:
                connection.close()
            file.flush()

    summary = {}
    for endpoint, by_mode in measurements.items():
        stats = {
            mode: {"n": len(times), "median_ms": statistics.median(times), "p95_ms": percentile95(times)}
            for mode, times in by_mode.items()
        }
        delta = {metric: stats["enabled"][metric] - stats["disabled"][metric] for metric in ("median_ms", "p95_ms")}
        summary[endpoint] = {**stats, "enabled_minus_disabled_ms": delta,
                             "response_body_hashes": len(fingerprints[endpoint])}
    passed = all(row["response_body_hashes"] == 1 and row["enabled_minus_disabled_ms"]["p95_ms"] < 5
                 for row in summary.values())
    write_json(OUTPUT / "sdk-summary.json", {
        "result": "PASS" if passed else "FAIL", "phases": context, "endpoints": summary,
        "p95_method": "nearest rank", "warmup_per_endpoint_per_phase": WARMUP,
        "samples_per_endpoint_per_phase": SAMPLES, "required_p95_overhead_ms": "< 5",
    })
    for name, stats in summary.items():
        print(f"{name} SDK p95 overhead {stats['enabled_minus_disabled_ms']['p95_ms']:.3f} ms")
    if not passed:
        raise SystemExit("Stopped after SDK latency or response equivalence failed")


if __name__ == "__main__":
    benchmark()
