# Certification and performance assessment - 2026-12-03

**The current revision fails performance certification.** All four universal
metadata comparisons exceed the required 5% throughput-loss limit. The
functional matrix passes on both Windows and Linux.

## Scope and compatibility

The measured runtime fingerprint is
`02140b9ee338ad15b41f42b8703833519e8ac2c8d33cc1b9135ef68c737135b2`.
Native settings, defaults, migrations, signal timing and formats remain unchanged.
The native queue byte cap and recovery remain opt-in. Flask and FastAPI use the
universal configuration and explicitly reject native-only options.

All 18 installed environments passed their required cases: 18,584 executions,
with three named Windows POSIX-fork skips whose Linux counterparts passed.
The contract matrix contains 302 supported behavior cells and 364 explicitly
unsupported cells, with no missing or failed cells. This covers the enumerated
contracts and selected-value interactions, not every possible combination.
All nine real-socket protocol scenarios passed. Universal statement coverage is
1,344/1,344; native plus verification coverage is 3,035/3,164. Seven modified native
runtime files and every verification module have full statement coverage.
The [functional assessment](../validation/flag-verification/functional-2026-12-03.json)
records the environment versions, per-run checksums and protocol outcomes.

## Changes under assessment

- Native scalar masking avoids resolving sensitive keys when no key traversal or
  query assignment can occur. Actual masking continues to use live settings.
- The native disabled path reads the metrics master switch once before checking
  individual metric features. It continues to observe changes to live settings.
- Universal metadata freezes an immutable snapshot at response completion and
  encodes it in the bounded delivery worker. Smaller event caps retain immediate
  encoding and size validation. Reservation ownership and failure accounting are
  covered through conversion errors, encoding errors, shutdown and recovery.
- WSGI metadata skips unnecessary response-header observation; request-header
  observation remains bounded. One-shot header iterables retain replay behavior.

## Reference method

Linux under WSL2, Python 3.13.18, Django 6.1.3 / DRF 3.18.3, Flask 3.1.3,
FastAPI 0.165.0, Waitress 3.0.2 and Uvicorn 0.55.0. HTTP saturation uses five
paired repetitions of 100,000 requests, 500 warmup requests, eight persistent
connections, server CPU 4, client CPU 6, and one Waitress application thread.
Logging workers share the server CPU. No intentional test/build workloads run
alongside acceptance measurements. WSL and host scheduling noise still apply.

The steady run was checkpointed after 60 complete rows, covering Django and
Flask. An isolated optimization experiment ran while acceptance measurement was
stopped. It was rejected. The unchanged production source resumed for all
FastAPI repetitions. No baseline/candidate pair crossed the pause. The final
JSON retains the resumption record; the checkpoint preserves source provenance.

Throughput effects are paired with the same workload and repetition. A two-sided
95% interval must fit inside the unchanged limit to pass: 5% universal metadata,
2% disabled mode and 3% native equivalent-mode migration. Overlapping intervals
are inconclusive. No healthy-log loss is accepted as a throughput improvement.

Moderate-load measurements include client scheduling delay in p95/p99 latency.
They use fixed offered rates of 800 Django, 1,800 Flask and 2,500 FastAPI requests
per second. Native migration compares the same signal or database configuration
against released 1.4.1 commit `835dfbc3ac7364429c2a8c554c05ce14b48f6a86` on
both WSGI and ASGI. Native database comparisons use real temporary SQLite writes.

## Saturation and migration results

The completed saturation reference contains 90 runs and 9,000,000 measured
requests, with no HTTP errors or incomplete healthy delivery.

| Scenario | Mean throughput loss | 95% paired interval | Limit | Throughput verdict |
| --- | ---: | ---: | ---: | --- |
| Flask tiny metadata | 27.61% | 26.23-29.00% | 5% | Failed |
| Flask 1 KiB metadata | 21.76% | 20.55-22.96% | 5% | Failed |
| FastAPI tiny metadata | 21.09% | 19.71-22.47% | 5% | Failed |
| FastAPI 1 KiB metadata | 16.82% | 13.91-19.74% | 5% | Failed |
| Django disabled | 1.04% | -1.78-3.86% | 2% | Inconclusive |
| Flask disabled | -0.88% | -3.71-1.95% | 2% | Passed |
| FastAPI disabled | 2.50% | -0.43-5.42% | 2% | Inconclusive |

Flask tiny metadata also fails p95 latency. FastAPI metadata fails both p95 and
p99 latency budgets on both payloads. Its mean p99 loop-lag increase is 0.473 ms
for tiny responses and 0.458 ms for JSON, above the 0.250 ms limit with both
confidence intervals wholly above the limit. Flask disabled passes all assessed
gates; the Django and FastAPI disabled results remain inconclusive overall.

