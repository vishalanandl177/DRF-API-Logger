# Universal API Logger: implementation and code-change plan

Date: 2026-11-30
Status: implementation started after user authorization. The historical plan below is retained; see [implementation evidence and open gates](2026-11-30-universal-implementation-evidence.md) for actual code and validation status. Do not treat this plan as proof that every release gate passed.
Repository baseline: local DRF API Logger 1.4.1 source, inspected on the date above.

Review artifacts: [findings and evidence](2026-11-30-universal-api-logger-review.md) and [complete flag inventory and validation contract](2026-11-30-universal-api-logger-flag-contracts.md). The review exposed design gaps and existing runtime limitations; passing the existing tests does not establish universal compatibility or performance.

Confirmed decisions: preserve documented Django flags with explicit framework support; reject unsupported new-framework options; bound new-package memory and drop/count on overload; fix verified legacy defects in separate tested changes first; add an opt-in Django queue byte cap without changing its existing default; emit new HTTP events at response completion and report later background errors separately. Implementation details and candidate performance targets below remain design specifications to validate, not measured results.

Additional user requirements: automatically detect Flask, FastAPI, and Django/DRF; recover automatically from recoverable logger-owned failures; remain backward compatible. The user confirmed that recovery restores future delivery, counts losses, and does not replay failed events. Self-healing never means retrying user requests, hiding application failures, mutating configuration, or promising recovery after process/machine termination.

Fresh-context verification using the installed `grill-me`/`grilling` skills found additional contract gaps. The user confirmed that v1 universal policy uses declarative rules only; arbitrary request-path policy callbacks are excluded from the new API. Existing Django policy callbacks remain supported unchanged, and custom output callbacks remain worker-side. See review findings R19-R28 for the additional engineering corrections.

## 1. Outcome and scope

Make request/response logging usable in Django/DRF, FastAPI/Starlette, Flask, and other conforming Python ASGI/WSGI HTTP applications. New users should need one installation and one integration call. Existing Django applications retain their installation, settings, middleware import path, signals, database records, migrations, and admin.

Public setup is `app = instrument(app)` for recognized application types, with automatic adapter selection. Django retains its required native app/middleware configuration and migrations for database storage; discovery validates that setup rather than modifying a running app. No existing Django user is required to adopt the new entry point.

The first release provides common HTTP metadata, request correlation, filtering, sampling, optional bounded JSON body capture, masking, structured output, and a custom output interface. Framework adapters add route templates and framework context.

Keep Django database storage, admin, SQL profiling, first-party metrics/security signals, and their current behavior in `drf-api-logger`. Do not require feature parity for these Django-specific capabilities in Flask or FastAPI. Generic wrappers cannot promise router metadata, authentication context, ORM profiling, or wire-delivery confirmation.

Defer a universal database layer, separate dashboard, SQLAlchemy profiling, WebSocket message capture, new telemetry exporters, and durable delivery. This is a best-effort logging library, not an audit-log transport.

## 2. Verified starting points

| Current file | Relevant behavior | Planned treatment |
| --- | --- | --- |
| `setup.py` | Requires Django, DRF, and bleach; discovers packages from the root | Retain Django distribution; add a separate distribution with explicit discovery |
| `drf_api_logger/middleware/api_logger_middleware.py` | Django request handling, body decoding, policy, metrics, profiling, serialization, emission | Keep framework lifecycle; incrementally delegate pure transformations |
| `drf_api_logger/utils.py` | Masking mixed with Django settings and request helpers | Extract pure masking; preserve public wrapper signatures and settings behavior |
| `drf_api_logger/policy.py` | Declarative policy plus Django settings, a context-dictionary callback, and sink-specific decisions | Extract matching primitives; retain callback arguments and failure contracts |
| `drf_api_logger/correlation.py` | ID validation mixed with settings, resolver metadata, and native request hooks | Extract pure validation; keep framework metadata gathering local |
| `drf_api_logger/logging_context.py` | ContextVar storage with public set/get/clear helpers | Add scoped token restoration to the core; bridge legacy access deliberately |
| `drf_api_logger/observability.py` | Mostly pure event-to-observability transformations with existing names | Retain public functions and attribute names; reuse primitives where helpful |
| `drf_api_logger/insert_log_into_database.py` | Django worker, unbounded queue, batch size setting, database lifecycle | Preserve defaults; add the approved opt-in byte cap separately before extraction |
| `drf_api_logger/apps.py` | Starts Django database worker from AppConfig | Preserve existing startup behavior; new package has independent lifecycle |
| `.github/workflows/publish.yml` | Tests/builds one distribution and may publish a new version on main | Add isolated testing/builds first; publication requires deliberate release changes |

Source is authoritative for compatibility. In particular, `_emit_log_data` sends a dictionary payload to signals while `_database_payload` serializes selected fields. Do not infer signal types from README examples alone.

Existing untracked roadmap, `docs/superpowers/` documents, and load-test script belong to the existing workspace. This plan does not modify them.

## 3. Repository and package layout

Use one repository with two independently built distributions. `api-logger` and `api_logger` below are provisional distribution/import names. Verify availability and select the final names before public metadata and publication.

