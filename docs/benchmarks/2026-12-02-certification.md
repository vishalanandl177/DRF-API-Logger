# HTTP performance and failure assessment - 2026-12-02

**Release verdict: failed.** Functional flag verification passes, but the retained
5% universal metadata throughput-loss limit does not. FastAPI metadata also fails
the latency and event-loop-lag budgets. No limit was relaxed.

## Reference and method

[Raw steady measurements](2026-12-02-linux-steady.json) contain 90 runs and
9,000,000 completed measured requests. Each scenario has five paired repetitions
of 100,000 requests, preceded by 500 warmup requests. Each pair uses a fresh
server; scenario ordering reverses on alternating repetitions. Eight persistent
HTTP connections generate near-saturation load. Responses are checked, not merely
counted. Logging scenarios drain before delivery accounting is accepted.

The reference is Linux under WSL2, Python 3.13.18, Django 6.1.3 / DRF 3.18.3,
Flask 3.1.3, FastAPI 0.165.0, Uvicorn 0.55.0, Waitress 3.0.2, psutil 7.2.2.
The application server is pinned to logical CPU 4 and the client to CPU 6;
Waitress has one application thread. Logging workers share the server's CPU.
No certification suites or other intentional CPU-heavy jobs ran concurrently.
Pinning does not eliminate host or WSL scheduling noise. Values are workload-
and server-specific and must not be used to rank frameworks.

The throughput effect is `1 - candidate_rps / paired_baseline_rps`. Intervals
use the mean of five paired effects and a two-sided 95% Student t interval
(df=4). A limit passes only when the upper confidence bound is within it;
a lower bound above the limit fails; overlap is inconclusive. CPU/RSS values
include the entire server process. The maximum observed server RSS was 49 MiB,
not a logger-only memory bound.

## Throughput results

| Scenario | Mean loss | 95% interval | Limit | Verdict |
| --- | ---: | ---: | ---: | --- |
| Flask tiny, metadata | 35.30% | 32.67-37.92% | 5% | Failed |
| Flask 1 KiB JSON, metadata | 27.89% | 24.96-30.82% | 5% | Failed |
| FastAPI tiny, metadata | 24.04% | 23.37-24.72% | 5% | Failed |
| FastAPI 1 KiB JSON, metadata | 20.16% | 18.36-21.96% | 5% | Failed |
| Django tiny, disabled | 3.99% | 0.61-7.37% | 2% | Inconclusive |
| Flask tiny, disabled | 2.82% | -1.09-6.73% | 2% | Inconclusive |
| FastAPI tiny, disabled | -0.29% | -2.17-1.58% | 2% | Passed throughput only |

All three disabled scenarios remain inconclusive overall because at least one
latency interval crosses its limit. Negative loss means the candidate was faster
in that sample, not proof of a speedup. Native metadata logging adds 47.19% and
42.08% mean throughput loss on the tiny and 1 KiB workloads respectively. Those
numbers measure the total cost of enabling native signal logging. They do not
test the plan's separate <=3% migration gate against the previous implementation
with identical settings.

FastAPI metadata's p95 and p99 increases exceed their allowed budgets on both
workloads. Its p99 event-loop-lag increase is 0.811 ms (95% interval 0.573-1.049 ms)
for tiny responses and 0.967 ms (0.825-1.108 ms) for 1 KiB JSON, exceeding 0.250 ms.
Flask's sampled p95/p99 deltas pass, despite its lower throughput. Closed-loop
queueing and scheduling can produce that combination; the latency result does
not cancel the throughput failure. Full paired latency results are in the
[machine-readable assessment](../validation/flag-verification/summary.json).

There were zero measured request errors, zero connection-close responses, and
complete healthy delivery in every enabled steady run. No healthy universal logs
were dropped, failed or left unflushed. These reliability observations do not
establish acceptable overhead.

## Fault, resource and application effects

