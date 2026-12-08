# Universal logger implementation evidence

Status: implementation in progress, not approved for release. The user retained
the 5% metadata throughput-loss gate on 2026-11-30. No relaxation of that gate,
publication, or production-readiness claim is authorized by this report.

Update 2026-12-02: the [flag certification assessment](../validation/flag-verification/README.md)
now records all 666 contract cells, 18 installed-package environments and real
Windows/Linux protocol checks. The [full HTTP reference](../benchmarks/2026-12-02-certification.md)
completed 9 million requests and failed the metadata throughput gate. The
earlier measurements below remain historical evidence, not the latest verdict.

## Implemented behavior

- Native Django retains its middleware path, model, migrations, signal payloads,
  synchronous callbacks, and defaults. Verified fixes cover hyphenated tracing
  headers, disabled tracing callbacks, nested correlation-context restoration,
  masking overhead, and configuration diagnostics.
- Django queue-byte accounting and confirmed-exit recovery are opt-in, defaulting
  to `None` and `False`. Status access checks process identity before acquiring a
  potentially inherited lock. Native body limits still apply after Django reads
  the request body; this limitation is documented.
- The separate `packages/api-logger` project discovers actual Flask, FastAPI,
  Starlette, and initialized Django handlers at setup. Unknown callables need an
  explicit ASGI/WSGI protocol. Conflicting overrides and unsupported new options
  fail setup. Django continues using its native settings and middleware.
- Adapters preserve application bytes, repeated headers, exceptions, cancellation,
  streaming, WSGI input methods, and recognized optimized transfers. Canonical
  route templates come only from setup-verified metadata.
- Optional payload capture is bounded, masked, and expired without waiting for
  further request IO. Header/query retention shares capture limits. Invalid or
  incomplete JSON never emits a raw prefix. Nonblocking permits cover optional
  parsing, masking, and encoding.
- Count and byte reservations include in-flight delivery. Sink failures drop and
  count events without replay; future events can probe after backoff. Confirmed
  worker/coordinator exits have bounded recovery. Live hung callbacks are never
  replaced or claimed terminated.
- HTTP event admission occurs at observable completion. Later application errors
  increment a neutral diagnostic and propagate unchanged.
- Inventories enumerate all 50 implemented native setting names and all universal
  configuration fields. Inventory parity is not exhaustive behavioral coverage of
  every possible value, callback, or combination.

## Retained performance changes

- Disabled integrations return the original app where binding is possible.
- Metadata uses the standard-library C JSON encoder; optional payload encoding
  remains incremental and bounded. No new runtime dependency was added.
- Worker wakeups coalesce: a 5ms idle poll, batch wakeup at 32 queued events (or
  the smaller count cap), immediate recovery-probe wakeup, and immediate shutdown
  wakeup. This is not a hard scheduling or delivery-latency guarantee.
- Delivery reconciliation and claiming the next event share one critical
  section. Failure drops queued events before another sink attempt.
- ASGI avoids response-header inspection and receive wrapping when their features
  are off, and preserves reusable scope/header objects.
- Correlation skips absent-header searches; validation regexes compile once.
  Empty policies reuse their immutable decision.

## Experiments excluded from the package

Ignored `build/` prototypes explored native JSON serialization, deferred metadata
formatting, larger batches, fused admission, and Cython compilation. Several
reduced overhead, but none demonstrated the 5% gate with complete flag/protocol
semantics. Lower-bound prototypes omitted behavior and are not acceptance results.
Development tools were installed only in `.venv`; the package does not require them.

Earlier server benchmark CPU/RSS observations could describe the Windows virtual
environment launcher rather than its server child. Those historical CPU/RSS
figures are invalid. The harness now reads these metrics inside the server and
records source hash, dependency versions, and healthy delivery accounting.

## Validation

Native tests passed 340 tests per Windows combination:

| Python | Django | DRF |
| --- | --- | --- |
| 3.10 | 4.2 | 3.16 |
| 3.11 | 4.2 | 3.16 |
| 3.12 | 5.2 | 3.16 |
| 3.13 | 6.0 | 3.17 |
| 3.13 | 6.1 | 3.18 |

Universal tests passed 69 tests against both minimum and current framework
dependencies, including real Uvicorn and Waitress servers. The framework-free
Python 3.10 environment passed 55 tests. One actual-fork test is skipped on Windows.
Linux CI is configured but has not run in this workspace.

