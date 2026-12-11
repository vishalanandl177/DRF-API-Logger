Flask and FastAPI Logger
========================

.. meta::
   :description: Look up Flask and FastAPI request logger options for JSON capture, masking, sampling, output sinks, queue limits, worker recovery and shutdown.

Starting with 1.5.0, DRF, Flask and FastAPI use the same PyPI package.
Install it in your application's environment.

.. code-block:: bash

   python -m pip install drf-api-logger

Install Flask or FastAPI as an application dependency. The distribution also
installs Django, Django REST Framework and bleach for compatibility with
existing DRF projects. Importing ``api_logger`` leaves Django uninitialized.
To install from this checkout, run ``python -m pip install .``. See
:doc:`framework_certification` for measured request overhead and failure behavior.

Framework Setup
---------------

For a runnable app with capture and masking enabled, follow the
:doc:`Flask tutorial <flask_tutorial>` or the :doc:`FastAPI tutorial <fastapi_tutorial>`.

.. code-block:: python

   from fastapi import FastAPI
   from api_logger import instrument, LoggerConfig

   api = FastAPI()

   @api.get('/items/{item_id}')
   async def item(item_id: int):
       return {'item_id': item_id}

   app = instrument(api, config=LoggerConfig())

Register routes before instrumentation. The wrapper observes the complete ASGI
application, including error responses. For Flask, call ``instrument(app)``
during application setup; it returns the same Flask object and wraps its WSGI
application. Factory examples are in ``examples/universal``. Generic callables
require ``protocol='asgi'`` or ``protocol='wsgi'``.

Calling ``instrument(app)`` checks the application class once during setup,
with FastAPI checked before Starlette. Arbitrary
wrapper properties are not traversed. Conflicting framework/protocol overrides
are setup errors. Repeating instrumentation with the same configuration and sink
object is idempotent; conflicting configuration fails explicitly.

Django handlers use the existing native middleware. Install and configure
``drf_api_logger`` before constructing the handler. ``instrument(handler)``
validates this setup and returns the original handler. It cannot retrofit native
middleware after Django initialization. Do not pass universal configuration or
sinks to a Django handler. Existing Django applications need no new call.
DRF runs inside Django; it is not a separate WSGI or ASGI application type.

Configuration
-------------