Django sustained 800 requests per second in each of 15 moderate-load runs
(1.5 million measured requests). Median scheduled p95 latency across five
repetitions was 0.455 ms for baseline, 0.581 ms for metadata and 0.601 ms for
capture. All responses and healthy delivery checks passed. Native migration and
the two universal moderate-load comparisons are being measured separately.

[Saturation measurements](2026-12-03-linux-steady.json) and
[Django moderate-load measurements](2026-12-03-linux-moderate-django.json).

At 1,800 requests per second, Flask sustained the offered load and passed the
metadata p95 budget. Its p99 budget failed across the five paired repetitions.
Median scheduled p99 was 0.475 ms for baseline, 1.923 ms for metadata and
7.736 ms for capture. [Flask moderate-load measurements](2026-12-03-linux-moderate-flask.json).

## Capture CPU and allocations

All ten capture fixtures passed the frozen follow-up CPU/allocation ceilings.
Calibration was added during this follow-up, not at the original planning stage.
Its formulas and fixture fingerprints were frozen before the new candidate run
and were not raised after measurement. CPU includes delivery drain; allocation
uses separate single-event tracemalloc probes. These are universal-core resource
measurements, not HTTP throughput or whole-process memory limits.

| Fixture | Mean CPU per event | Maximum traced allocation |
| --- | ---: | ---: |
| 1 KiB JSON | 47.64 us | 15,761 bytes |
| Request capture boundary | 173.56 us | 276,817 bytes |
| Response capture boundary | 166.32 us | 334,329 bytes |
| 1,200-key object | 3,922.15 us | 324,262 bytes |
| 8 KiB in 32-byte chunks | 209.19 us | 75,547 bytes |

Passing these calibrated ceilings does not imply negligible cost. The many-key
fixture takes roughly 3.9 ms per event on this reference.

## Per-flag and callback diagnostics

There are 186 profiles: 50 active native flags plus a baseline on each of WSGI
and ASGI, and 41 active universal options plus a baseline on each framework.
Each uses 1,000 measured requests after warmup, plus a separate allocation probe.
No profile changed the expected HTTP responses or leaked sampled fixture
credentials. Small-capacity configurations intentionally exercise counted drops.
The [flag lookup](../validation/flag-verification/behavior-and-cost.csv) identifies
directly measured configurations, nested options covered by a parent profile,
integration contracts and unsupported settings. Its profile identifiers match
the [cost measurements](../validation/flag-verification/profile-costs.csv).
The two queue-byte-cap profiles counted 130 drops on Flask and 173 on FastAPI.
The FastAPI queue-count-cap profile counted nine. These counts include warmup and
the separate allocation probes. Each profile records its exact configuration.

The 20 ms callback profiles preserve HTTP responses and recover on later healthy
requests, but show substantial scheduling effects. Native callbacks remain
synchronous. Universal delivery threads do not isolate CPU-bound or GIL-holding
callbacks: the measured Flask GIL-holding phase fell from about 5,839 to 123 rps,
and FastAPI from about 5,738 to 855 rps. These short phases expose a limitation;
they are not confidence-bounded throughput acceptance results. A permanently
blocked live callback cannot safely be killed by another Python thread.

## Optimization experiments

A delivery-only diagnostic sent one pre-encoded synthetic event through the
existing bounded runtime for each successful request. In three pairs of 20,000
requests the mean throughput loss was 12.62% for Flask and 3.86% for FastAPI.
Every enabled run delivered all 20,500 measured and warmup events. The
diagnostic bypasses request observation and per-event encoding, so its scope is
the delivery path on these endpoints. The Flask result makes delivery a target
for redesign even if request observation becomes cheaper.
[Measurements](2026-12-03-linux-preencoded-diagnostic.json) and
[diagnostic harness](2026-12-03-preencoded-diagnostic.py.txt).

Compiled shadow-package experiments remain outside the distribution. The latest
typed-state/configuration experiment passed 918 behavioral tests, then failed
its three-pair 20,000-request pilot: 28.97% Flask and 22.02% FastAPI throughput
loss. It was rejected, and the production package retains its Python runtime.
No required logging behavior or performance threshold was removed to improve
these figures.

## Faults, memory and remaining gates

Pending refreshed full failure, stall, native database failure and bounded-memory
stress artifacts. A dead application process still requires an external process
supervisor. Queue payload accounting is not a whole-process RSS guarantee.

Final gate table, artifact links, packaging rebuild and documentation checks
remain to be filled from completed evidence. Nothing has been published.
