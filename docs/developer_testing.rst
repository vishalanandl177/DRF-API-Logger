Developer Testing Guide
=======================

Use this guide when contributing to DRF API Logger.

Setup
-----

.. code-block:: bash

   git clone https://github.com/vishalanandl177/DRF-API-Logger.git
   cd DRF-API-Logger
   python -m venv .venv

On Windows:

.. code-block:: powershell

   .venv\Scripts\activate
   python -m pip install -r requirements-dev.txt

On macOS or Linux:

.. code-block:: bash

   source .venv/bin/activate
   python -m pip install -r requirements-dev.txt

Required Checks
---------------

Run the fast smoke suite:

.. code-block:: bash

   python test_runner_simple.py

Run the full Django suite:

.. code-block:: bash

   python -m django test tests --settings=tests.test_settings --verbosity=1

Run the metrics and security signal tests:

.. code-block:: bash

   python -m django test tests.test_metrics --settings=tests.test_settings --verbosity=2

Run coverage:

.. code-block:: bash

   coverage run --source=drf_api_logger -m django test tests --settings=tests.test_settings --verbosity=1
   coverage report

Run the dependency matrix:

.. code-block:: bash

   tox

Build and validate package metadata:

.. code-block:: bash

   python -m build --sdist --wheel
   python -m twine check dist/*

Test Matrix
-----------

The CI workflow tests representative supported combinations:

- Python 3.10, Django 4.2, DRF 3.16
- Python 3.11, Django 4.2, DRF 3.16
- Python 3.12, Django 5.2, DRF 3.16
- Python 3.13, Django 6.0, DRF 3.17
- Python 3.13, Django 6.1, DRF 3.18

This matrix is representative coverage, not the complete Django 4.2+ support
list.

Coverage Expectations
---------------------

Add or update tests for every behavior change. Cover the touched surface:

- Middleware request and response behavior.
- ASGI middleware behavior through direct async calls and Django ``AsyncClient``.
- Sensitive data masking in bodies, responses, headers, and URL query
  parameters.
- Signal listener behavior and exception isolation.
- Observability helper behavior for Prometheus labels, OpenTelemetry span
  attributes, Sentry context, optional dependency safety, and high-cardinality
  label prevention.
- First-party metrics behavior for safe labels, optional Prometheus dependency,
  no-op disabled mode, system checks, middleware hooks, queue metrics, security
  signals, and internal endpoint safety.
- Policy gate behavior for full log drops, metadata-only logging, extra mask
  keys, signal/export gating, safe failures, and default backward compatibility.
- Production diagnostics and doctor command behavior, including JSON output,
  fail-level behavior, database readiness, queue health, payload limits,
  masking, and profiling risk.
- Background queue flushing, stats, shutdown, and database alias handling.
- Credential and worker regression tests in ``tests/test_logging_regressions.py``:
  encoded and compound keys, sync/async output redaction, persisted values,
  repeated database failures, recovery, safe error reporting, and shutdown.
  Real-worker tests capture uncaught thread exceptions and require the worker
  to remain alive and successfully insert a later batch.
- Admin display, filters, CSV export, and profiling diagnosis.
- Management commands such as ``prune_api_logs``.
- Backward compatibility for defaults and payloads.

ASGI Checks
-----------

Run the ASGI-specific middleware tests when touching middleware, correlation,
queueing, profiling, or request/response capture:

.. code-block:: bash

   python -m django test tests.test_asgi_middleware --settings=tests.test_settings --verbosity=2

These tests cover ``AsyncClient`` integration, concurrent ``contextvars``
isolation, async database enqueue behavior, and queue failure isolation.

For SCRUM-13-style release evidence, measure sync and ASGI overhead against the
demo project:

.. code-block:: powershell

   $env:PYTHONPATH='J:\projects\DRF-API-Logger'
   & 'J:\projects\drf-demo\venv\Scripts\python.exe' J:\projects\DRF-API-Logger\scripts\measure_asgi_overhead.py --settings config.settings --path /api/echo/ --requests 100 --concurrency 10

Operational Test Surfaces
-------------------------

Retention command:

.. code-block:: bash

   python manage.py prune_api_logs --days 30 --dry-run
   python manage.py prune_api_logs --days 30 --batch-size 1000

Production diagnostics:

.. code-block:: bash

   python manage.py drf_api_logger_doctor
   python manage.py drf_api_logger_doctor --format json
   python manage.py drf_api_logger_doctor --fail-level warning

Queue health:

.. code-block:: python

   from drf_api_logger.apps import LOGGER_THREAD

   status = LOGGER_THREAD.get_status() if LOGGER_THREAD else {"enabled": False}

Review Gates
------------

The repository's ``scripts/benchmark_frameworks.py`` runs real HTTP workloads
against Django/DRF, Flask, and FastAPI, including healthy, slow, failed, and
blocked outputs. The report at
``docs/benchmarks/2026-12-02-certification.md`` records configurations,
reproduction commands, raw measurements, and limitations. Flask and FastAPI use
the local universal preview. Do not infer release acceptance from a short local
benchmark or compare raw throughput across different server configurations.

The December 3 assessment in ``docs/benchmarks/2026-12-03-certification.md``
records the updated saturation results. ``scripts/report_profile_costs.py``
joins each matrix entry to its applicable measured option profiles. Outputs
live under ``docs/validation/flag-verification/`` as ``behavior-and-cost.csv``
and ``profile-costs.csv``.

Use ``scripts/benchmark_native_migration.py`` for the separate identical-settings
comparison against an explicitly recorded Git revision. Its default signal
comparison covers WSGI and ASGI; ``--mode database --workloads json1k`` measures
real SQLite storage separately. Each accepted latency scenario requires five
paired 100,000-request repetitions. Moderate-load comparisons must include
scheduled request waiting in p95/p99 and cannot replace the peak-throughput gate.

``scripts/profile_capture_resources.py`` freezes a standard-library calibration
before measuring the shared capture core against fixed CPU/allocation formulas.
``scripts/profile_flag_costs.py`` measures one active configuration per supported
top-level flag, with separate native WSGI and ASGI runs. These whole-server
profiles are diagnostic and do not certify every combination's timing.
``scripts/profile_callback_isolation.py`` measures CPU-bound and GIL-holding
callbacks; bounded thread delivery does not guarantee their scheduling isolation.
See ``TESTING.md`` for commands and scope restrictions.

For universal development, use ``tox -e universal-min,universal-current,universal-core``
and the commands in ``TESTING.md``. The native Django matrix also installs the
local core artifact to test the optional compatibility bridge. Separately verify
the standalone Django wheel without the core installed. Universal fork tests
run on Linux CI; Windows skips do not prove fork support. The flag inventories
detect missing contracts but do not certify all behavioral combinations.

``scripts/verify_flags.py`` emits exact test and subtest outcomes with runtime,
dependency and source/test/contract hashes. ``scripts/report_flags.py`` joins them
to the native, universal and integration manifests and exits nonzero for
incomplete local contracts. The interaction manifest freezes each covering-array
case and selected values. ``--require-platforms`` also requires all nine
installed-package environments on both Windows and Linux, including the native
distribution without the optional core. ``--performance`` attaches source-checked
reference measurements without treating functional passes as performance passes.
See ``TESTING.md`` for commands and
``docs/validation/flag-verification/README.md`` for current evidence. Behavioral,
platform, and performance acceptance are separate. Unsupported-option rejection
does not mean that the feature is implemented in that framework.

``scripts/certify_protocols.py`` runs disposable real servers and checks file
transfer, SSE, disconnects, error responses, masking and orderly shutdown on both
OSes, plus Linux forked workers and FastAPI background failure. The latest
reference benchmark completed 9 million HTTP requests, but the 5% universal
metadata throughput-loss gate failed. The current report retains this blocker.

Real Prometheus export tests require the optional ``prometheus-client`` development
dependency. A test for a missing optional dependency must simulate absence and must
not depend on whether another test imported the installed module.

Before a pull request is ready:

- Confirm tests pass locally.
- Confirm package metadata builds and passes ``twine check``.
- Confirm README and ``docs/`` are updated together for behavior, settings,
  support policy, security posture, or operational guidance changes.
- Confirm no generated artifacts are staged.
