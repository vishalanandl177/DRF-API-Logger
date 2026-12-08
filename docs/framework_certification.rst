DRF, Flask and FastAPI certification
====================================

DRF, Flask and FastAPI share release version 1.5.0. On December 8, 2026,
all 666 framework and flag checks passed. For Flask and FastAPI, throughput,
HTTP latency and event-loop delay are reported for capacity planning. Release
checks still cover application responses, masking, queue bounds, delivery and
recovery from output failures. Native Django retains its compatibility checks.

Flag behavior
-------------

Each of the 222 settings, nested options, enum values and integration entries
has a test on each framework. DRF uses its native Django settings. Flask and
FastAPI use the core's ``LoggerConfig``. An unsupported option must be rejected.

=====================  =================  ============================
Framework              Behavior verified  Unsupported options rejected
=====================  =================  ============================
Django REST Framework                152                            70
Flask                                 75                           147
FastAPI                               75                           147
=====================  =================  ============================

Across 18 installed Windows and Linux environments, 20,184 tests passed. All six
Windows fork skips passed in their matching Linux environments.

The 1.5.0 release wheels also passed real-server checks on Windows and Linux,
including Django WSGI and ASGI, Flask, FastAPI and forked workers. In a separate
7,800-request fault test, Flask and FastAPI preserved HTTP responses through
slow, failed and blocked outputs and resumed delivery after recovery. A native
Django upgrade from 1.4.1 retained the existing SQLite log row with no pending
migrations.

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
At saturation, FastAPI's tiny GET p95 rose from 1.26 ms to 1.59 ms. Its p99
event-loop delay also increased. Several slow or failing output runs increased
application latency. The core stayed within its tested queue budget and resumed
delivery after faults. Size deployments against their own latency and capacity
requirements. These results cover the reference host and workloads above.

Against published DRF API Logger 1.4.1, native signal logging passed its
migration limits on WSGI and ASGI. SQLite logging passed on WSGI. Its initial
ASGI comparison was inconclusive. A separate two-million-request ASGI check
passed the throughput and latency limits and recorded every expected insert.
The legacy Django queue remains unbounded by default. Applications can opt into
``DRF_LOGGER_QUEUE_MAX_BYTES``.

For commands to rerun the flag tests and benchmarks, see :doc:`developer_testing`.