The matrix caught a Python 3.11-only datetime alias introduced by inherited lint
configuration; package lint now targets Python 3.10. Recovery tests also distinguish
worker replacement from the sink retry deadline.

The explicit standard-library `PythonLoggerSink` also has a regression test for
JSON reuse and preserving logger configuration. It does not change the default sink.

The [machine-readable validation summary](universal-validation.json) records the
matrix, versions, coverage, performance snapshot, and built artifact hashes.

- Native statement coverage: 90.77%, versus the isolated unchanged baseline's
  90.47%. Universal statement coverage: 89.82%. Neither means 100% coverage of
  modified files or all flag combinations.
- Both distributions built wheels and source archives; all four passed Twine
  checks. Namespace boundaries and source-archive flag manifests were verified.
- A fresh core wheel, installed without frameworks and exercised outside the
  repository, passed 55 tests. A standalone Django wheel without the universal
  package passed signal delivery, masking, response preservation, and fallback
  import checks. `python -m build` also built each wheel from its source archive.
- Sphinx HTML built with warnings treated as errors. Scoped Ruff checks passed.
- The externally time-limited [overload run](universal-memory-stress-redesign.json)
  attempted 60001 events against a blocked sink. It retained 32, counted 59969
  drops, held six threads throughout, and kept RSS around 23.6 MB. Capture
  reservations returned to zero; bounded shutdown took 12.4ms. This establishes
  that fixture's plateau, not an exact process-memory bound for every payload.

## Performance result: gate failed

The [five-run snapshot](universal-server-redesign.json) used 100000 measured
requests per mode per run, plus 1000 warmup requests, eight client connections,
CPython 3.13, Uvicorn 0.55, and a tiny JSON endpoint. Healthy delivery accounting
passed in every run; there were no HTTP errors or dropped events.

| Mode | Median requests/sec | Median per-run p95 | Median per-run p99 |
| --- | ---: | ---: | ---: |
| Uninstrumented | 10990 | 885.3us | 1004.3us |
| Disabled | 10457 | 952.5us | 1088.8us |
| Metadata | 7292 | 1323.8us | 1479.2us |
| Response capture | 5747 | 1632.7us | 1780.8us |

Metadata throughput loss is **33.65%**, above the retained 5% gate. Its latency
budgets also fail. This fixed snapshot predates the additive `PythonLoggerSink`
export and test; it is not a claim that a later source hash passed acceptance.

Disabled mode returns the original function, and diagnostic profiles show nearly
identical request call counts to baseline. Its observed 4.85% throughput gap
requires further calibration rather than a claimed 2% pass. The host has hybrid
Intel cores. Subsequent pilots pinned server/client to distinct cores, fixed the
server hash seed, and alternated order; native/default-path prototypes still did
not establish 5%. The harness now exposes those controls. Short pilots do not
replace five paired 100000-request acceptance runs.

Intermediate raw reports and unsuccessful prototypes remain under ignored
`build/` for local investigation. They are not shipped or used as release evidence.

## Open acceptance gates

The subsequent [Django, Flask, and FastAPI benchmark report](../benchmarks/2026-11-30-framework-analysis.md)
adds real framework, SQLite, moderate-load, and output-failure measurements for
the source hash recorded there. It confirms material overhead and leaves the
5% gate open. Its 10,000-request repeats and variable Windows WSGI timings do not
replace the required acceptance series below.

1. Metadata throughput loss must remain at most 5%, with the original latency and
   event-loop-lag budgets. Development pilots remain above this threshold.
2. Complete the reference workload suite: representative endpoints, moderate load,
   saturation, capture CPU/allocation envelopes, and equivalent native Django HTTP
   comparisons. Masking microbenchmarks do not establish whole-request compatibility.
3. Execute Linux/fork lifecycle checks and remote CI. Windows simulations do not
   establish actual operating-system fork behavior.
4. Modified-file coverage has not reached the engineering skill's 100% target.
   Passing tests and inventories do not waive that requirement.
5. Verify public distribution name/ownership. The `api-logger` PyPI name belongs to
   an unrelated project; the local name is a placeholder. Universal release
   automation builds artifacts only and does not publish them.

The implementation must not be marked complete while these gates remain open.
