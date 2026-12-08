# Universal API Logger: adversarial implementation-plan review

Date: 2026-11-30
Scope: implementation plan, existing flag contracts, performance risks, automatic discovery, recovery, and backward compatibility.
Status: historical pre-implementation review. Code changes now exist; see [implementation evidence and open gates](2026-11-30-universal-implementation-evidence.md). Statements below about unchanged runtime describe the review baseline, not the current checkout.

## Verdict

The initial plan was not ready to implement safely. It under-specified memory limits, configuration lifetimes, callback contracts, shutdown, optimized response handling, and performance acceptance. It also conflated preserving Django behavior with making all configurations cheap and memory-bounded. Those are different guarantees.

The revised plan incorporates the confirmed decisions and below safeguards. Runtime correctness, per-flag coverage, and performance remain implementation gates, not established results. A passing baseline is useful evidence, not proof that every flag or combination works.

## Confirmed decisions and additional requirements

1. Preserve documented Django flags. Other frameworks expose only their supported capabilities and reject unsupported options.
2. Bound new-package memory; drop and count logs under pressure rather than block requests or promise durable delivery.
3. Fix verified existing defects in separate tested changes before shared-core extraction.
4. Add an opt-in Django queue byte cap while retaining the existing unbounded default.
5. Emit new HTTP events at observable response completion; release capture state immediately and report later background errors separately.
6. Recover future delivery after logger-owned failures; count losses without replaying failed events.
7. Detect Flask/FastAPI/Django from the actual app once at startup. DRF is classified within Django, not inferred from installed packages.
8. Remain backward compatible: existing installations and configuration work without adopting the new entry point. Discovery and recovery cannot silently change legacy defaults or contracts.
9. Fresh grill-me round: the first universal release uses declarative policy rules only. Preserve existing Django policy callbacks; retain custom output callbacks in the bounded worker.

These decisions resolve the grilling rounds. Remaining algorithmic details are specified as engineering contracts and checked by tests. No implementation/publication approval is implied by this review.

## Findings and disposition