```text
packages/api-logger/
  pyproject.toml
  README.md
  LICENSE
  src/api_logger/
    __init__.py
    discovery.py
    instrumentation.py
    config.py
    events.py
    masking.py
    capture.py
    processing.py
    policy.py
    correlation.py
    context.py
    pipeline.py
    delivery.py
    recovery.py
    coordinator.py
    health.py
    sinks.py
    asgi.py
    wsgi.py
    integrations/
      __init__.py
      starlette.py
      flask.py
  tests/
    test_config.py
    test_discovery.py
    test_instrumentation.py
    test_masking.py
    test_capture.py
    test_processing.py
    test_policy.py
    test_correlation.py
    test_context.py
    test_pipeline.py
    test_delivery.py
    test_recovery.py
    test_coordinator.py
    test_health.py
    test_sinks.py
    test_asgi.py
    test_wsgi.py
    test_starlette.py
    test_flask.py
    test_packaging.py

drf_api_logger/
  configuration.py          # new: legacy-compatible inputs for pure helpers
  compatibility.py          # new: retain legacy event/policy conversions
  universal.py              # new: optional lazy discovery/validation bridge
  ...                       # existing package stays in place

examples/universal/
  fastapi_app.py
  flask_app.py
  asgi_app.py
  wsgi_app.py

docs/universal_logger.rst
docs/universal_migration.rst
.github/workflows/universal-tests.yml
.github/workflows/universal-release.yml
```

The new base package has no third-party runtime dependencies. Flask and Starlette imports are confined to their integration modules; importing core or generic middleware must not import either framework. Framework versions are tested in separate environments, with supported ranges established from those results. Python 3.10 remains the proposed minimum.

Retain the current root build configuration initially. Later restrict root package discovery to `drf_api_logger` and `drf_api_logger.*`, and configure the new distribution to discover only `api_logger` under its own `src`. A wheel must not accidentally contain both distributions or tests.

Once compatibility work is ready, the root package depends on a verified compatible core release range. CI installs local core artifacts first. Publish the core before publishing any Django version that requires it. Do not add an unresolved public dependency while the core exists only in this checkout.

## 4. Concrete core contracts

### Configuration

`LoggerConfig` is an immutable dataclass created per application. Normalize and validate configuration at initialization. Do not read environment variables, Django settings, or mutate global sensitive-key lists inside the core.

Proposed initial fields and defaults:

| Field | New package default | Meaning |
| --- | --- | --- |
| `enabled` | `True` | Fast bypass when disabled |
| `capture_headers` | `False` | Capture sanitized headers only when requested |
| `capture_query` | `False` | Capture sanitized query values only when requested |
| `capture_request_body` / `capture_response_body` | `False` | Opt-in JSON capture |
| `max_request_body_bytes` | `32768` | Maximum temporary capture buffer |
| `max_response_body_bytes` | `65536` | Maximum temporary capture buffer |
| `sensitive_keys` | Existing credential-key defaults | Extra keys extend defaults per application |
| `sample_rate` | `1.0` | One sampling decision per request |
| `exclude_paths`, `methods`, `status_codes` | Empty tuples | No implicit endpoint exclusions |
| `capture_client_ip` | `False` | Avoid collecting client IP by default |
| `queue_capacity` | `1024` | Maximum buffered event count |
| `queue_max_bytes` | `8388608` | Proposed 8 MiB limit for queued and worker-owned encoded events per runtime |
| `capture_budget_bytes` | `8388608` | Proposed 8 MiB aggregate raw capture reservation per runtime |
| `max_event_bytes` | `131072` | Maximum serialized event size |
| `flush_timeout_seconds` | `2.0` | Best-effort shutdown deadline |

All sizes are bytes, durations are seconds, and sample rates must be finite values in [0, 1]. Positive integer limits reject bool, float, and negative values; zero body limits mean no body capture. The new package requires finite capture limits. Do not map all Django settings into this strict `LoggerConfig`: legacy body reading/decoding and accepted unlimited limits remain in the Django boundary. Pass explicitly prepared inputs to shared pure helpers instead. This avoids rejecting legacy `-1` or changing its meaning. Fix unsupported-value defects separately under the flag inventory's rules.

Queue admission reserves both count and byte capacity atomically, including encoded events being processed by a sink. Capture reserves request/response bytes incrementally before copying, releases reservations when omitted or finalized, and degrades to metadata-only with `capture_budget_exhausted` when exhausted. Queue exhaustion drops/counts without waiting. The 8 MiB defaults are initial design targets, not RSS guarantees: object headers, parsing expansion, interpreter memory, caller-held objects, and application buffers are outside serialized-byte counts. The maximum admitted capture work, parsing concurrency, nesting, and field counts must also be bounded and benchmarked. Multiple explicitly instrumented applications/workers multiply these limits; never create hidden runtimes merely for mounted routes.

Make those processing bounds explicit: `processing_concurrency=2` limits concurrent optional payload parse/mask/encode operations per runtime. Acquire a nonblocking processing permit before decoding a body or building its tree; if unavailable, omit optional payload capture and attempt only minimal metadata. Before constructing encoded output, reserve an event count slot and a conservative `max_event_bytes` ticket, then shrink the ticket to actual encoded length at admission. Failure to reserve drops/counts instead of allocating output that cannot be queued. The conservative ticket may reject early under load; its loss rate is part of benchmarks. Hold the processing permit and capture reservations through serialization/admission or cleanup. Never release budget ownership while a logger-owned buffer/tree still exists. Built-in JSON depth/node checks after parsing limit accepted content, not parser peak allocation; bounded raw input, limited concurrent parsers, and measured expansion establish the processing envelope.

