# Functional certification for the adopted candidate

The 18 installed environments recorded 20,184 passes and 6 platform skips in 20,190 test executions. Every skipped test passed in its paired environment on the other OS. All 666 framework cells passed.

| Framework | Supported settings and members | Unsupported settings and members rejected |
| --- | ---: | ---: |
| Django REST Framework | 152 | 70 |
| Flask | 75 | 147 |
| FastAPI | 75 | 147 |

Django REST Framework uses the native Django settings. Flask and FastAPI use `LoggerConfig`. The per-flag lookup gives the expected result and matching unit test for each framework.

| Environment | Windows executed / skipped | Linux executed / skipped |
| --- | ---: | ---: |
| py310-django42-drf316 | 1,537 / 0 | 1,537 / 0 |
| py311-django42-drf316 | 1,537 / 0 | 1,537 / 0 |
| py312-django52-drf316 | 1,537 / 0 | 1,537 / 0 |
| py313-django60-drf317 | 1,537 / 0 | 1,537 / 0 |
| py313-django61-drf318 | 1,537 / 0 | 1,537 / 0 |
| standalone-native | 5 / 0 | 5 / 0 |
| universal-core | 113 / 2 | 113 / 0 |
| universal-current | 1,146 / 2 | 1,146 / 0 |
| universal-min | 1,146 / 2 | 1,146 / 0 |

The suite passed 434 dedicated unsupported-option tests. The source-bound lookup lists the primary unit test for each protocol. [Flag cases](flag-cases.csv)

Real-server scenarios passed on Windows (django-wsgi, django-asgi, flask, fastapi) and Linux (django-wsgi, django-asgi, flask, fastapi, multiprocess).

Coverage reached 1,525 of 1,525 universal statements and every statement in 10 changed native files. Both source distributions produced wheels with the tested package payloads. Strict Twine, Sphinx, scoped Ruff and whitespace checks passed. [Quality and artifact receipts](checks.json)

Fourteen Linux scenarios forked inside sink, encoder and flush callbacks, with and without child runtime reset. The child traces cover each process-ownership guard. [Child traces, verification harness and socket results](quality-evidence.zip)

The capacity regression verified that a full one-event queue counts the dropped event, preserves the application response and delivers the next eligible event after draining. [Queue admission test](../../../../packages/api-logger/tests/test_capture_queue_admission.py)

The redesigned runtime improved metadata throughput over the previous implementation in the real HTTP pilot. Throughput loss against the bare applications exceeded the 5% saturation gate. [Flask and FastAPI metadata pilot](../../../benchmarks/2026-12-08-metadata-redesign.md)

| Fingerprint | SHA-256 |
| --- | --- |
| source_sha256 | `1c2966ceb97a4abf13747f94b026ad28577e56c8915a668bf604b0d4fc0e5467` |
| tests_sha256 | `f962b635c73529d6157a4e749d3b237b05bb1b7fadbd89e3fc9499ebbb34d994` |
| contracts_sha256 | `c6cdd7ac068abca107ee0b1c259169d33f00b4f8d486d82f7696a3d414d8e29e` |
| Installed certificate | `54abe96f1fe113ddec113ec8a62908df094650f7947b333fd57d850159cfe31c` |

## Cost profiles and overload

The benchmark measured 186 configurations and exercised 48 fault phases. 10 of 10 capture fixtures met their frozen CPU and allocation limits. A callback that held the Python interpreter lock for 20 ms raised HTTP p99 to 143.7 ms on DRF WSGI, 122.0 ms on Flask WSGI and 41.5 ms on FastAPI ASGI. [Flag cost lookup](behavior-and-cost.csv), [measured configurations](profile-costs.csv), [capture, callback and recovery results](costs-and-recovery.md)

<!-- source-bound performance links -->
## Release and supplementary measurements

- [Primary release performance assessment](release/README.md)
- [Supplementary native SQLite crossover](native-database-supplement/README.md)
<!-- end source-bound performance links -->
