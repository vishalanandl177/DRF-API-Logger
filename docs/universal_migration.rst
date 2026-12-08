Compatibility and Migration
===========================

Existing Django installations keep their middleware path, model and migrations,
admin, signal payloads, database serialization, URL/timezone behavior, synchronous
callbacks, SQL profiling and metrics. No universal worker replaces the native
database worker. No public dependency on an unreleased core is added.

The optional pure masking helper shares key matching when the local core is
installed. The standalone fallback has the same semantics. Normalized sensitive
keys are compiled once per masking operation, preserving live settings lookup.
The new native ``push_correlation_context`` helper returns a ContextVar token;
``reset_correlation_context(token)`` restores nested contexts. Existing
get/set/clear calls, including their return values, remain unchanged.

Verified Legacy Fixes
---------------------

* Tracing header names accept both hyphenated HTTP spelling and normalized keys.
* Disabled tracing no longer imports an unused custom tracing callback.
* Invalid histogram bucket sequences have safe runtime defaults and explicit
  Django system-check errors rather than collector-construction failure.
* System checks reject unsupported security mode/strategy, unknown policy keys,
  and non-bool switch values. Valid existing defaults are preserved.
* Queue construction errors no longer print exception text containing payloads.
* Nested logging contexts restore the outer context instead of clearing it.

Native Queue Options
--------------------

.. code-block:: python

   DRF_LOGGER_QUEUE_MAX_BYTES = None  # default: legacy unbounded admission
   DRF_LOGGER_RECOVERY_ENABLED = False  # default: no extra supervisor

Set ``DRF_LOGGER_QUEUE_MAX_BYTES`` to a positive integer to bound a conservative
retained-payload estimate after the synchronous custom handler. The estimate
accepts serialized scalar model fields; unsupported nested field objects are
dropped in bounded mode rather than being shallow-counted. The estimate
includes object overhead and queued/in-flight batches; it is not an exact RSS
limit. Saturated admission drops the new record and increments ``dropped_count``.
``queue_bytes`` and ``queue_max_bytes`` expose accounting. Existing
``DRF_LOGGER_QUEUE_MAX_SIZE`` remains a batch threshold, not a queue capacity.

Set ``DRF_LOGGER_RECOVERY_ENABLED=True`` to supervise confirmed worker exits,
with at most three replacements in five minutes. The same queue, counters and
callback identity are retained. Failed database batches are never replayed.
A blocked live database worker is not duplicated. Native shutdown retains its
existing synchronous flush semantics; the universal shutdown deadline does not
silently change Django's existing behavior.

Native request-body limits still apply after Django reads ``request.body``.
They bound stored data, not that initial read. Security body sampling has the
same limitation. Use server/Django request limits. Legacy signal listeners,
policy callbacks and custom handlers remain synchronous request-path code.
Metrics exporter ``none`` disables recording but preserves existing independent
instrumentation semantics; API/security switches do not require group membership.
An empty metrics group selection restores the documented default groups.

Release and Rollback
--------------------

Build the distributions into separate directories. Verify the new project's
public name and ownership, finish performance/platform gates, then release the
core before adding a tested public core dependency to Django. The preview release
workflow defaults to artifact preparation and keeps publishing explicitly gated.
No package publication is part of this implementation task.

No schema migration is involved. Reverting the adapter/helper integration and
optional settings returns to the prior Django release behavior. Do not transfer
Django settings wholesale into ``LoggerConfig``: the new API has strict finite
limits, different events, declarative-only policies and explicit capabilities.
Database storage, admin, SQL profiling, Prometheus and security signals remain
native Django capabilities, not implied Flask/FastAPI feature parity.