Optional raw buffers also have lifetime/count limits: `capture_max_age_seconds=5.0` from the first retained byte per direction, and `capture_max_buffers=128` per runtime across requests. Expiry disables capture for that direction, releases unclaimed raw buffers/reservations, and records `capture_expired`, without cancelling the application or inventing HTTP completion. Expiry must work when the app makes no further receive/send calls. The coordinator owns deadlines whenever capture is enabled, independently of recovery. A parser that already claimed a bounded buffer releases it on completion; do not clear its storage concurrently or claim Python can interrupt parsing. Scheduler/process stalls can delay timers, so the TTL is a scheduled cleanup bound under a responsive runtime, not a real-time guarantee. No infinite per-request timer structures: only successfully reserved buffers get bounded registry entries.

The original queue configuration permitted 1024 x 128 KiB = 128 MiB of queued serialized data per runtime. The added byte budget supersedes that count-only bound. Raising either budget is explicit application configuration and requires documenting the resulting capacity envelope.

Use route templates in default output; raw paths are excluded from v1 output. `exclude_paths` may inspect a path for matching without storing it. Query values appear only with `capture_query=True` and masking. Missing route templates remain null/unknown. Do not derive metric labels from raw URLs. IP collection uses the server-provided peer address; forwarded-header interpretation belongs to explicitly configured trusted proxy middleware.

The flag-contract document specifies the remaining new configuration fields, supported types, normalization, policy precedence, route/query behavior, limits, and negative-work assertions. Fields not in that contract are unsupported and raise a configuration error at initialization; no silent ignored kwargs. Invalid configuration fails at setup, whereas request-time logger failures fail open for application execution and closed for payload disclosure.

### Events and request state

`RequestState` is private and owned by one request. It holds timing, optional bounded buffers, correlation, captured response status, and a finalization guard. Never store request state on the shared middleware instance.

`LogEvent` contains `schema_version=1`, UTC timestamp, framework name, method, optional route template, optional status, request ID, optional trace ID, response-start duration, completion duration, outcome, and optional sanitized capture fields. Document units and nullability. Represent omitted bodies with reasons such as `disabled`, `oversize`, `unsupported_content_type`, `incomplete`, or `invalid_json`.

Use `perf_counter` for elapsed time and timezone-aware UTC for event timestamps. Outcomes distinguish completion, application error, cancellation, disconnect, and early closure when observable. If no response status was observed, keep status null; do not invent a 500 response.

### Pipeline and sinks

`pipeline.py` provides request preparation and HTTP event finalization. Its ordering is: cheap disabled/method/path/sample checks, optional correlation/context, budgeted observation, final route/status policy, masking, event size enforcement, serialization, delivery. Finalize one HTTP event at observable response completion and release body buffers immediately. If completion never occurs, finalize an incomplete/error event on exception or observable close. Errors observed afterward produce a neutral post-response metadata diagnostic with the request ID and exception class, never a second HTTP event; classify background origin only with evidence. Built-in framework adapters collect native metadata before entering this pure pipeline.

Define the internal sink contract as `EncodedSink.emit(event: EncodedEvent) -> None`, where `EncodedEvent` owns one canonical UTF-8 JSON representation and small bounded metadata. `flush(timeout: float) -> bool` is cooperative. Initial sinks are JSON console output, integration with an explicitly configured Python logger, and an explicit `CallbackSink` adapter exposing `callback(LogEvent)`. For a new universal integration, `sink=None` selects `JsonConsoleSink` on stdout: one UTF-8 JSON object plus a newline, emitted from the worker without configuring root logging. If stdout exposes only a text interface, write the already encoded/decoded JSON string through that interface without a second JSON serialization; honor its configured stream encoding and surface failures. Disabled logging creates no sink resource or output. Native Django detection never substitutes this default for database/signals. Application logger output supplies the existing JSON string and respects application handlers/levels.

Default new-package delivery queues the immutable, sanitized, size-limited encoded event. Synchronous sink methods execute in a worker, keeping sink I/O off the ASGI event loop. Only `CallbackSink` decodes an isolated object in the worker; default output never takes an encode/decode/encode path. V1 configures one sink per runtime. Arbitrary async callbacks and sink fan-out are outside the initial contract. Parsing, masking, and first encoding still cost request CPU and must pass the performance gates. Never enqueue raw unmasked bodies as a shortcut. Compile sensitive-key matching once per immutable config; legacy helpers compile once per effective operation to preserve dynamic settings.

`delivery.py` implements nonblocking admission, drop-newest overflow, accepted/dropped/failed/unflushed counters, a recursion guard, explicit `start`/`close`, and a monotonic flush-wait deadline. Runtime states are created/running/closing/closed/failed; close is idempotent and post-close admission drops/counts. No threads or signal handlers start at import. Prefer ASGI lifecycle startup and explicit WSGI worker hooks; retain a measured lazy-start fallback. Check PID before acquiring any inherited lock, then rebuild inherited state. Do not duplicate pending parent events in a forked child.

A runtime belongs to one instrumentation/application instance in a process. Its event-loop lifespans have registered owner tokens so one loop shutting down cannot close a runtime still owned by another. Cross-application runtime sharing is outside v1; separate applications have independent runtimes/configuration, while the process coordinator services them without sharing event data. ASGI lifespan is per event loop, not per process. Test multiple loops and apps, startup failure, and lifespan-disabled operation; provide explicit close and best-effort atexit fallback for WSGI. Configuration is immutable per runtime, with no implicit global mutable application config.

