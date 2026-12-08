# Flag certification assessment - 2026-12-02

**Historical source-bound assessment.** December 3 runtime changes are undergoing
fresh certification. The results below apply to the source hashes in the linked
summary and must not be treated as certification of later edits.

The December 8 checkpoint records the resumed FastAPI measurements, original source files, and the scope of the earlier flag and coverage results. [December 8 checkpoint](../../benchmarks/2026-12-08-frozen-reference.md)

The successor completed all 666 functional cells with individually tested rejection for every unsupported setting and applicable protocol. Its source-specific results include the 434 dedicated rejection methods, installed environments and separate performance status. [December 8 functional certification](2026-12-08/README.md)

The December 8 metadata redesign and queue recovery fixes completed 20,184 passing test executions across 18 installed environments. All 666 flag cells passed, and six Windows fork skips have matching Linux passes. The real HTTP pilot still exceeded the 5% saturation gate. [Adopted-source functional certification](2026-12-08-1c2966ce/README.md), [metadata throughput measurements](../../benchmarks/2026-12-08-metadata-redesign.md)

**Flag behavior and framework support pass the enumerated contract matrix.
Full release certification does not pass: performance remains a blocker.**

This assessment supersedes the incomplete November 30 snapshot. It does not
waive the retained 5% metadata throughput-loss gate or claim exhaustive coverage
of arbitrary inputs, callbacks, deployments, or every possible flag combination.

## Contract results

| Outcome | Framework/configuration cells |
| --- | ---: |
| `behavior_verified` | 302 |
| `unsupported_verified` | 364 |
| `unverified` | 0 |
| `failed` | 0 |
| Total | 666 |

The inventory contains 50 native settings, 41 universal options, 126 nested or
enumerated entries, and five integration contracts (the `instrument` entry point
and its four arguments). Every contract has an outcome on all three frameworks.
Supported entries require behavioral, default, invalid/boundary, lifetime and
application-invariant evidence on the applicable protocol or service boundary.
Nested keys and enum members have their own evidence. Unsupported nested keys
inherit the tested rejection of their parent option; 364 cells are not 364
independent rejection tests.

Native `DRF_API_LOGGER_*` and `DRF_LOGGER_*` settings retain Django behavior.
Flask and FastAPI use the universal preview's `LoggerConfig`. Native keys passed
to that constructor are rejected. An explicit universal configuration passed to
the native Django integration is rejected. Arbitrary unrelated Flask `app.config`
keys are not inputs to this logger. Rejection means unsupported, not feature parity.

See the [matrix CSV](matrix.csv), [machine-readable assessment](summary.json),
[protocol evidence](protocols-linux.json), and
[Windows protocol evidence](protocols-windows.json). The complete exact test-ID
join is generated at `build/flag-matrix/matrix.json`; individual execution reports
are under `build/flag-results` and `build/flag-results-linux`. These large local
artifacts are ignored by Git. Checked-in summaries contain source, harness and
contract hashes and artifact checksums. CI uploads full reports when executed;
no remote CI run is claimed here.

## Installed-package and protocol evidence

All nine environments passed on both Windows and Linux (Ubuntu 24.04 under
WSL2). Runtime imports were checked against installed artifacts, and their Python
file fingerprints matched the checkout. Linux execution is real local evidence,
not an inference from the configured CI matrix.

| Environment, on each OS | Tests per environment |
| --- | ---: |
| Python 3.10 / Django 4.2 / DRF 3.16 | 1453 |
| Python 3.11 / Django 4.2 / DRF 3.16 | 1453 |
| Python 3.12 / Django 5.2 / DRF 3.16 | 1453 |
| Python 3.13 / Django 6.0 / DRF 3.17 | 1453 |
| Python 3.13 / Django 6.1 / DRF 3.18 | 1453 |
| Universal minimum dependencies | 876 |
| Universal current dependencies | 876 |
| Framework-free universal core | 55 |
| Native installation without universal core | 4 |

The Windows universal and core suites each have one explicitly named POSIX fork
skip. The corresponding three Linux cases passed; no required case was silently
skipped. Exact Python patch and dependency versions are in the summary. The Linux
3.12 functional environments used system Python 3.12.3; Windows used 3.12.16.
The performance reference used Python 3.13.18. Framework-free checks verify the
absence of framework dependencies. Standalone native checks verify core absence,
a real masked DRF response, tracing/policy compatibility and package assets.

In total these environments executed 18,152 tests: 18,149 passed and the three
named Windows fork cases skipped, with their Linux counterparts passing.

Real socket servers passed Django WSGI and ASGI, Flask WSGI and FastAPI ASGI on
both platforms, plus a shared-listener two-worker fork scenario on Linux. Checks
include file transfer, SSE, disconnects, unchanged response bytes, application
errors, 404/405, masking, response-completion logging, later FastAPI background
errors and orderly process shutdown. Linux fork workers both served requests,
flushed and exited. These scenarios do not certify every production server.

Both native and universal wheels and source distributions built and passed
`twine check`. Nothing was published.

## Interactions, recovery and privacy