The separate [fault runs](2026-12-02-linux-faults.json) cover slow, failing,
short-blocked and terminated output workers. They use four application threads
for WSGI, four clients and 500 requests per phase. They are fault observations,
not substitutes for the five-pair steady performance reference.

- HTTP responses remained correct in measured fault phases. Expected application
  errors remained HTTP 500 and subsequent health requests succeeded.
- Universal output failure and confirmed worker exit dropped/counted affected
  events, then delivered future requests after recovery. Failed events were not
  replayed. Queue count stayed within 64 pending events in blocked-output phases.
- [Long stalls](2026-12-02-linux-stall.json) were detected after the configured
  threshold. A live blocked worker was not duplicated. After releasing the sink,
  future events were delivered and stall status cleared on both frameworks.
- Bounded shutdown returned in about 50 ms on both universal adapters. One
  callback-owned event remained accounted while that callback was still blocked;
  it was released after the callback returned. A timeout cannot kill arbitrary
  Python code or guarantee immediate release of callback-owned memory.
- Native slow signal callbacks delayed requests, as required by backward
  compatibility. They remain synchronous. Native custom database handlers also
  execute on the request path. Async delivery does not provide isolation from
  arbitrary CPU-bound or GIL-holding callbacks.
- The default native database queue grew from 450 to 1,950 queued events during
  four blocked phases (plus the in-flight batch). With a 262,144-byte cap it
  stayed at 261,855 accounted bytes and dropped 1,931 of 2,000 events. Both modes
  delivered accepted events after release. Unbounded mode's `queue_bytes=0`
  means accounting is disabled, not that it consumes no memory.
- The [database-exception run](2026-12-02-linux-database-failure.json) verifies
  failed-batch accounting and future delivery after the backend recovers.
- The [60,000-request bounded-memory stress](2026-12-02-linux-memory.json)
  retained at most 32 pending events, zero capture bytes after each phase and
  three threads. RSS stayed at 19,398,656 bytes across six phases. Close returned
  in 10.15 ms. This short direct-runtime stress does not certify a long soak or
  a whole-application memory ceiling.

All fault workloads use synthetic values. Privacy samples reported no leaked
fixture credentials. Package source and benchmark-script hashes are retained in
the HTTP artifacts. The memory stress artifact has an additional provenance
record in the certification summary.

## Reproduction

Run from a source checkout with installed native and universal packages and the
versions above. On a Linux reference with logical CPUs 4 and 6 available:

```bash
python scripts/benchmark_frameworks.py --suite steady --frameworks django flask fastapi --requests 100000 --runs 5 --concurrency 8 --server-cpus 4 --client-cpu 6 --wsgi-threads 1 --output build/linux-certification-steady.json
python scripts/benchmark_frameworks.py --suite faults --frameworks django flask fastapi --requests 500 --concurrency 4 --server-cpus 4 --wsgi-threads 4 --output build/linux-certification-faults.json
python scripts/benchmark_frameworks.py --suite stall --frameworks flask fastapi --requests 1000 --concurrency 4 --server-cpus 4 --output build/linux-certification-stall.json
python scripts/benchmark_frameworks.py --suite database-failure --frameworks django --requests 500 --concurrency 4 --server-cpus 4 --output build/linux-certification-database-failure.json
python scripts/stress_universal_memory.py
```

## Remaining acceptance work

The [certification assessment](../validation/flag-verification/README.md) records
the passing behavior/platform evidence separately from this failed performance
verdict. Universal metadata requires further redesign and remeasurement, without
weakening output, privacy, resource bounds or compatibility. The existing mixed
microprofile is only a diagnostic and does not isolate the full HTTP hot path.
No new architecture or performance fix is claimed here.

The full moderate-load reference, native equivalent-mode migration comparison,
per-flag CPU/resource profiles, calibrated numeric capture CPU/allocation ceilings
and CPU-bound/GIL-holding callback profiles remain open. Older November 30 short
runs remain historical diagnostics and do not close these gates. No assertion of
zero application impact, universal self-healing, or release readiness is made.
