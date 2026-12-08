# Django, Flask, and FastAPI benchmark - 2026-11-30

Logging worked in the tested configurations, but its performance cost is material.
The retained 5% metadata throughput-loss gate is **not met**. Native Django signals
can block requests, and its default database queue can grow during blocked writes.
The universal preview isolates slow output better by bounding retention and
dropping logs, but capture and event preparation still consume application CPU.

These are local diagnostic measurements, not production capacity estimates or a
release certification. The Flask timing variability is particularly large.

## Scope and method

- Native Django/DRF uses this checkout's `drf_api_logger`, version 1.4.1 metadata.
  Flask and FastAPI use the **local universal preview** in `packages/api-logger`.
  They are not supported by the published Django distribution through this test.
- Package source SHA256 throughout:
  `8b863267cca37279701b8b4102c2b5cd90265cea4e5b9f912af805d2e3b98042`.
  No package implementation, defaults, APIs, or migrations were changed for this
  benchmark. The harness uses fixture-only fault injection.
- Windows 11 Pro, build 26300; Intel i9-14900KS, 24 physical / 32 logical cores,
  approximately 64 GiB RAM. Server affinity: logical CPUs 4, 8, 10, 12; client: 6.
  These map to distinct performance cores. This is not an isolated Linux host.
- Django 6.0.6 + DRF 3.17.1 and Flask 3.1.3 use Waitress 3.0.2 with one application
  thread for throughput tests. FastAPI 0.165.0 uses Uvicorn 0.55.0 with one event
  loop. Fault tests use four WSGI threads and four client connections.
- Primary Django/Flask measurements use CPython 3.13.0. FastAPI uses 3.12.16 after
  an uninstrumented 3.13.0 baseline crashed. Compare each mode with its own
  framework/runtime baseline, not raw speeds between frameworks.
- Healthy throughput: five runs per mode, 10,000 measured requests per run after
  500 warmup requests; eight persistent client connections; fresh server per
  scenario. Scenario order reverses on alternate runs. The two endpoints are a
  tiny JSON GET and a POST consuming/echoing exactly 1,024 bytes of JSON.
- Responses are checked for status and exact decoded content. Timing includes
  reading the full response. CPU is measured inside the actual server process,
  not the Windows Python launcher. RSS/threads are sampled every 50 ms. All 100
  primary runs reused eight connections without connection-close responses.
- `baseline` omits instrumentation. `disabled` installs the disabled path.
  `metadata` enables correlation and metadata only. Django uses a counting signal
  listener; universal uses a counting encoded sink. `capture` also includes
  headers and request/response JSON. These healthy sinks do not represent console,
  disk, network, or telemetry-exporter performance.
- Separate native `database` tests enable capture and correlation, real temporary
  SQLite writes, batch size 50, interval 1 second, and the default unbounded queue.
  This is an explicit configuration, not a test of every stock setting.
- Synthetic Authorization, Cookie, and password values are checked in the first
  three delivered samples per server (database samples inspect the first record
  of a batch). No sampled secret leaked. This is not an exhaustive masking audit.

The [harness](../../scripts/benchmark_frameworks.py),
[derived summary](2026-11-30-summary.json), and environment inventories
([3.13](2026-11-30-python313-environment.txt),
[3.12](2026-11-30-python312-environment.txt)) accompany this report.

## Healthy throughput and latency

Each row is the median of five runs. Latency columns are medians of per-run
percentiles, not percentiles pooled across runs. Loss is
`100 * (1 - median(mode RPS) / median(baseline RPS))`.

| Framework / workload | Mode | Requests/sec | Loss | p95 ms | p99 ms | Server CPU us/request |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Django tiny | Baseline | 4,059 | - | 2.77 | 7.16 | 247 |
| Django tiny | Disabled | 3,984 | 1.9% | 2.99 | 7.08 | 264 |
| Django tiny | Metadata signal | 2,275 | 44.0% | 6.52 | 8.66 | 445 |
| Django 1 KB | Baseline | 3,568 | - | 3.76 | 7.24 | 284 |
| Django 1 KB | Metadata signal | 1,791 | 49.8% | 8.14 | 29.13 | 558 |
| Django 1 KB | Capture signal | 1,505 | 57.8% | 12.08 | 43.69 | 658 |
| Flask tiny | Baseline | 6,149 | - | 2.01 | 6.28 | 173 |
| Flask tiny | Disabled | 5,064 | 17.6% | 2.16 | 7.10 | 206 |
| Flask tiny | Metadata | 4,537 | 26.2% | 2.71 | 6.72 | 239 |
| Flask 1 KB | Baseline | 4,675 | - | 2.60 | 6.71 | 225 |
| Flask 1 KB | Metadata | 3,650 | 21.9% | 3.02 | 7.92 | 303 |
| Flask 1 KB | Capture | 1,886 | 59.7% | 8.62 | 49.87 | 478 |
| FastAPI tiny | Baseline | 5,395 | - | 1.82 | 6.37 | 161 |
| FastAPI tiny | Disabled | 5,442 | -0.9% | 1.84 | 6.45 | 161 |
| FastAPI tiny | Metadata | 4,218 | 21.8% | 2.41 | 6.84 | 206 |
| FastAPI 1 KB | Baseline | 4,283 | - | 2.35 | 6.74 | 203 |
| FastAPI 1 KB | Metadata | 3,462 | 19.2% | 2.97 | 7.36 | 255 |
| FastAPI 1 KB | Capture | 2,394 | 44.1% | 6.26 | 8.53 | 369 |