The frozen interaction manifest contains 386 request cases: 256 native WSGI/ASGI
cases and 65 universal configurations per framework. Native coverage uses 64
binary configurations plus 64 configurations that permit logging, on each
protocol, covering selected value pairs across all 50 settings. Universal
coverage checks every permitted selected pair across 41 options; its documented
correlation prerequisite excludes an invalid pair. Another 96 real second-database
cases exercise high-risk storage/signal/policy/handler combinations. Pair coverage
is finite and is not an assertion about all higher-order combinations.

Universal master-disabled tests exercise every option on both frameworks while
forbidding request-state creation, correlation, policy evaluation, enqueueing and
worker startup. Native exporter failures preserve application responses and
exception identity. Actual exports verify metric names, labels, histograms,
security and profiling behavior. Privacy checks cover default credentials and
configured exclusions; test fixtures contain synthetic data only.

The current Linux fault runs preserve HTTP responses through slow/failed output,
worker exit, blocked delivery and database failure. Future delivery recovers;
failed events are counted and not replayed. A stalled live worker is not duplicated.
The 60,000-request blocked-output stress stayed at 32 pending events, stable RSS
and three threads, released capture reservations and returned from close in
about 10 ms. This short controlled stress is not a long-duration production soak.
See the [performance and fault assessment](../../benchmarks/2026-12-02-certification.md)
for raw artifacts and measured limitations.

Compatibility limitations remain intentional: native callbacks run synchronously;
the legacy database queue is unbounded by default; its byte limit and recovery
are opt-in. Native body limits apply after framework buffering. A permanently
blocked callback cannot safely be killed by a Python thread, and a dead process
requires an external supervisor. Those properties are not advertised as universal
self-healing or zero application impact.

## Defects and test corrections

Two native runtime defects were fixed earlier in this certification work:

- A valid response status now takes precedence over pre-response `unknown`
  metadata in status-class policies. Both correlation modes and both protocols
  verify that the selected policy suppresses database and signal outputs.
- Explicit `DRF_API_LOGGER_TRACING_FUNC=None` now behaves like the omitted default
  when tracing is enabled. Header and configured callable precedence remain
  covered; invalid nonempty import paths retain their existing startup failure.

Existing valid APIs, defaults, migrations, callback timing and event formats are
preserved. Invalid legacy values are characterized instead of silently acquiring
universal semantics. For example, system checks reject non-boolean flags, while
bypassing those checks can still expose legacy truthiness.

Test corrections isolate missing optional dependencies, avoid equal-timestamp
ordering assumptions and prevent a startup database worker's unrelated exports
from contaminating request-only metric snapshots. A regression reproduced the
last interference before isolation. Dedicated worker metric tests remain enabled.
Deterministic recovery tests also verify restart limits, expiration, live-worker
ownership and inherited exit hooks without adding sleeps to the application.

## Performance and acceptance

The current reference completed **90 runs and 9,000,000 measured HTTP requests**:
five paired repetitions of 100,000 requests per scenario, with warmup, persistent
connections and separately pinned client/server CPUs. There were no request
errors or incomplete healthy deliveries. This does not make the overhead acceptable.

| Universal metadata workload | Mean throughput loss | 95% paired interval | 5% gate |
| --- | ---: | ---: | --- |
| Flask, tiny | 35.30% | 32.67-37.92% | Failed |
| Flask, 1 KiB JSON | 27.89% | 24.96-30.82% | Failed |
| FastAPI, tiny | 24.04% | 23.37-24.72% | Failed |
| FastAPI, 1 KiB JSON | 20.16% | 18.36-21.96% | Failed |

FastAPI metadata also fails the defined latency and event-loop-lag budgets.
Overall disabled-mode acceptance is inconclusive on each framework, even though
FastAPI's disabled throughput interval passes. Native enabled-versus-disabled
logging cost is not an equivalent-settings migration comparison.

The native middleware, policy, application setup, worker, logging context,
metric settings and utility files, plus all verification modules, have 100%
statement coverage in the current native coverage run. The summary records the
complete coverage result: 95.85% for all native and verification code, and 91.91%
for the separate Windows universal run. Coverage does not establish performance,
branch or contract completeness. The universal implementation's 100%
modified-file coverage target is not met by that run.

The remaining release gates are explicit:

- Redesign and remeasure universal metadata until the unchanged throughput,
  latency and event-loop budgets pass.
- Resolve inconclusive disabled-mode timing on a stable reference.
- Complete the five-by-100,000 moderate-load reference and native equivalent-mode
  migration comparison; older short diagnostics do not satisfy these gates.
- Calibrate and freeze numerical capture CPU/allocation ceilings, then measure
  all required payload envelopes and per-flag cost profiles.
- Complete the broader implementation's modified-file coverage assessment and
  CPU-bound/GIL-holding arbitrary callback resource profiles.

`report_flags.py --require-platforms` succeeds for the functional/platform matrix.
Its attached performance result is `failed`; `release_accepted` remains false.
The flag CLI is not a complete release-approval command. Its generic separate
acceptance-report reminder is resolved by this assessment for interactions,
standalone installation and protocols, not for the open performance gates.