| ID | Priority | Finding in initial plan | Evidence / consequence | Required correction |
| --- | --- | --- | --- | --- |
| R1 | P1 | Count-only queue limit is an inadequate memory policy | 1024 events x 131072 bytes = 128 MiB serialized payload per runtime; eight workers permit 1 GiB before other memory | Add byte admission and aggregate capture reservations; account for in-flight events; initial new-package byte budgets 8 MiB each |
| R2 | P1 | Background delivery was treated too much like background processing | Parse/mask/encode still run synchronously; default sinks risk encode/decode/encode | Queue canonical encoded output; default sinks reuse it; decode only for explicit object callbacks; measure request CPU and event-loop lag |
| R3 | P1 | One immutable config cannot preserve all legacy flag lifetimes | Settings are read at import, middleware init, worker init, URL import, first recorder construction, and per request | Keep legacy boundary lifetimes; inventory all settings and add manifest-driven behavioral tests |
| R4 | P1 | Policy callback arguments were misstated | `policy.py:201-206` calls `policy_func(context_dict)`; other callbacks take different objects | Specify policy, correlation, security, DB handler, and signal contracts individually |
| R5 | P1 | Existing body limits were implicitly treated as memory limits | `_get_request_data` reads request.body before limit; security sampling does the same | Document/reproduce limitation; treat optimization as a separate tested change; do not claim bounded legacy body buffering |
| R6 | P1 | Strict universal limits conflict with valid Django unlimited capture | New finite config rejects -1; legacy decoders support unlimited and selected non-JSON types | Do not force all Django settings through new LoggerConfig; share pure helpers and retain native decoding |
| R7 | P1 | Generic WSGI response wrapping can disable optimized file delivery | Servers identify `wsgi.file_wrapper` objects; metadata-only wrapping can hide identity | Return recognized file wrapper unchanged; completion unavailable without server hook; verify real servers |
| R8 | P1 | ASGI response completion omitted optimized transfer extensions | pathsend/zerocopysend can bypass ordinary final-body logic | Preserve messages, recognize supported terminal semantics, and never read files to recover log bodies |
| R9 | P1 | Per-process worker cleanup conflicts with per-loop ASGI lifespan | One loop shutdown can close a runtime still owned by another | Explicit application/runtime ownership and owner tokens; multi-app/loop shutdown tests |
| R10 | P1 | Flush timeout appeared to guarantee callback termination | Python cannot safely kill an arbitrary blocked thread | Bound waiting only, mark incomplete shutdown, no replacement for a live stuck worker |
| R11 | P1 | Performance budgets were deferred until late validation | Could approve a migration without defining acceptable latency, allocations, or throughput | Establish fixed workloads and candidate gates before implementation; record baseline noise and paired results |
| R12 | P2 | One final event waited for application background work | A slow/hung task could retain payloads and delay logs after response completion | Confirmed immediate HTTP completion event and separate metadata-only post-response error diagnostic |
| R13 | P2 | Flags and precedence were only partially listed | Missing matching semantics, correlation controls, policy attachment, structure limits, and disabled-work behavior | Add normative new config table and explicit dependency/precedence rules |
| R14 | P2 | Core publication preceded complete release preparation | Initial Change 6 published before Change 7 release/docs/artifact gates | Develop against local artifacts; complete release gates; release core; then release dependent Django version |
| R15 | P1 | Broad self-healing could mask application defects or multiply workers | Stuck callbacks, process death, and invalid config are not equivalent to a recoverable sink error | Recover logger-owned faults only, with visible state, no request replay, bounded backoff, and restart limits |
| R16 | P1 | Naive framework discovery could select the wrong adapter or double-log | FastAPI subclasses Starlette; DRF is inside Django; a process may install all frameworks | Detect actual types once, validate existing Django native integration, reject ambiguity, enforce idempotence |
| R17 | P1 | Query capture lacked a pre-parse resource ceiling | Final event limits do not prevent query pair/string allocations | Add raw-query byte and field limits before parsing; omit on overflow |
| R18 | P1 | Worker replacement lacked a live recovery owner | An exited worker cannot restart itself; dropping every event can prevent half-open recovery | Define one process-local coordinator, bounded liveness/deadline checks, and atomic fresh-event probe admission |
| R19 | P1 | Stalled streams could retain raw capture indefinitely | No further receive/send/completion means no release trigger | Add age and active-buffer count limits with coordinator expiry independent of recovery |
| R20 | P1 | Parsing concurrency was required but unspecified | Concurrent WSGI finalizations can allocate decoded trees before queue admission | Add nonblocking processing permits and conservative encoded-event admission tickets; measure expansion |
| R21 | P1 | Recovery/close/permit races lacked atomic ownership | A scheduled replacement could start after final-owner close; stale results could reopen state | Runtime generation, short state lock, ownership tokens, and deterministic interleaving tests |
| R22 | P2 | Coordinator failure had no recovery boundary | Recovery infrastructure itself could die or retire during registration | Isolate operation/loop faults; live-worker bounded supervision; atomic owner generations; expose degraded state for compound failures |
| R23 | P2 | Conflicting explicit protocols were not specified | Flask+asgi or FastAPI+wsgi could be ignored or miswrapped | Reject conflicts at setup; test all recognized framework/protocol pairs |
| R24 | P2 | sink=None selected no defined output | One-call examples had nondeterministic output semantics | Universal default is worker-side JSON stdout, one object/newline, no root-logger mutation |
| R25 | P1 | New synchronous policy callback could stall the API | Delivery-worker isolation does not protect request-path callbacks | User confirmed removing new universal callback API from v1; legacy callbacks remain compatible |
| R26 | P1 | Plain Starlette route templates were assumed available | scope route is not guaranteed; resolved mount prefixes can contain user data | Supported route object or unambiguous setup map only; null on ambiguity; no raw mount reconstruction |
| R27 | P2 | WSGI readinto could bypass observation | Werkzeug can prefer readinto over read | Explicit transparent readinto handling and real Flask/mixed-read tests |
| R28 | P2 | Every post-response exception was labeled background failure | Error middleware can send 500 then re-raise original endpoint failure | Neutral post_response_application_error diagnostic unless origin is proven |

