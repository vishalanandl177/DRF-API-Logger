DRF, Flask and FastAPI certification
====================================

On December 8, 2026, all 666 framework and flag checks passed. The universal
preview failed its release requirement of at most 5% throughput loss with
metadata logging enabled at saturation.

Flag behavior
-------------

Each of the 222 settings, nested options, enum values and integration entries
has a test on each framework. DRF uses its native Django settings. Flask and
FastAPI use the preview's ``LoggerConfig``. An unsupported option must be rejected.

=====================  =================  ============================
Framework              Behavior verified  Unsupported options rejected
=====================  =================  ============================
Django REST Framework                152                            70
Flask                                 75                           147
FastAPI                               75                           147
=====================  =================  ============================

Across 18 installed Windows and Linux environments, 20,184 tests passed. All six
Windows fork skips passed in their matching Linux environments.

Application performance
-----------------------

Five paired runs of 100,000 requests per configuration compared metadata logging
with the same application running without instrumentation.

===========  ========================  ==============================
Framework    Tiny GET throughput loss  1 KiB JSON POST throughput loss
===========  ========================  ==============================
Flask                          26.47%                          22.00%
FastAPI                        20.24%                          16.21%
===========  ========================  ==============================

At fixed load, Flask sustained 1,800 requests/s and FastAPI sustained 2,500.
Their latency results were inconclusive at those rates. Slow or failing output
handlers exceeded latency limits in several saturation tests. The universal
queue stayed within its tested memory budget and resumed delivery after faults.

Against published DRF API Logger 1.4.1, native signal logging passed its
migration limits on WSGI and ASGI. SQLite logging passed on WSGI. Its initial
ASGI comparison was inconclusive. A separate two-million-request ASGI check
passed the throughput and latency limits and recorded every expected insert.
The legacy Django queue remains unbounded by default. Applications can opt into
``DRF_LOGGER_QUEUE_MAX_BYTES``.

For commands to rerun the flag tests and benchmarks, see :doc:`developer_testing`.