Closing stops intake and requests worker drain/flush, then waits only for the remaining deadline without blocking the ASGI loop. At the deadline, discard/count queued events and release their reservations; a live stuck worker may retain only its bounded in-flight item. Arbitrary Python callbacks cannot be killed safely by a thread timeout. Report incomplete shutdown and use a daemon worker; never create replacement workers repeatedly. Sink implementations own their I/O timeouts. A wait timeout does not mean the worker stopped or logs were flushed.

Admission, processing/capture reservation ownership, worker publication, probe permits, and close share a short runtime state lock and monotonically increasing generation. Never hold this lock while running application code, parsing/encoding, calling sinks, joining threads, or waiting. Publish a replacement only after rechecking that generation, owner count, and closing state still permit it. Each attempt/reservation has an ownership token; stale results cannot reopen a closed/new generation or release somebody else's bytes. Shutdown invalidates pending restart/probe tokens atomically before cleanup. Add deterministic barriers around observe-dead/close/publish, probe-expiry/result, and admission/close interleavings.

Sink errors produce rate-limited metadata-only diagnostics. Never print payloads, exception messages, or secrets while reporting a logger failure. Catch logger-owned failures locally; preserve application exceptions and cancellation. Queue delivery is best effort, with no durable retry or guaranteed delivery on forced termination.

### Automatic recovery and health

`recovery.py` implements a sink circuit breaker with healthy/open/half-open states, capped exponential backoff with jitter, and one probe at a time in the delivery worker. The probe is a new eligible event, not a replay or synthetic network request. Failed events are counted and released. During an open circuit, drop/count new delivery attempts before expensive optional capture where possible; do not retain a growing retry backlog. Already queued, never-attempted events may be dropped/count on failure to release pressure. Recovery does not weaken masking, sampling, capture, or queue limits.

Sink attempts run in the delivery worker, with no request-thread sleeps or I/O. A single process-local daemon runtime coordinator is registered when an enabled runtime needs automatic recovery or body-capture expiry. Recovery-disabled runtimes may register capture deadlines only; they receive no restart/probe service. Explicit owner registration/deregistration is atomic with coordinator generation and retiring/running state; weak references are a fallback, not lifecycle ownership. Last-owner retirement cannot race a new registration into an unwatched runtime. It uses an event/timed wait rather than a busy loop, performs no sink calls, and never probes from `get_status`. Its thread and scheduling costs are included in benchmarks. Fork reset replaces coordinator state before acquiring inherited locks.

Isolate exceptions from each coordinator operation and retain its outer loop with bounded error backoff, reporting sanitized diagnostics and a failed health state. Live delivery workers use their existing bounded idle wait/heartbeat to detect a terminated coordinator and elect at most one replacement under a process-wide rate limit (three restarts per five minutes). Status includes coordinator liveness/generation. A stale retiring coordinator cannot act on new owners. If both delivery and coordination infrastructure are lost, or recovery's own fault budget is exhausted, report degraded status and require explicit reinitialization or external supervision; do not add an unbounded chain of watchdog threads or promise recovery from every internal failure. Capture expiry is best effort during such infrastructure failure, while byte/count budgets continue to constrain admitted buffers.

The coordinator detects confirmed worker exit and schedules at most one replacement under the runtime restart-rate budget. A live blocked worker is not an exited worker: mark it stalled and bound/drop intake without spawning another. At a circuit cooldown deadline, the coordinator opens one half-open admission permit for the next eligible fresh event; acquisition is atomic at delivery admission. No traffic means no synthetic probe and health remains awaiting delivery. A discarded candidate cannot permanently consume a permit; release/expiry and close are explicit state transitions. This avoids a deadlock where circuit-open dropping prevents all recovery attempts.

Preserve counters and byte reservations across replacement. When the restart budget is exhausted, remain visibly degraded for the cooldown; recovery can resume within the configured rate limit. Explicit close permanently disables recovery for that runtime. `recovery_enabled=False` disables recovery ownership, automatic worker replacement, sink reinitialization, and half-open probing, while preserving failure isolation, counters, and independently requested capture expiry. No coordinator is created for disabled logging. A capture-only owner may keep deadline maintenance active without authorizing recovery of its sink/worker.

`health.py` supplies an in-process `get_status(app)`/runtime snapshot: detected framework/protocol, native vs universal integration mode, worker state, circuit state, queued/in-flight bytes, capture reservations, last successful delivery, consecutive failures, recovery attempts, drops by reason, and incomplete shutdown. Accessing status performs no sink probe or network I/O and does not create a worker. A restarted worker is not proof of health; health clears only after successful delivery. Diagnostics are rate-limited and cannot recursively enter the failed sink.

No broad catch around the application is permitted. Preserve application exceptions, cancellation, and process termination behavior. Logger recovery cannot fix application bugs, kill hung Python callbacks, restore RAM lost after SIGKILL/OOM, restart a terminated interpreter, or recover a failed machine. Deployment supervision handles process restart. Existing Django database-error recovery continues to discard failed batches and process later batches; added worker supervision is opt-in and separately tested so the default upgrade behavior stays compatible.

## 5. Body capture and policy rules

Capture bounded JSON bodies only in the first new-package release, including `application/*+json`. Forward content unchanged. Do not decompress responses or parse multipart uploads, files, SSE, arbitrary text, or binary bodies for logging.

Query capture has its own pre-parse limits: `max_query_bytes=8192` and `max_query_fields=100`. Check raw length and field separators before decoding or constructing pairs; omit the entire query on overflow and emit a fixed reason. Preserve accepted repeated keys/order and mask each value. Header observation, including correlation lookup, uses the configured header count/byte ceilings without modifying application headers. Final event size limits alone are not sufficient to bound pre-serialization work.

