.. _compatibility-and-migration:

Upgrade DRF API Logger and adopt Flask or FastAPI logging
=========================================================

.. meta::
   :description: Review Django upgrade compatibility and opt-in queue controls, then add Flask or FastAPI logging using the same Python distribution.

Existing Django installations keep their middleware path, model and migrations,
admin, signal payloads, database serialization, URL/timezone behavior, synchronous
callbacks, SQL profiling, metrics and database worker. Install or upgrade
``drf-api-logger`` through the usual PyPI workflow.

The distribution includes the masking helper shared by all three frameworks.
It compiles normalized sensitive keys once per masking operation and preserves
live settings lookup in Django.
The new native ``push_correlation_context`` helper returns a ContextVar token;
``reset_correlation_context(token)`` restores nested contexts. Existing
get/set/clear calls, including their return values, remain unchanged.

Verified Legacy Fixes
---------------------

* Tracing header names accept both hyphenated HTTP spelling and normalized keys.
* Disabled tracing no longer imports an unused custom tracing callback.
* Histogram boundaries must convert to finite, positive floats in strictly
  increasing order. Invalid sequences use the default buckets at runtime and
  produce Django system-check error ``drf_api_logger.E801``.
* System checks reject unsupported security modes, actor-tracking strategies
  and unknown policy keys. For policy decision switches, a non-boolean value
  still inherits the current decision. Use Python ``False`` to disable logging.
* Queue construction errors no longer print exception text containing payloads.
* Nested logging contexts restore the outer context instead of clearing it.

Django requires Python ``True`` or ``False`` for these settings.

* The settings with the ``DRF_API_LOGGER_`` prefix are ``DATABASE``, ``SIGNAL``,
  ``ENABLE_TRACING``, ``ENABLE_CORRELATION``, ``ENABLE_LOGGING_CONTEXT``,
  ``ENABLE_PROFILING``, ``PROFILING_SQL_TRACKING``, ``METRICS_ENABLED``,
  ``API_METRICS_ENABLED``, ``SECURITY_METRICS_ENABLED`` and
  ``METRICS_PROMETHEUS_ENDPOINT_ENABLED``.
* ``DRF_LOGGER_RECOVERY_ENABLED``.
* The switches in ``DRF_API_LOGGER_SECURITY_ACTOR_TRACKING`` are ``enabled``,
  ``include_user_id``, ``include_ip`` and ``include_user_agent_family``.
* The switches in ``DRF_API_LOGGER_SECURITY_BODY_INSPECTION`` are ``enabled``,
  ``inspect_request_body`` and ``inspect_response_body``.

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
A temporary thread-start failure at Django startup leaves database records
queued. If the supervisor is also unavailable, a later enqueue can restart
it after a one-second cooldown. Failed replacement attempts consume the
three-attempt budget. Monitor ``thread_start_failures``, ``worker_restarts``,
``queue_backlog`` and ``failed_insert_count``. An interrupted database write
is counted as uncertain even if the database committed it before the thread exited.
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

Version 1.5.0 ships the Django middleware and the Flask and FastAPI adapters in
the same wheel and source distribution. Existing Django deployments use their
usual ``drf_api_logger`` imports. Flask and FastAPI applications import
``instrument`` from ``api_logger`` and call it with their application instance.

If you manually installed the unpublished ``drf-api-logger-core`` preview,
remove it before installing the release. Both provide the ``api_logger`` module.

.. code-block:: bash

   python -m pip uninstall drf-api-logger-core
   python -m pip install --upgrade drf-api-logger

If you had already installed both distributions at version 1.5.0, restore the
shared module after removal with ``python -m pip install --force-reinstall
--no-deps drf-api-logger==1.5.0``.

No schema migration is involved. Reverting the adapter/helper integration and
optional settings returns to the prior Django release behavior. Do not transfer
Django settings wholesale into ``LoggerConfig``: the new API has strict finite
limits, different events, declarative-only policies and explicit capabilities.
Database storage, admin, SQL profiling, Prometheus and security signals remain
native Django capabilities, not implied Flask/FastAPI feature parity.