All corrections above are specifications in the revised plan. None is a claim that the underlying runtime issue has already been fixed.

R19-R28 came from a second independent verification using fresh-context reviewers under the newly installed grill-me/grilling skill. Existing user decisions were retained; only the new universal policy-callback tradeoff needed another decision. The underlying package is still unchanged, so the earlier baseline test result is reused rather than presented as a new run.

## Existing flag issues and coverage gaps

The companion inventory enumerates 47 implemented prefixed setting names, nested policy/security controls, and external Django dependencies. An additional documented setting, `DRF_API_LOGGER_SECURITY_MODE`, is not read; current code always returns detect. The docs support detect only, so this is a validation/documentation gap, not evidence that blocking mode was promised. Actor-tracking `strategy` likewise appears in defaults without controlling the implementation.

Observed precedence requires explicit contracts: empty metrics groups restore default groups; the API enable flag is independent of groups; the security group membership expression always includes security; exporter none stops recording but does not necessarily stop instrumentation. A string value `"False"` is truthy in current metrics getters. Unsupported types are not a reason to silently break supported existing configurations.

Eight setting names have no literal reference in the current test files: duration buckets, byte buckets, maximum label length, Prometheus namespace, endpoint path, actor tracking, security context getter, and security window. The two correlation-header settings occur only in test settings. Conversely, a literal reference in tests is not proof of behavioral coverage.

The implementation must test each flag's default, valid changes, invalid values, evaluation lifetime, dependencies, output, and forbidden work. Use pairwise combinations plus explicit high-risk multi-flag scenarios. Exhaustively combining arbitrary user callbacks and all values is not a meaningful guarantee.

## Verification performed during this review

Executed:

```powershell
.\.venv\Scripts\python.exe -m django test tests --settings=tests.test_settings --verbosity=1
```

Result: 324 tests passed in 7.045 seconds. Environment: Python 3.13.0, Django 6.0.6, DRF 3.17.1. This is one local environment, not the full compatibility matrix. Expected fixture diagnostics appeared for listener failure and excluded/not-found paths.

A read-only isolated `WSGIRequest` probe used a counting input stream and synthetic JSON. No real credentials or network service were involved:

| Probe | Configured limit | Input bytes | Input bytes actually read | Result |
| --- | --- | --- | --- | --- |
| Legacy request capture | 1024 | 1048588 | 1048588 | Truncation marker after full read |
| Legacy security request sample | 1024 | 1048588 | 1048588 | 1024-byte sample after full read |

This confirms a buffering limitation. It is not an RSS measurement or throughput benchmark. Existing memory limits from Django/server settings can still constrain accepted requests; this logger limit itself does not prevent the read.

Other isolated settings probes confirmed the metrics/security behaviors described above. No production load test, application rewrite, package publication, or implementation test for the proposed core has occurred.

## Performance acceptance contract

The guarantee is no measured migration regression in supported equivalent modes, explicit budgets for new integrations, and bounded logger-owned buffering under specified configurations. Zero overhead, fast arbitrary callbacks, and recovery from every crash cannot be promised.

### Reference runs