Observe bytes only as the application reads or writes them. Do not pre-read an unread request body or consume a response iterator to build a log. Count observed bytes separately from declared content length. Discard temporary buffers immediately when capture exceeds its limit.

Do not emit truncated raw JSON prefixes: they may contain secrets that cannot be structurally masked. Parse and recursively mask only complete supported bodies within bounds. Invalid encoding, parse failure, excessive nesting, or incomplete capture emits an omission reason. Bound header count, header bytes, metadata strings, and JSON nesting as well as total event bytes. If the final event is too large, discard optional payloads and retry metadata-only serialization; drop and count it if that still exceeds the cap.

Evaluate capture restrictions as early as metadata allows. A final policy based on status or resolved route may suppress data already observed in a bounded temporary buffer. If a rule requires that bodies never be captured, disable capture before entering the application; final filtering alone cannot provide that guarantee.

The new core receives normalized policy context and compiled declarative rules, not arbitrary request-path policy callables, Django settings, or native request objects. `policy_callback` is unsupported in v1 and raises at new-package setup. Preserve each legacy callback separately: policy takes a context dictionary; correlation takes `request`; security context takes `request` plus `response`/`exception`; the database custom handler takes the serialized database payload before queue admission; signal subscribers receive current keyword arguments synchronously. Preserve database/signal decisions and metadata-only policy-error behavior. Do not move these callbacks to a worker during extraction. Arbitrary legacy callbacks remain outside any strict latency guarantee; worker-side custom output callbacks retain the documented stall and shutdown limitations.

## 6. Framework implementations and proposed setup

These are proposed APIs, not currently available imports or installation instructions.

### Discovery contract

`instrument(app, *, framework="auto", protocol=None, config=None, sink=None)` detects the actual application instance once during initialization. Use known class identity/MRO evidence and lazy integration imports: FastAPI before Starlette, Flask, then Django ASGIHandler/WSGIHandler. Installed packages alone are not evidence. Do not execute a probe request, traverse arbitrary application properties/closures, or scan packages in the hot path. Unwrap only our own wrappers or explicitly supported wrapper protocols.

Unknown/decorated generic callables require `protocol="asgi"` or `protocol="wsgi"`; async-function checks or parameter counts cannot reliably classify them. Framework and protocol overrides must both be consistent with the recognized object: Flask+wsgi and FastAPI/Starlette+asgi are valid; conflicting overrides fail at setup. Django's actual handler determines its protocol. Ambiguity fails with a precise message rather than guessing or ignoring an explicit argument. Detection is not rerun during logging recovery.

Repeated `instrument(app)` with the same effective configuration returns the existing wrapper/handler and starts no additional worker. Different config or sink requires explicit teardown/reconfiguration and raises at setup otherwise. Registrations are per application identity with lifecycle cleanup; do not leak strong references forever. Independent app instances retain independent config and accounting.

DRF is hosted by Django and has no independent server-handler type. Report application framework as Django, optional DRF capability only when verified, and a route as DRF only with evidence from the resolved view (such as an APIView subclass). Mixed Django/DRF routes must remain correctly identified.

For an initialized Django handler, lazily load `drf_api_logger.universal` if available and validate the existing native `INSTALLED_APPS`/`MIDDLEWARE` integration. When valid, return the same handler without a second logging wrapper. If missing, give a startup error describing the existing Django setup requirements; never inject middleware after initialization, rerun django.setup, mutate settings, or silently fall back to a logger that ignores Django flags. Reject a supplied universal config/sink that the native adapter cannot honor. Keep dependency direction `drf-api-logger -> core`; the core does not require/import Django or the native package for Flask/FastAPI use.

```python
# FastAPI: define routes first, then wrap the complete application.
from fastapi import FastAPI
from api_logger import instrument

api = FastAPI()
# Register routes and other middleware on api.
app = instrument(api)  # Detects FastAPI automatically.
```

Wrapping the complete application lets the observer see error responses generated by the framework. The discovered FastAPI/Starlette adapter returns an ASGI wrapper with safely available route metadata and lifecycle support. Registration continues on `api` before instrumentation. Do not wrap a framework application twice. Document interaction with mounted apps, compression, exception middleware, and tracing.

`asgi.py` wraps `receive` and `send` without changing message contents. Pass non-HTTP scopes through, including WebSockets; the lifecycle wrapper observes startup/shutdown while forwarding every lifecycle message. Record response-start timing after successful downstream forwarding. Complete the HTTP event after its final body and any promised trailers have been forwarded, not after the first body chunk, and release capture state then. A later observed exception emits `post_response_application_error`, with origin unknown unless independently proven. Framework error middleware can send a 500 then re-raise the original endpoint exception, so do not label every late error a background-task failure. Preserve the completed HTTP event and re-raise the original exception/cancellation/transport error. Keep only small correlation state for remaining application execution and reset ContextVar tokens in `finally`.

Pass optimized transfer messages such as `http.response.pathsend` and `http.response.zerocopysend` unchanged and implement their documented completion semantics. Do not read files to reconstruct log bodies. Mark capture `server_file_transfer`; for unknown extensions mark completion unknown rather than manufacturing an error or converting to ordinary body messages. Preserve one-shot outer header iterables and one-shot header-pair iterables: retain/replay only bounded consumed lookahead to downstream and do not drain the unobserved remainder or consume a pair twice.