``LoggerConfig`` is immutable, validates types and bounds at setup, and rejects
unknown fields. Django-prefixed options are not accepted as universal options.
Booleans must be Python bool values. Integer limits reject bool values; durations
and sample rates must be finite. Lists are copied to tuples. No runtime
reconfiguration is supported.

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - Options and defaults
     - Behavior
   * - ``enabled=True``
     - False returns the original app when it can own diagnostics; otherwise a
       direct passthrough. No per-request logger work or workers.
   * - ``capture_headers=False``, ``capture_query=False``,
       ``capture_request_body=False``, ``capture_response_body=False``,
       ``capture_client_ip=False``
     - Independent opt-in capture. Policies cannot enable a globally disabled
       surface. IP is the server-supplied peer; no automatic forwarded-header trust.
   * - ``max_request_body_bytes=32768``, ``max_response_body_bytes=65536``
     - Zero disables that direction. Finite nonnegative values only.
   * - ``max_query_bytes=8192``, ``max_query_fields=100``
     - Bounds checked before query parsing. Repeated pairs retain order.
   * - ``max_header_count=64``, ``max_header_bytes=16384``
     - Bounds logger observation, including correlation lookup; application
       headers are preserved. IDs beyond the bound may be unavailable.
   * - ``sensitive_keys=()``
     - Extra exact/suffix keys added to built-in credential masking. Built-in
       keys cannot be removed. Query names are URL-decoded once. Version 1.5.1
       recognizes camelCase boundaries, so the default ``token`` rule masks
       ``accessToken``. On 1.5.0, include ``"accessToken"`` in ``sensitive_keys``.
   * - ``sample_rate=1.0``
     - Event sampling in [0,1]; 0 bypasses events, 1 avoids RNG. Independent of
       Django's profiling sample rate.
   * - ``exclude_paths=()``, ``exclude_path_prefixes=()``, ``methods=()``
     - Early exclusion on framework path without query. Paths are literal;
       methods are normalized uppercase and deduplicated. Empty means all.
   * - ``status_codes=()``
     - Final allowlist of integer statuses 100-599. Unknown status never matches
       a nonempty list and is never fabricated as 500.
   * - ``enable_correlation=True``, ``generate_request_id=True``
     - Validate incoming opaque IDs and optionally generate a missing request ID.
       No response ID header is injected.
   * - ``request_id_headers=('X-Request-ID', 'X-Correlation-ID')``,
       ``trace_id_headers=('traceparent',)``
     - Ordered case-insensitive lookup. Invalid values are ignored.
   * - ``enable_logging_context=False``
     - Requires correlation. ``get_context()`` returns the current scoped IDs,
       also for sampled-out requests when explicitly enabled. Tokens restore
       outer context; WSGI iteration scopes each operation independently.
   * - ``policy=None``
     - Declarative rules only; callbacks are unsupported in the universal API.
   * - ``max_metadata_chars=256``, ``max_json_depth=32``, ``max_json_nodes=4096``
     - Bounds output metadata and JSON traversal. Parsing still has transient
       allocation bounded by raw-byte limits and processing concurrency.
   * - ``queue_capacity=1024``, ``queue_max_bytes=8388608``
     - Atomic admission limits include the worker-held event. No waiting for
       space. New events are dropped and counted on saturation.
   * - ``max_event_bytes=131072``
     - Must fit the byte budget. Reserve this amount before encoding, then shrink
       to a conservative metadata snapshot bound or actual encoded size.
       Oversized optional data gets one metadata fallback.
   * - ``capture_budget_bytes=8388608``, ``capture_max_buffers=128``,
       ``capture_max_age_seconds=5.0``
     - Shared bounds for retained bodies, optional headers and query data. The
       coordinator expires unclaimed
       buffers even without more application I/O. Claimed processing storage
       remains accounted until released.
   * - ``processing_concurrency=2``
     - Nonblocking permits for optional decoding/masking/encoding. If busy,
       produce metadata only with an omission reason.
   * - ``flush_timeout_seconds=2.0``
     - Bounds shutdown waiting, not execution time of arbitrary sink code.
   * - ``recovery_enabled=True``
     - Recover future delivery only. Capture expiry remains active when this is
       false and capture is enabled.
   * - ``recovery_initial_backoff_seconds=1.0``,
       ``recovery_max_backoff_seconds=60.0``
     - Capped exponential backoff with jitter and one fresh-event half-open probe.
   * - ``worker_restart_limit=3``, ``worker_restart_window_seconds=300.0``
     - Limit confirmed-exit replacements; never duplicate a live blocked worker.
   * - ``sink_stall_seconds=5.0``
     - Health threshold only. It cannot terminate a Python callback thread.

Policy Example
--------------

.. code-block:: python

   config = LoggerConfig(
       capture_request_body=True,
       policy={
           'default': {'headers': False},
           'rules': [
               {'match': {'path_prefix': '/private/'},
                'set': {'request_body': False, 'query': False}},
               {'match': {'methods': ['POST'], 'status_classes': ['4xx']},
                'set': {'mask_keys': ['account_number']}},
           ],
       },
   )

Selectors are method/methods, route/routes, path_prefix, status_code/status_codes
and status_class/status_classes. Conditions AND; all matching rules apply in
order. Results are log, headers, request_body, response_body, query, client_ip,
mask_keys and reason. Mask additions accumulate. Unknown keys fail setup instead
of silently broadening a rule. Hard capture flags, early exclusions and resource
budgets always win. Unexpected policy errors drop the event with a fixed health
diagnostic. Native Django callbacks retain their existing contracts.

Events and Output
-----------------

Events have ``schema_version=1``, UTC timestamp, framework, method, configured
route template or null, observed status or null, outcome, response-start and
completion durations, optional IDs, and explicitly enabled sanitized fields.
Raw paths are not emitted. Route metadata comes from a recognized route object or
an unambiguous setup-time endpoint map. Unknown routes stay null, including
ambiguous endpoints on framework versions without route objects.