Tiny-endpoint metadata loss in paired runs ranged from 43.4-52.1% for Django,
6.1-38.8% for Flask, and 21.6-25.3% for FastAPI. Flask's disabled path returns the
original application, yet it measured 1.8-22.4% slower. That is evidence of
environment/server variability, not evidence that disabling logging costs 17.6%.
Its metadata estimate is directional and cannot establish a precise 5% boundary.
FastAPI's metadata loss is more consistent and independently fails that gate.

Median peak RSS was approximately 64-65 MiB for native signal modes, 45-46 MiB
for Flask modes, and 51-53 MiB for FastAPI modes. These are short-run process
measurements; they do not establish long-term leak freedom.

The separate SQLite series was considerably more repeatable:

| Django 1 KB | Requests/sec | p95 ms | p99 ms | Server CPU us/request |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 3,642 | 3.20 | 7.06 | 270 |
| Capture + database | 1,624 | 7.88 | 10.13 | 759 |

This is **55.4% throughput loss**. Database mode ranged from 1,601 to 1,638 RPS.
Server CPU includes the background writer. Every run inserted all 10,500 records,
including warmup, with no failed inserts or drops. SQLite is not a substitute for
testing the application's real database and connection limits.

Across the primary steady and SQLite series, **1,000,000 measured requests**
completed with zero HTTP errors or content mismatches, complete healthy log
delivery, and zero logging drops. These counts exclude warmup, diagnostic
attempts, moderate-load runs, and deliberate fault tests.

Raw data: [Django/Flask](2026-11-30-framework-steady.json),
[FastAPI](2026-11-30-fastapi-python312.json),
[SQLite](2026-11-30-django-database.json).

## Moderate traffic

One 3,000-request run per mode offered 500 RPS on the 1 KB endpoint. All nine
scenarios achieved 499.7-500.1 RPS on average, with no errors and complete
healthy delivery. Scheduled p99 includes lateness relative to the intended send
time, exposing delay hidden by waiting for a free client connection.

| Framework | Baseline / metadata / capture p95 ms | Baseline / metadata / capture scheduled p99 ms |
| --- | --- | --- |
| Django | 56.63 / 53.40 / 58.08 | 246.38 / 373.50 / 634.02 |
| Flask | 43.15 / 7.71 / 20.50 | 166.69 / 59.95 / 58.30 |
| FastAPI | 1.35 / 1.69 / 1.75 | 6.00 / 11.05 / 7.27 |

The WSGI baseline outliers and mode reversals make a latency-overhead claim
unreliable here. Achieving average throughput does not establish an application
SLA. This short Windows run needs confirmation with the production server and
load generator. Clients are capped at eight simultaneous requests, so this is
not an unlimited open-loop arrival test. FastAPI's loop-lag samples are in the raw
data, but Windows timer resolution and this monitor do not certify the plan's
sub-millisecond event-loop-lag budget.

Raw data: [WSGI](2026-11-30-wsgi-moderate.json),
[FastAPI](2026-11-30-fastapi-moderate.json).

## Output failures, blocking, and recovery

All measured fault requests returned the expected application response. Each
framework's deliberately failing endpoint returned HTTP 500, and subsequent
healthy requests succeeded. Logging did not hide the application error.