Use actual resolved route metadata when provided by a supported framework version, such as FastAPI's route object. Plain Starlette does not guarantee `scope['route']`. At setup, optionally build an endpoint-identity-to-configured-template map from supported public route metadata; use it only when exactly one configured template is possible, otherwise leave route null. Do not rerun routing/converters or inspect all routes on each request. Route registrations after instrumentation are outside the snapshot and yield unknown until explicitly rebuilt in a future supported API. Test one endpoint registered twice, nested/dynamic mounts, 404/405, and FastAPI under Starlette. Never prepend resolved `root_path` or `path_params` values to a template; they may contain user data. Generic ASGI falls back to unknown. Preserve repeated headers and do not merge `Set-Cookie` values.

```python
# Flask: the same facade discovers the app inside an application factory.
from flask import Flask
from api_logger import instrument

def create_app():
    app = Flask(__name__)
    # Register routes and other extensions before serving requests.
    return instrument(app)  # Returns the Flask object with its WSGI app wrapped.
```

The internal `FlaskLogger` extension registers configuration/route hooks during setup and wraps `app.wsgi_app`. Store per-app state in `app.extensions`; repeated identical instrumentation is idempotent and conflicting configuration raises. Copy route metadata into a private environ entry while Flask context exists. Do not retain a request proxy after context teardown. Do not log separately from Flask hooks and WSGI finalization.

`wsgi.py` wraps `start_response` and its returned `write` callable, observing bytes while preserving return behavior, `exc_info`, repeated calls, and error propagation. Proxy supported input stream methods without pre-reading, including `readinto` when the underlying input supplies it. Preserve caller buffer mutation, returned byte count, partial reads and exceptions; observe only bytes actually returned, exactly once even with mixed read methods. Do not hide readinto or forward it through an unobserved __getattr__ path. Return a lazy response iterable that forwards `close`, records completion at exhaustion/close/error, and never buffers the whole response. Preserve meaningful `len()` semantics when the original iterable supplies them. Scope correlation around each iterator operation so a suspended stream does not leak context into another request. Handle interleaved iterables and early closure. Do not infer a client disconnect from ordinary iterable exhaustion or claim confirmed wire delivery.

Return recognized server `wsgi.file_wrapper` results unchanged by default so wrapping cannot disable sendfile/zero-copy behavior. Where identity/type cannot be recognized safely, use a tested server integration or declare that server's optimized path unsupported; do not claim metadata-only wrapping preserves optimization. For unchanged file-wrapper passthrough, emit a metadata-only event when handed back to the server, with completion/body size explicitly unknown. Complete delivery timing is unavailable without a server hook. Preservation of optimized delivery takes priority over complete logging metadata.

Generic entry points are `APILoggerASGI(app, config=..., sink=...)` and `APILoggerWSGI(app, config=..., sink=...)`. Test these against protocol fixtures independently of Flask and Starlette.

## 7. Exact Django code changes

| File / boundary | Planned edit | Compatibility condition |
| --- | --- | --- |
| New `configuration.py` | Prepare legacy inputs for shared helpers without forcing strict `LoggerConfig` | Preserve import/init/live evaluation lifetimes and accepted supported values |
| `utils.py` | Delegate key normalization and masking to pure core functions | Keep signatures, marker spelling, nested/query behavior, and public defaults |
| `correlation.py` | Delegate ID validation and trace parsing | Keep resolver extraction, settings lookup, native callbacks, and opt-in behavior |
| `logging_context.py` | Bridge scoped core context while retaining set/get/clear helpers | Existing application logging consumers see expected fields and isolation |
| `policy.py` | Reuse pure matching primitives | Keep `LoggingPolicyDecision`, callback context dictionary, evaluation order, and failure fallback |
| New `compatibility.py` | Convert shared values to existing legacy payloads | No new mandatory fields, schema key, timestamp format, or type changes in signals/DB |
| Middleware `_build_log_data` | Reuse extracted masking/correlation and normalized construction where equivalent | Existing URL modes, headers, timing boundaries, payload omissions, and content filters remain |
| Middleware `_database_payload` / `_emit_log_data` | Route through tested compatibility conversions | Preserve serialization, signal kwargs, tracing fields, and custom-handler order |
| `observability.py` and metrics | Retain existing API/metric/attribute names | No universal-schema assumptions leaking into existing exporters |
| Root `setup.py` | Explicit package discovery; add compatible released core dependency at cutover | Existing package remains installable and includes assets/migrations |
| New `universal.py` | Validate detected Django handler/native logger configuration and expose health capability | No post-startup middleware mutation, duplicate logging, forced new API, or ignored Django flags |

Do not route the legacy Django worker through the new package queue. `DRF_LOGGER_QUEUE_MAX_SIZE` continues to mean batch size. Add the approved opt-in legacy queue byte cap as a separate change before extraction, with default disabled and explicit overload counters. Its accounting/representation must be proven in that change; serialized byte count alone is not an exact Python heap limit. Do not change legacy SQL profiling, migrations, model table names, admin, pruning, or first-party metrics as part of extraction.

A compatibility conversion must preserve legacy behavior rather than reconstructing absent values from the universal schema. Keep native Django context at the boundary as needed. If a shared abstraction requires changing a public contract, leave that behavior in the Django adapter and track any later behavior change separately.

## 8. Implementation sequence and acceptance gates

Each stage is a separately reviewable change. Write behavioral tests before changing the corresponding runtime behavior. Commit boundaries below are proposals; this plan does not commit or publish anything.

### Change 0: resolve flag contracts, baseline performance, and isolated legacy fixes

