# Functional certification, December 8

**Flag behavior passed across DRF, Flask and FastAPI. Full performance certification remains open.** The candidate completed 20,060 test executions in 18 installed environments. There were 20,057 passes and three Windows skips for POSIX fork behavior. The corresponding Linux fork tests passed.

| Framework | Supported cells passed | Unsupported cells rejected | Dedicated rejection tests |
| --- | ---: | ---: | ---: |
| Django REST Framework | 152 | 70 | 70 WSGI and 70 ASGI |
| Flask | 75 | 147 | 147 WSGI |
| FastAPI | 75 | 147 | 147 ASGI |
| Total | 302 | 364 | 434 |

Every unsupported setting, nested key and enumerated member has its own passing rejection test for each applicable protocol. Zero rejections inherit a parent setting's test. Of the 666 framework cells, 663 map directly to named tests for the individual option or member. The remaining three describe the `instrument` entry point, one per framework, and link to its argument-specific tests. The lookup lists the primary test IDs for each WSGI, ASGI or service case. [Per-flag lookup](flag-cases.csv)

DRF continues to use native Django settings. Flask and FastAPI use `LoggerConfig`. The tests exercise supported behavior and reject unsupported options at the public configuration boundary. The Django tests also send a POST through the same initialized handler after rejection and verify the HTTP 201 status and echoed body.

## Installed environments

| Environment | Framework versions | Windows executed / skipped | Linux executed / skipped |
| --- | --- | ---: | ---: |
| Python 3.10 native | Django 4.2.30, DRF 3.16.1 | 1,536 / 0 | 1,536 / 0 |
| Python 3.11 native | Django 4.2.30, DRF 3.16.1 | 1,536 / 0 | 1,536 / 0 |
| Python 3.12 native | Django 5.2.20, DRF 3.16.1 | 1,536 / 0 | 1,536 / 0 |
| Python 3.13 native | Django 6.0.11, DRF 3.17.2 | 1,536 / 0 | 1,536 / 0 |
| Python 3.13 native | Django 6.1.4, DRF 3.18.3 | 1,536 / 0 | 1,536 / 0 |
| Python 3.12 standalone native | Django 5.2.20, DRF 3.16.1, optional companion absent | 5 / 0 | 5 / 0 |
| Python 3.10 universal minimum | Flask 3.0.3, FastAPI 0.115.14 | 1,123 / 1 | 1,123 / 0 |
| Python 3.13 universal current | Flask 3.1.3, FastAPI 0.165.1 | 1,123 / 1 | 1,123 / 0 |
| Python 3.10 universal core | Framework-free | 99 / 1 | 99 / 0 |

Executed counts include skips. The certificate records the exact method names, installed environment hashes, socket module-origin attestations, and fork counterparts. [Functional certificate](functional-certificate.json)

## Protocol and lifecycle results

All nine real-server scenarios passed. Windows and Linux each ran DRF WSGI, DRF ASGI, Flask WSGI and FastAPI ASGI. Linux also ran a multiprocess server. The socket evidence records the actual checks for each scenario, including streaming, file transfer, client disconnect, output masking, exception handling and shutdown. [Per-scenario checks](checks.json)

- WSGI preserved the length of sized iterables, left streaming iterables unsized and preserved exception identity on early close. [WSGI response tests](../../../../packages/api-logger/tests/test_wsgi_output_size.py)
- Deferred metadata tests exercised byte reservations, oversized/invalid encoding and release of worker-held data. Failure tests checked queued-payload release and capture expiry while an observer waited on a lock. [Deferred metadata tests](../../../../packages/api-logger/tests/test_deferred_metadata.py), [recovery boundary tests](../../../../packages/api-logger/tests/test_recovery_boundaries.py)
- After initial thread creation failed, recovery respected its enable flag and restart budget. When both worker and supervisor startup failed, a subsequent request could recover delivery. A separate source-bound coverage probe closed the runtime between worker startup and coordinator registration, then verified that the runtime stayed closed with no pending event or live worker. [Recovery tests](../../../../packages/api-logger/tests/test_recovery_boundaries.py), [coverage collector](../../../../scripts/reference_coverage.py)

## Per-flag resource measurements

The 186 measured configurations cover supported top-level settings on DRF WSGI/ASGI, Flask and FastAPI. The accompanying lookup explains how each of the 666 framework cells relates to a resource profile. All ten capture fixtures passed their calibrated CPU/allocation limits. In 500-request diagnostic phases, a GIL-holding callback increased HTTP p99 to 156 ms on DRF, 102 ms on Flask and 42 ms on FastAPI. [Behavior and cost lookup](behavior-and-cost.csv), [measured profiles](profile-costs.csv), [workloads and recovery results](costs-and-recovery.md)

## Coverage, packages and performance

The Windows coverage run exercised all **1,381 universal implementation statements**. All ten native implementation files changed or added since 1.4.1 reached full statement coverage. The combined native and verification code reached 3,058 of 3,201 statements. Coverage combined the companion-installed tests with a trace from a native-only installation whose fallback file matched the checkout byte for byte.

Both `drf-api-logger 1.4.1` and the `api-logger 0.1.0a1` preview built a wheel and a source distribution. All four passed strict Twine checks. Sphinx built with warnings treated as errors, and the scoped Ruff and whitespace checks passed. The packages were not uploaded. [Checks and artifact hashes](checks.json)

The retained performance gates still apply, including the 5% universal metadata saturation limit. The earlier frozen source exceeded that limit. Its latency and throughput results belong to that source. This functional report provides no passing performance verdict for the successor. [Frozen reference measurements](../../../benchmarks/2026-12-08-frozen-reference.md)

| Fingerprint | SHA-256 |
| --- | --- |
| Runtime source | `f297b96b17de3244c28c0a1dd72cf26ffed230b991a22440767385234d038759` |
| Tests and verification inputs | `2515be0e80cec99831b5e6b0c386ae88434001f9c60b1487b1c4112112a21554` |
| Contracts | `c6cdd7ac068abca107ee0b1c259169d33f00b4f8d486d82f7696a3d414d8e29e` |
| Functional certificate | `ea87be3ba10e9f14633a5fe44c54fad900f7fe8e3825cce5e2de78194f37cd1d` |
| Per-flag lookup | `cd1faaa5dac12a62bd3aadc672030112bed1bad3d25ca4495225ea3da70ffb3d` |