| Scenario | Native Django | Universal Flask / FastAPI |
| --- | --- | --- |
| Output sleeps 20 ms | Synchronous signal p95 33.36 ms; throughput 170 RPS with four application threads | Sink work stays off the request thread; p95 1.27 / 1.01 ms; 431 new drops each during this phase |
| Output raises | 500 signal failures did not fail HTTP requests; legacy signal has no loss counter, so the fixture counted failures | Circuit opened; failures and dropped events were counted; later delivery resumed |
| Output blocks for up to 750 ms | Slowest request 775.8 ms | Slowest request 6.1 / 6.6 ms during the blocked phase; queues filled and logs dropped |
| Logging worker exits | Not injected into the native request-thread signal | One worker restart each; subsequent delivery succeeded without replaying failed events |
| App raises | HTTP 500 and healthy next request | HTTP 500 and healthy next request |

Universal fault tests deliberately use **64 events**, a 1 MiB queue budget,
16 KiB maximum event size, 50 ms shutdown timeout, and 50-200 ms recovery backoff.
These differ from defaults. At saturation, the 64-event configuration dropped
some FastAPI events even during healthy phases. This is not a healthy-default
loss finding: default-capacity steady runs delivered every event.

With output blocked through 4,000 additional requests, universal retention
stayed at 64 pending events, approximately 18.4 KiB of encoded event data.
Flask counted 3,936 drops. FastAPI counted 3,936 additional drops plus 36 from
warmup. Process RSS fluctuated around 45-46 MiB and 52-53 MiB respectively.
The event-count cap was the binding constraint here; this does not independently
test the byte limit with large events.

Closing those blocked runtimes returned in 54.1 / 55.2 ms and marked 64 events
unflushed. One worker-held event and its thread remained until the fixture
released the output call. After release, pending memory returned to zero and
the worker exited; application requests still succeeded after logger shutdown.
**A permanently blocked Python callback cannot be forcefully healed by replacing
its thread safely.** The implementation bounds retention and shutdown waiting;
it does not guarantee that arbitrary output code will finish.

A supplementary 5.5-second stall check on both universal adapters confirmed
`sink_stalled=true`, 64 pending events, stable thread counts during continued
traffic, and resumed delivery after release. This tests detection and recovery
from a released stall, not recovery of a dead application process.

For native database logging, four blocks of 1,000 requests produced:

| Queue configuration | Waiting records after 4,000 requests | Retained bytes counter | Drops | RSS before / after |
| --- | ---: | ---: | ---: | --- |
| Default unbounded | 3,950 plus 50 in flight | 0, accounting disabled | 0 | 67.68 / 80.42 MiB |
| Opt-in 256 KiB cap | 19 plus 50 in flight | 261,855 | 3,931 | 67.80 / 69.39 MiB |

Releasing storage wrote all 4,000 unbounded records and all 69 accepted bounded
records. Queue bytes and backlog returned to zero. Continued blocked writes
would keep growing the unbounded queue; the short run demonstrates growth, not
the point at which this machine would exhaust memory. The cap limits accounted
payload retention, not total process RSS.

A separate database-exception test counted 1,000 failed inserts while preserving
all HTTP responses, then successfully wrote 1,000 new records after storage
recovered. Failed records were not replayed. Native worker recovery remained
disabled by default; ordinary handled database exceptions do not require a
worker restart.

Raw evidence: [WSGI faults](2026-11-30-wsgi-faults.json),
[FastAPI faults](2026-11-30-fastapi-faults.json),
[long stalls](2026-11-30-universal-long-stall.json),
[database exceptions](2026-11-30-django-database-failure.json).

## Interpretation and release blockers

1. **Performance gate remains open.** FastAPI metadata loss of 21.8% is well above
   5%. Native signal and database costs are also material. Flask needs a less
   variable benchmark environment before assigning a precise percentage.
2. **Native callbacks can block the application.** Signals and custom handlers
   execute synchronously. The slow-signal experiment demonstrates this; custom
   handlers were inspected in source but not separately load-tested.
3. **Default native storage retention is unbounded.** A stalled database can
   exhaust memory over time. The opt-in byte cap protects retention by losing
   logs visibly; changing the legacy default remains a compatibility decision.
4. **Universal delivery is best effort.** Bounded queues preserve responsiveness
   under the tested I/O stalls, but overload drops records. Backoff can also drop
   the first requests after an output becomes healthy. Worker replacement does
   not resurrect a crashed application, and Python threads do not isolate a
   CPU-bound or GIL-holding sink. Those sink types were not tested here.
5. **Capture costs CPU on the request path.** Source inspection shows event
   construction, correlation, masking/parsing, encoding, and queue admission
   before asynchronous delivery. Background output does not move all this work
   off the request path. The measured CPU increase supports further profiling;
   it does not attribute an exact fraction to each function.