- Turn every row of the flag inventory into a behavioral contract/test case, including evaluation lifetime and negative-work assertions. Inspect undocumented/no-op options before treating behavior as an intended compatibility promise.
- Correct verified defects separately with reproduction tests and synchronized docs; do not bundle behavior changes with extraction. Invalid/unsupported values need explicit diagnostics, not pretend support. No new security blocking mode is in scope.
- Specify and implement the approved opt-in Django queue byte cap independently, after the custom-handler transformation and before admission. Preserve custom-handler and signal ordering; default remains unbounded. Add outage/saturation and fork/lifecycle tests.
- Document the demonstrated full-request-read behavior before capture limits and synchronous callback costs. Any body-reading optimization must preserve application stream semantics and land separately; until then, do not claim bounded Django request memory.
- Add benchmark fixtures and fix the reference environment and budgets in the performance contract before touching extraction code. Evidence must include disabled, metadata-only, every expensive feature group, and saturation modes.
- Acceptance: intended settings behavior is explicit; verified defects have targeted tests/fixes; limits are honest; baseline and benchmark harness exist. Do not freeze known defects merely to make migration comparisons pass.

### Change 1: compatibility baseline and package skeleton

- Add the new project metadata, src/test layout, and explicit root discovery.
- Add discovery and idempotency contract fixtures for actual Flask, FastAPI, Starlette, Django handlers, mixed Django/DRF routes, and unknown wrappers; verify that imports do not pull optional frameworks into unrelated environments.
- Add `tests/test_universal_compatibility.py` with deterministic legacy signal/database comparisons, setting overrides, custom handler/drop ordering, sync/async requests, and disabled instrumentation.
- Use real Django request/response execution where feasible; patch only timing/IDs to stabilize expected output.
- Add isolated import/wheel checks proving the new core does not require Django and root artifacts retain templates/static/migrations.
- Acceptance: existing Django suite passes; clean artifacts have disjoint ownership; no root dependency on an unpublished core.

### Change 2: pure core and scoped context

- Implement config, events, masking, capture, correlation, policy primitives, and context. First validate the metadata-only path; enable capture integrations only after the metadata performance gate passes.
- Add malformed JSON, encoded/repeated query-key, nested-key, header normalization, depth/size limit, per-app configuration, and nested/concurrent context tests.
- Acceptance: core tests run without any web framework; output contains no fixture secrets; existing Django source still uses its current implementation.

### Change 3: event pipeline and delivery

- Implement pipeline, sinks, bounded delivery, lifecycle, recursion protection, and diagnostics.
- Add recovery/health state machines with capped backoff, one half-open probe, confirmed-exit worker restart, no replay, rate limits, no recovery after close, and status that remains degraded until delivery succeeds.
- Test count/byte saturation, aggregate capture reservations/expiry without further I/O, simultaneous finalization with processing permits exhausted, failing/blocking sink, drop accounting, multiple lifespan owners, shutdown deadline, coordinator death/replacement, process fork/reloader behavior, and concurrency. Use deterministic barriers for close/admission/restart/probe races. Test a permanently stuck callback in an externally time-bounded child process.
- Acceptance: bounded memory under a stalled sink; request-side enqueue does not wait for capacity or sink I/O; event schemas and omission reasons are deterministic.

### Change 4: ASGI and FastAPI/Starlette

- Implement generic ASGI plus Starlette integration and a runnable FastAPI example.
- Wire the public `instrument(app)` facade to automatic FastAPI/Starlette selection; no per-request detection, adapter imports, or capability probing.
- Test body consumption, streaming/trailers, optimized transfer extensions, SSE pass-through, errors before/after response start, cancellation, disconnect, mounted routes, duplicate/one-shot headers, hanging background work, multi-loop lifecycle, and WebSocket pass-through.
- Acceptance: protocol transcripts match without instrumentation except explicit opt-in changes; no cross-request context leakage; one final event per completed observation; no blocking sink I/O on the event loop.

### Change 5: WSGI and Flask

- Implement generic WSGI, input/response wrappers, Flask factory integration, and runnable examples.
- Wire automatic Flask discovery to the same facade and test co-installed frameworks, subclasses, app factories, repeated instrumentation, and conflicting config.
- Test `write`, `exc_info`, deferred generators, input `read`/`readinto`/`readline`/`readlines`/iteration including real Flask JSON parsing, iterable `close`/`len`, unchanged recognized file-wrapper passthrough on real servers, stream errors, early closure, app factories, independent apps, and interleaved streams.
- Acceptance: request and response bytes and exceptions remain identical; cleanup occurs once; Flask route metadata survives teardown safely.

### Change 6: integrate the shared core into Django

- Add configuration/compatibility adapters and update the exact boundaries listed in section 7 in small steps.
- Add optional Django discovery validation with no wrapping when the native integration is already present. Verify old applications need no setup changes, legacy imports still work, and explicit detection does not double-call callbacks or enqueue duplicate records.
- Use local artifacts during development and CI. Do not publish the core from this stage: complete Change 7 release preparation first, release the core after its gates pass, and only then finalize the public Django dependency and release validation.
- Acceptance: existing and new compatibility tests pass across the Django matrix; no migrations; no default or signal/DB format changes; existing queue semantics and profiling preserved.

### Change 7: documentation, packaging, and beta release preparation