Only complete observed JSON bodies (``application/json`` and ``application/*+json``)
are decoded. Unread, incomplete, oversized, compressed, non-JSON or malformed
bodies are omitted entirely. No raw prefix is emitted, no body is preread, no
request stream is drained, and optimized file transfer never reads file content
for logging. Capture expiry is subject to responsive process scheduling.

``sink=None`` selects ``JsonConsoleSink``: one encoded JSON object and newline on
stdout from the worker, without configuring the root logger. Custom encoded
sinks implement synchronous ``emit(EncodedEvent)``. Sinks may also implement
cooperative ``flush(timeout)``; it runs on the delivery worker during shutdown,
within the caller's bounded wait. For dictionary callbacks:

.. code-block:: python

   from api_logger import CallbackSink, instrument

   def consume(event):
       # Called on the delivery worker, never on the API event loop.
       pass

   app = instrument(app, sink=CallbackSink(consume))

``PythonLoggerSink(logger, level=logging.INFO)`` sends the existing encoded JSON
to an explicitly supplied standard-library ``Logger`` or ``LoggerAdapter``.
It respects that logger's levels, filters, formatters, and handlers without
changing them. Its handler IO runs on the delivery worker.

Async callbacks and fan-out are unsupported. A callback receives its own decoded
event. The default sink reuses canonical encoded bytes. A sink failure may happen
after remote acceptance; failed events are counted and never replayed.

Admission occurs at HTTP completion; worker delivery is asynchronous. Idle workers
poll every 5ms and wake early for a batch, a recovery probe, or shutdown. Scheduler
delays and slow sinks can extend delivery time. The count/byte bounds and visible
loss counters remain authoritative; the polling interval is not a delivery SLA.

When all optional header, query and body capture is disabled, completion freezes
an immutable metadata snapshot. Its timestamp, IDs, route, status and timing do
not change while queued. The worker formats and encodes it once before calling
the sink. The byte reservation covers the snapshot and temporary encoding, then
shrinks to the encoded length; the worker-held event remains included. Small
event limits that cannot accommodate the conservative snapshot bound use immediate
size validation instead. These are bounded payload estimates, not whole-process
RSS limits.

An encoding failure drops and counts the event without invoking the sink or
opening the output-failure circuit. Shutdown can finish its bounded wait while
a worker still owns an event; that reservation is released when the worker
finishes. The native Django middleware has its own delivery path.

Lifecycle and Health
--------------------

ASGI logging starts when the app confirms lifespan startup. If the app rejects
the server's lifespan probe, logging starts on the first eligible HTTP request.
If the same app starts a new lifespan after shutdown, delivery starts again
and the counters retain both sessions. If the previous worker is still flushing
or blocked in the sink, eligible requests drop their logs until it exits.
The next eligible request can then start delivery. Overlapping lifespans share
one worker until the last owner shuts down.

WSGI applications should call ``shutdown(app)`` from their
server exit hook. Async callers outside lifespan use ``await ashutdown(app)``.
No signal handlers or workers are installed by importing the universal package.

``get_status(app)`` returns state, accepted/delivered/failed/dropped/unflushed
counters, pending count/bytes, capture bytes/buffers, circuit state, worker and
coordinator liveness, restart counts, last success, and fixed diagnostic counters.
It does not probe the sink or start workers. Runtime queues and capture budgets
are per application and process; they are not exact heap or RSS limits.

ASGI completion means successful terminal send, including promised trailers.
Later application errors increment ``post_response_application_error`` without
changing the HTTP event or swallowing the original exception. WSGI completion
means iterable exhaustion; early close is distinct. Recognized server
``wsgi.file_wrapper`` instances pass through unchanged with a ``handoff`` event,
not a claim of wire completion or known body size.

Shutdown stops intake and bounds waiting. A stuck daemon worker can retain its
single accounted in-flight event until the sink returns. It is not killed or
replaced. Recovery cannot restart a terminated process, recover OOM losses,
guarantee durable delivery, or repair application errors. In-memory events are
lost on process termination. Use the service manager or container restart
policy to start a fresh application process.

Recovery during requests
~~~~~~~~~~~~~~~~~~~~~~~~

With the default recovery settings, a failed sink opens the circuit. A later
event probes the sink after backoff. Failed writes are counted and are never
replayed because an output may already have accepted them. A full queue drops
new events and accepts traffic again when space becomes available.

If the delivery worker exits while the maintenance thread is unavailable, an
eligible request can elect one replacement within the configured restart
budget. If the maintenance thread exits while a sink is blocked, a later
eligible request can restart maintenance and expire stale capture buffers.
The blocked sink keeps its single worker. Delivery resumes when the sink
returns. Watch ``failed``, ``dropped``, ``worker_restarts``, ``sink_stalled``
and ``pending_bytes`` with ``get_status(app)``.

Protocols follow the `ASGI HTTP specification
<https://asgi.readthedocs.io/en/stable/specs/www.html>`_ and `PEP 3333
<https://peps.python.org/pep-3333/>`_. See :doc:`framework_certification` for
the tested framework matrix and measured application overhead.