- Establish a dedicated reference environment in Change 0 and record hardware, OS, Python, framework/server versions, worker count, payload fixture hash, configuration, and offered load.
- Compare unchanged Django against the candidate with identical flags and representative DB/signal handlers. Compare new wrappers against the identical application with instrumentation absent.
- Include a tiny JSON endpoint and a representative application workload, not only an artificial delayed endpoint that hides overhead. Run metadata-only and capture modes separately.
- Use warmup, five paired baseline/candidate runs, and at least 100000 completed requests per latency scenario. Include both moderate offered load and near-baseline-saturation runs. Record errors/timeouts and loss counters, not just successful requests.
- Calculate the p95/p99 of each run before comparing paired changes. Record spread/confidence intervals. If measurement noise cannot resolve a threshold, improve the harness or increase repetitions; do not claim a pass.
- Test Linux and Windows lifecycle behavior separately. Real-server tests verify file transfer, streaming, client disconnect, forked workers where available, and graceful shutdown.

### Initial candidate thresholds

These are engineering targets for the reference harness, not measured promises. Lock them after baseline/noise calibration and before implementing the runtime changes. A threshold change needs a documented reason and review; do not raise it merely because an implementation is slower.

| Mode | Required operation invariants | Candidate timing/throughput gate |
| --- | --- | --- |
| Disabled / no-event fast path without context | No body access, event allocations, RNG/IDs, policy callbacks, serialization, queue, worker start, or recovery | p95 delta <= max(10 microseconds, 1% baseline); p99 delta <= max(25 microseconds, 2% baseline); sustained throughput loss <=2% |
| New metadata-only | No body parsing/copying, no logger SQL, no default encode/decode/encode, one final HTTP event | p95 delta <= max(100 microseconds, 5% baseline); p99 delta <= max(250 microseconds, 5% baseline); throughput loss <=5% |
| Django extraction with identical settings | Same outputs/callback semantics; no added database work; no new default worker/sink | p95 delta <= max(50 microseconds, 3% baseline); p99 delta <= max(100 microseconds, 3% baseline); throughput loss <=3% |
| JSON capture | 1 KiB, near-limit, over-limit, many-key, nested, malformed, and chunked fixtures; configured byte/structure ceilings | Per-event logger CPU and peak allocation must be measured against the fixed payload-size envelope; reject any unbounded growth or repeated default serialization; capture budget fixed separately from metadata-only target |
| Slow/failing sink and recovery | No request sleep/I/O; bounded count/byte/capture reservations; no retry backlog or thread growth; visible drops | Request latency remains within the applicable no-sink-I/O budget; default metadata mode event-loop p99 lag increase <=250 microseconds |

Capture-mode numerical CPU/allocation thresholds require the baseline fixture pilot because parser expansion and target hardware are unknown. They are a mandatory Change 0 deliverable and cannot be deferred until cutover. No claim that these thresholds are met is made here.

Use per-operation instrumentation as well as end-to-end timing. Releasing the final response before doing CPU work can hide overhead from client latency while still harming the event loop and throughput. Measure logger CPU, event-loop lag, shutdown time, and cold-start cost independently.

### Memory and overload

- Queue admission enforces both event count and encoded byte budgets, including the worker-held event. Initial new-package byte target is 8 MiB per runtime.
- Query byte/field checks occur before parsing; header observation and correlation lookup stop at fixed limits. Huge/repeated query fixtures must not allocate an unbounded pair list.
- Active raw capture has a separate aggregate 8 MiB reservation budget; per-request defaults remain 32/64 KiB. Add 128 active buffer slots and a five-second scheduled age limit from first retained byte per direction. Suppress capture when reservation fails, rather than blocking. Test streams that make no further calls after capturing a prefix, including with recovery disabled.
- Encoded-byte accounting is not exact heap/RSS accounting. Bound per-event nodes/depth/metadata and use two nonblocking optional-processing permits per runtime; reserve a max-event encoded-byte/count ticket before encoding and shrink to actual size. Measure decoded/encoded overlap and amplification, including many-node JSON and simultaneous WSGI finalization. Shared runtimes must not double-count or release another runtime's reservations.
- Block a sink in a time-bounded child-process scenario and maintain sustained traffic long enough to fill all budgets. After stabilization, counters never exceed budgets; worker/thread count stays bounded; RSS has no sustained positive growth trend beyond measured allocator noise. Record both peak and steady-state RSS.
- Repeat with multiple applications/workers, high concurrency, long-lived streams, and many small JSON fields. Account for runtime count explicitly.
- For Django, the opt-in cap must demonstrate a plateau for logger queue storage. The unchanged default remains unbounded and must be reported as such. Existing full request-body reads and synchronous callbacks remain separately documented unless separately fixed.