Next implementation work should profile these paths, retain masking and all
existing flag contracts, and remeasure against the same baseline. Before a
release claim, run the specified five paired 100,000-request acceptance series
on a stable host, production WSGI/ASGI workers, and the intended database/sinks.
Also cover long-lived streams, large bodies, disconnects, CPU-bound sinks,
multiple processes, fork/reload, and observability/profiling flag combinations.
This benchmark does not establish that every flag works or that every possible
failure self-heals. Existing functional tests remain separate evidence.

## Invalid and incomplete diagnostic attempts

- Early calibration omitted Django `CommonMiddleware`, so responses lacked a
  Content-Length and Waitress closed each connection. This exhausted local
  sockets. The fixture was corrected for every Django mode; invalid samples
  remain under ignored `build/` and are excluded from all tables. This was a
  benchmark defect, not a logger failure.
- The Python 3.13.0 run completed 63 scenarios before an uninstrumented FastAPI
  JSON baseline exited. A diagnostic retry reproduced exit code `3221225477`
  (`0xC0000005`), with an access-violation stack in Windows asyncio socket handling.
  See the [crash record](2026-11-30-python313-crash.jsonl). Its root cause is not
  established. The logger was absent, so it cannot be attributed to logger
  instrumentation. The 60 completed WSGI rows remain in the primary analysis;
  three FastAPI pilot rows are excluded. All FastAPI modes were rerun on 3.12.16.
- An additional [Python 3.12 WSGI diagnostic](2026-11-30-django-flask-python312.json)
  was stopped after 16 completed Django scenarios because uninstrumented timings
  were unstable. It did not reach Flask and is not a completed comparison.
  Those samples are retained, not pooled with primary data. This reinforces the
  host/runtime limitations rather than proving runtime-specific causation.

## Reproduction

Install dependencies into disposable environments, including the local core:

```powershell
python -m pip install -e . -e ./packages/api-logger Django==6.0.6 djangorestframework==3.17.1 Flask==3.1.3 fastapi==0.165.0 uvicorn==0.55.0 waitress==3.0.2 psutil==7.2.2
python scripts/benchmark_frameworks.py --frameworks django flask --requests 10000 --runs 5 --output build/wsgi-steady.json
python scripts/benchmark_frameworks.py --frameworks fastapi --requests 10000 --runs 5 --output build/asgi-steady.json
python scripts/benchmark_frameworks.py --suite database --frameworks django --requests 10000 --runs 5 --output build/database.json
python scripts/benchmark_frameworks.py --suite faults --frameworks django flask --requests 1000 --concurrency 4 --wsgi-threads 4 --output build/wsgi-faults.json
python scripts/benchmark_frameworks.py --suite faults --frameworks fastapi --requests 1000 --concurrency 4 --wsgi-threads 4 --output build/asgi-faults.json
python scripts/benchmark_frameworks.py --suite moderate --frameworks django flask --requests 3000 --runs 1 --rps 500 --output build/wsgi-moderate.json
python scripts/benchmark_frameworks.py --suite moderate --frameworks fastapi --requests 3000 --runs 1 --rps 500 --output build/asgi-moderate.json
python scripts/benchmark_frameworks.py --suite database-failure --frameworks django --requests 1000 --concurrency 4 --wsgi-threads 4 --output build/database-failure.json
python scripts/benchmark_frameworks.py --suite stall --frameworks flask fastapi --requests 1000 --concurrency 4 --wsgi-threads 4 --output build/long-stall.json
```

Use the recorded interpreter/environment for the appropriate framework; the
supplementary long-stall suite uses Python 3.12 for both universal adapters. Override
`--server-cpus`, `--client-cpu`, and `--wsgi-threads` for the host. Do not run suites
concurrently. The harness contacts only disposable loopback servers, creates
temporary SQLite files, and terminates its own child processes. `--resume` checks
package source, runtime versions, and workload configuration before reusing rows.
It preserves completed measurements; it must not conceal failed attempts.

## Verification of this benchmark change

The primary accounting check validated 100 runs and 1,000,000 measured requests.
All 11 JSON result/summary files parse and match the unchanged package source
hash; none contain unexpected HTTP errors or sampled privacy leaks. Report links
resolve. Scoped Ruff checks, formatting, Python compilation, four CLI/input-resume
guards, `git diff --check`, and a Sphinx build with warnings as errors passed.
No benchmark servers remained running. Package regression suites and coverage
were not rerun because this turn changed only the harness and documentation;
the previous implementation evidence remains separate.

Confidence: **8/10** for the demonstrated failure behavior and FastAPI cost;
**5/10** for precise WSGI overhead percentages because of host variability.