- Add framework recipes, capability matrix, middleware ordering, capture limitations, delivery guarantees, migration guide, and operational diagnostics.
- Update root README, `docs/index.rst`, `docs/asgi.rst`, `docs/operations.rst`, `docs/observability_integrations.rst`, `docs/release_checklist.rst`, `TESTING.md`, and `llms.txt` to match implemented behavior. Keep strategy in planning documents.
- Add `universal-tests.yml`; extend root CI to install/test local core artifacts and gate Django publishing on the applicable checks.
- Add a distinct release workflow with its own artifact names, explicit release trigger, verified project identity, and trusted-publishing configuration. Never glob both distributions into the existing publish step.
- Verify root sdist can build independently with declared released dependencies; verify the new sdist independently. Test clean wheel installations outside the checkout so local imports cannot hide missing files.
- Acceptance: all claimed integrations have executable examples and version coverage; both distributions install independently; release order and rollback instructions are documented. Publication is a separate action.

## 9. Validation commands and evidence

Commands below are planned. They have not been run as implementation validation, and new paths do not exist yet.

```powershell
# New core project, in a clean environment without frameworks
python -m pip install -e ./packages/api-logger
python -m unittest discover -s packages/api-logger/tests -p 'test_*.py'

# Existing Django project, in its own environment with local core installed
python -m django test tests.test_universal_compatibility tests.test_backward_compat tests.test_utils tests.test_policy tests.test_correlation tests.test_asgi_middleware --settings=tests.test_settings --verbosity=2
python -m django test tests --settings=tests.test_settings --verbosity=1
tox

# Separate build directories avoid mixing release artifacts
python -m build ./packages/api-logger --outdir ./dist-universal
python -m build . --outdir ./dist-django
python -m twine check ./dist-universal/* ./dist-django/*
```

Framework integration tests may skip in the core-only environment, but dedicated Flask and FastAPI/Starlette CI jobs must install their test dependencies and fail if their integration suites are skipped. Core-only import tests must assert the absence of Django/Flask/Starlette/FastAPI rather than simply rely on successful imports.

Extend tox/CI with separate core, ASGI, Flask, and artifact environments. Keep currently documented Django combinations; determine framework minimum/current combinations against current official version requirements during implementation. Use a Linux job for fork behavior and Windows/Linux coverage for lifecycle differences. Test real HTTP servers in addition to in-process clients for streaming, disconnect, and shutdown behavior.

Maintain coverage for existing code and target 100 percent coverage of modified files per the repository engineering skill. Report measured coverage and any untested platform behavior explicitly; skipped tests do not establish support.

Benchmark disabled, metadata-only, JSON capture, and slow/failing-sink modes against the same application without instrumentation; compare Django extraction to the fixed legacy baseline with identical settings. Record p50/p95/p99 latency, throughput, CPU, RSS, peak allocations, event-loop lag, queue/capture bytes, dropped events, versions, worker counts, and concurrency. The linked performance contract supplies initial thresholds and repeatability requirements. Establish baseline noise before implementation; if the harness cannot resolve a threshold, improve measurement instead of declaring a pass. Demonstrate a memory plateau under overload and no full-stream buffering. Do not claim a performance number until measured. Code coverage alone cannot establish performance or flag interaction correctness.

## 10. Release, rollback, and remaining decisions

- Verify the neutral PyPI distribution name, namespace, and maintainer ownership before public release. Names in this plan are placeholders.
- Version the new core independently. During a 0.1 series, constrain Django to the actually tested compatible range (for example `>=0.1.0,<0.2.0`, only after those versions exist). Test minimum and newest allowed core releases.
- Keep the new package beta until integration, security, lifecycle, and performance gates pass. Do not label every ASGI/WSGI framework officially supported solely because its protocol matches.
- Keep the Django migration reversible by reverting the adapter cutover and dependency change. No database rollback is required because schema changes are excluded. Users can return to a prior known-good Django distribution with its compatible dependencies.
- Upgrade gate: run an unchanged representative Django app before/after installation of the new release; compare public imports/signatures, settings behavior, callbacks, events, database fields, native admin/profiling/metrics, worker count, and response bytes. Recovery and automatic discovery cannot silently migrate configuration or change defaults.
- Treat native framework metadata and advanced profiling as capability flags in documentation. Unknown route information stays unknown; it is not inferred from a path containing user data.
- Initial build order: contract/benchmark baseline and isolated legacy fixes, package skeleton, pure core, delivery, ASGI, WSGI/Flask, local Django integration, release preparation, gated core release, final Django release. The first implementation change is Change 0.

## 11. Reference material

- Local source and tests listed above establish existing package behavior.
- [Starlette pure ASGI middleware](https://starlette.dev/middleware/#pure-asgi-middleware): implementation model and context limitations.
- [FastAPI advanced middleware](https://fastapi.tiangolo.com/advanced/middleware/): middleware integration.
- [Flask lifecycle](https://flask.palletsprojects.com/en/stable/lifecycle/): setup, request context, and WSGI wrapping.
- [ASGI HTTP specification](https://asgi.readthedocs.io/en/stable/specs/www.html): messages, repeated headers, response completion, trailers, and disconnects.
- [PEP 3333](https://peps.python.org/pep-3333/): input streams, `start_response`, `write`, iteration, and cleanup.
- [ASGI extensions](https://asgi.readthedocs.io/en/latest/extensions.html): optimized file-transfer messages.
- [ASGI lifespan](https://asgi.readthedocs.io/en/stable/specs/lifespan.html): lifecycle ownership per event loop.
- [Starlette background tasks](https://starlette.dev/background/): post-response application work.

These official protocol/framework references were checked while preparing the preceding architecture proposal. Recheck supported dependency versions when implementing the compatibility matrix.