## Automatic discovery and recovery acceptance tests

- Co-install Flask/FastAPI/Django/DRF, then verify selection is based on the passed app. Test FastAPI before Starlette, subclasses, mixed Django routes, unknown decorated callables, explicit protocol, repeated instrumentation, and conflicting configuration.
- Disabled initialization must not create workers. Requests and recovery cycles must not repeat discovery/import scans.
- Existing native Django logging must return the original initialized handler after validation, produce no duplicate events, and require no new call from existing users. Missing native configuration fails clearly rather than mutating an initialized app.
- Intermittent sink error: one failed event is counted without replay; future eligible event succeeds after bounded backoff; health changes only after actual success.
- Permanent sink error: bounded open/half-open attempts with jitter, no hot loop, no unbounded buffering, no silent fallback to an unmasked sink.
- Worker exits: at most one replacement, bounded restart rate, retained counters, correct reservation release, no duplicate event attempts. Exhausted budget remains visible during cooldown.
- Runtime coordinator: at most one per process when recovery or capture-expiry owners exist; no sink I/O or busy loop; confirmed-exit detection and half-open deadlines work without status polling or request-thread recovery. Recovery disabled permits capture-only deadlines but no sink probes or delivery-worker restart. Test permit release/expiry, idle traffic, coordinator fault, atomic final-owner/new-owner races, and stale generations after close.
- Test request/response capture expiration without completing the HTTP request, and prove it does not fabricate completion, drain the app stream, or interrupt application work. Timers rely on responsive process scheduling; compound infrastructure failure is reported rather than hidden behind a real-time cleanup promise.
- Verify plain Starlette ambiguous endpoints, configured dynamic mount templates, unknown 404/405 routes, both one-shot header levels, real Flask readinto, and endpoint errors re-raised after a completed 500 response.
- Worker hangs: no replacement while alive, bounded queue and shutdown wait, incomplete status, no claim that the thread was killed.
- Close during recovery, fork during lock ownership, multiple lifespan owners, and all-off flags must preserve ownership/accounting. Close disables future recovery permanently for that runtime.
- Application exceptions/cancellation propagate unchanged. Process death loses in-memory events; the library does not claim to restart the process or machine.

## Backward-compatibility gate

Run an unchanged representative legacy application against the previous distribution and the candidate. Validate package install/imports, middleware path, every supported settings contract, signal/DB payload types and optional fields, custom handlers, timezone/URL semantics, app lifecycle, database alias/migrations, admin, SQL profiling, metrics/security behavior, and response bytes/exceptions.

The new entry point, stricter new-package validation, bounded new defaults, event schema, timing boundaries, and recovery behavior must not leak into the legacy configuration path. New legacy hardening flags default off. Public artifact ownership and dependency release order are checked from clean environments outside the repository.

## References

- [Complete settings inventory and proposed test manifest](2026-11-30-universal-api-logger-flag-contracts.md).
- [Revised implementation plan](2026-11-30-universal-api-logger-implementation.md).
- [PEP 3333](https://peps.python.org/pep-3333/): iterable/file-wrapper behavior and server optimizations.
- [ASGI extensions](https://asgi.readthedocs.io/en/latest/extensions.html): optimized transfer messages.
- [ASGI lifespan](https://asgi.readthedocs.io/en/stable/specs/lifespan.html): lifecycle per event loop.
- [Starlette background tasks](https://starlette.dev/background/): tasks run after response delivery by the application.
