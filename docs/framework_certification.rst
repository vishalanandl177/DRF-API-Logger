DRF, Flask and FastAPI certification
====================================

.. meta::
   :description: Review versioned DRF, Flask and FastAPI compatibility results, unsupported options and measured throughput and latency for API request logging.

DRF, Flask and FastAPI share the ``drf-api-logger`` distribution from 1.5.0.
On December 9, 2026, all 666 framework and flag checks passed on both Windows
and Linux. For Flask and FastAPI, throughput, HTTP latency and event-loop delay
are reported for capacity planning. Release
checks still cover application responses, masking, queue bounds, delivery and
recovery from output failures. Native Django retains its compatibility checks.

Flag behavior
-------------

The 1.5.0 certification tested each of the 222 settings, nested options, enum
values and integration entries on all three frameworks. DRF uses its native Django settings. Flask and
FastAPI use the core's ``LoggerConfig``. An unsupported option must be rejected.

=====================  =================  ============================
Framework              Behavior verified  Unsupported options rejected
=====================  =================  ============================
Django REST Framework                152                            70
Flask                                 75                           147
FastAPI                               75                           147
=====================  =================  ============================

Request data and output
-----------------------

.. list-table::
   :header-rows: 1
   :widths: 23 38 39

   * - Feature
     - Django REST Framework
     - Flask and FastAPI
   * - URLs and queries
     - Configurable URL or path with sensitive query values masked
     - Matched route template when available. Masked query capture is opt-in.
   * - Client IP
     - First forwarded address, falling back to the peer address
     - Peer address, opt-in
   * - Headers and bodies
     - Request headers and supported JSON or text bodies
     - Request and response headers or complete JSON bodies, opt-in and size-limited
   * - Endpoint policy and sampling
     - Rules or Python callbacks. Sampling applies to profiling.
     - Rules by method or path. Sampling applies to log events.
   * - Delivery
     - Database batches and synchronous signal listeners
     - JSON to stdout, Python logger or a worker callback
   * - Metrics and monitoring
     - Optional aggregate API metrics, Prometheus exporter, security signals,
       OpenTelemetry and Sentry helpers
     - Per-request timing and delivery counters

Real-server checks
------------------

The December 8 certificate recorded 20,184 passing test executions across 18
installed environments. The December 9 CI run recorded 20,232 passes across
the same matrix, including 1,541 tests in each native Django environment.
Both runs skipped six fork tests on Windows. Those tests passed on Linux.
See the `December 8 certificate`_ and the `December 9 CI run`_.

Django WSGI, Django ASGI, Flask and FastAPI passed real-server checks on both
platforms. Linux also passed the two-worker fork check. A native Django
upgrade from 1.4.1 retained the existing SQLite log row with no pending
migrations.

In a separate local Windows fault test, Flask and FastAPI each served 3,900 measured
requests. Of the 7,800 requests, 4,800 ran in phases that injected slow,
failing or blocked output, or worker exit. The other 3,000 ran during healthy
baseline and recovery phases. All measured responses had the expected status
and body. Both adapters delivered events again during recovery.

Application performance
-----------------------

The December 8 reference benchmark compared metadata logging with the same
application running without instrumentation at saturation. Each run served
100,000 requests per configuration. The table shows the mean percentage loss
across five paired runs for each workload.

===========  ========================  ==============================
Framework    Tiny GET throughput loss  1 KiB JSON POST throughput loss
===========  ========================  ==============================
Flask                          26.47%                          22.00%
FastAPI                        20.24%                          16.21%
===========  ========================  ==============================

Across the individual pairs, the largest observed throughput losses were
29.25% on Flask and 22.26% on FastAPI, both for tiny GETs. At fixed load,
Flask sustained 1,800 requests/s and FastAPI sustained 2,500. At saturation,
the median of FastAPI's five tiny GET p95 latencies rose from 1.26 ms to
1.59 ms. Its p99 event-loop delay also increased.

The historical assessment failed its 5% metadata throughput-loss limit on
both frameworks and its latency limits in several FastAPI output-failure
scenarios. Its bounded-memory checks passed. These results cover the
reference host and workloads above. See the `raw timing results`_ and the
`historical performance assessment`_.

Against published DRF API Logger 1.4.1, native signal logging passed its
migration limits on WSGI and ASGI. SQLite logging passed on WSGI. Its initial
ASGI comparison was inconclusive. A separate two-million-request ASGI check
passed the throughput and latency limits and recorded all 2,010,000 expected
inserts, including warmup requests. See the `SQLite crossover results`_.
The legacy Django queue remains unbounded by default. Applications can opt into
``DRF_LOGGER_QUEUE_MAX_BYTES``.

For commands to rerun the flag tests and benchmarks, see :doc:`developer_testing`.

.. _December 8 certificate: https://github.com/vishalanandl177/DRF-API-Logger/blob/d15eeb8a9d57f2081e223446421cd6d25adacda3/docs/validation/flag-verification/2026-12-08-1c2966ce/functional-certificate.json
.. _December 9 CI run: https://github.com/vishalanandl177/DRF-API-Logger/actions/runs/48234126634
.. _raw timing results: https://github.com/vishalanandl177/DRF-API-Logger/blob/d15eeb8a9d57f2081e223446421cd6d25adacda3/docs/validation/flag-verification/2026-12-08-1c2966ce/release/timing-evidence.zip
.. _historical performance assessment: https://github.com/vishalanandl177/DRF-API-Logger/blob/d15eeb8a9d57f2081e223446421cd6d25adacda3/docs/validation/flag-verification/2026-12-08-1c2966ce/release/summary.json
.. _SQLite crossover results: https://github.com/vishalanandl177/DRF-API-Logger/tree/d15eeb8a9d57f2081e223446421cd6d25adacda3/docs/validation/flag-verification/2026-12-08-1c2966ce/native-database-supplement
