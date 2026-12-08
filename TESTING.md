# Testing Guide for DRF API Logger

This guide covers package development and user integration checks for DRF API Logger.

## Supported Test Matrix

The release workflow tests representative combinations:

- Python 3.10 with Django 4.2 and DRF 3.16
- Python 3.11 with Django 4.2 and DRF 3.16
- Python 3.12 with Django 5.2 and DRF 3.16
- Python 3.13 with Django 6.0 and DRF 3.17

Package metadata requires Python 3.10+, Django 4.2+, and Django REST Framework 3.16+.
The matrix is representative coverage, not the complete Django 4.2+ support list.

## Development Setup

```bash
git clone https://github.com/vishalanandl177/DRF-API-Logger.git
cd DRF-API-Logger
python -m venv .venv
.venv\Scripts\activate  # Windows
# source .venv/bin/activate  # macOS/Linux
python -m pip install -r requirements-dev.txt
```

## Core Commands

```bash
# Fast core smoke tests
python test_runner_simple.py

# Full Django test suite
python -m django test tests --settings=tests.test_settings --verbosity=1

# Metrics and security signal tests
python -m django test tests.test_metrics --settings=tests.test_settings --verbosity=2

# Coverage
coverage run --source=drf_api_logger -m django test tests --settings=tests.test_settings --verbosity=1
coverage report

# Supported dependency matrix
tox

# Package build and metadata checks
python -m build --sdist --wheel
python -m twine check dist/*
```

If `make` is available, the same flows are exposed as:

```bash
make install-dev
make test-core
make test
make coverage
make build
make check-package
```

## Test Organization

- `tests/test_utils.py`: headers, client IP detection, masking, and settings helpers.
- `tests/test_middleware.py`: request/response logging, filtering, tracing, body limits, and content types.
- `tests/test_asgi_middleware.py`: ASGI middleware capability, AsyncClient integration, async signal/database logging, queue failure isolation, and concurrent context isolation.
- `tests/test_models.py`: model fields, admin display, filters, and CSV export.
- `tests/test_signals.py`: event listeners, background queue behavior, app startup, and worker stats.
- `tests/test_logging_regressions.py`: compound and encoded credential masking, sync/async signal and database payloads, persisted redaction, repeated database failures, recovery, safe error reporting, and shutdown. Real-worker tests capture uncaught thread exceptions and fail if the worker dies or cannot insert a later batch.
- `tests/test_diagnostics.py`: production doctor checks for logging mode, database readiness, queue status, payload limits, masking, and profiling risk.
- `tests/test_observability.py`: dependency-free Prometheus, OpenTelemetry, and Sentry helper behavior.
- `tests/test_metrics.py`: optional metrics settings, safe labels, no-op recorder, system checks, middleware metrics hooks, queue metrics, security signals, and endpoint safety.
- `tests/test_policy.py`: logging policy decisions, endpoint rules, callable overrides, extra mask keys, and safe failure behavior.
- `tests/test_profiling.py`: profiling settings, SQL tracking, admin diagnosis, and nullable profiling fields.
- `tests/test_backward_compat.py`: default behavior when profiling is disabled.
- `tests/test_integration.py`: end-to-end middleware, signal, database, and workflow coverage.
- `tests/test_management_commands.py`: retention command validation, dry-run behavior, and batched deletion.

## User Integration Test

Applications can verify signal-based logging without waiting for background database writes:

```python
from django.test import TestCase
from django.test.utils import override_settings
from rest_framework.test import APIClient

from drf_api_logger import API_LOGGER_SIGNAL


class APILoggingTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.api_logs = []

        def listener(**kwargs):
            self.api_logs.append(kwargs)

        self.listener = listener

    @override_settings(DRF_API_LOGGER_SIGNAL=True, DRF_API_LOGGER_DATABASE=False)
    def test_get_request_logged(self):
        API_LOGGER_SIGNAL.listen += self.listener
        try:
            response = self.client.get('/api/users/')

            self.assertEqual(len(self.api_logs), 1)
            log = self.api_logs[0]
            self.assertEqual(log['method'], 'GET')
            self.assertEqual(log['status_code'], response.status_code)
            self.assertIn('/api/users/', log['api'])
        finally:
            API_LOGGER_SIGNAL.listen -= self.listener
```

## Production Operations Checks

Retention command:

```bash
python manage.py prune_api_logs --days 30 --dry-run
python manage.py prune_api_logs --days 30 --batch-size 1000
```

Production diagnostics:

```bash
python manage.py drf_api_logger_doctor
python manage.py drf_api_logger_doctor --format json
python manage.py drf_api_logger_doctor --fail-level warning
```

Queue health check:

```python
from drf_api_logger.apps import LOGGER_THREAD

status = LOGGER_THREAD.get_status() if LOGGER_THREAD else {"enabled": False}
```

Monitor `queue_backlog`, `dropped_count`, and `failed_insert_count` in production.

## Contribution Expectations

The universal preview has independent tests and artifacts:

```bash
python -m pip install ./packages/api-logger Flask FastAPI httpx
python -m unittest discover -s packages/api-logger/tests -q
tox -e universal-min,universal-current,universal-core
python -m build ./packages/api-logger --outdir dist-universal
python -m build . --outdir dist-django
python -m twine check dist-universal/* dist-django/*
```

`tests/flag_contracts.json` inventories all legacy settings;
`packages/api-logger/tests/flag_contracts.json` inventories universal options.
Inventory tests detect new names without contracts; they do not replace behavioral
tests. The core-only tox environment has no framework dependencies. Linux CI
exercises fork behavior; a Windows skip is not fork validation.

### Traceable flag evidence

Install the optional Prometheus client for native metric export tests. It is a
development dependency, not a new mandatory runtime dependency. Install the local
universal package plus Flask/FastAPI/httpx for adapter tests.

```bash
python scripts/verify_flags.py --suite native --output build/flag-results/native.json
python scripts/verify_flags.py --suite universal --output build/flag-results/universal.json --allow-windows-fork-skip
python scripts/verify_flags.py --suite core --output build/flag-results/core.json --allow-windows-fork-skip
python scripts/report_flags.py build/flag-results/native.json build/flag-results/universal.json --output build/flag-matrix
```

The report command exits nonzero while contracts are incomplete. Its JSON and CSV
distinguish unsupported-option rejection, local behavioral verification, failures,
and missing evidence. Missing exact test IDs, setup errors, failed subtests,
duplicate IDs, and source/test/manifest hash mismatches cannot count as passes.
The Windows option permits only the named POSIX-fork skip; it remains recorded as
skipped. Linux must execute that test. `--allow-platform-skips` is for development
diagnostics only and never changes recorded outcomes.

The five native tox environments, universal minimum/current environments,
framework-free core, and `standalone-native` emit results under
`build/flag-results`. All nine run on Windows and Linux. Tox imports runtime
packages from the installed distributions before exposing checkout tests and
verifies their Python files match the checkout. The standalone environment
checks real DRF responses, masking, tracing, status policy, assets and migrations
without installing the universal core.

The workflow requires every interpreter, runs actual server protocol checks on
both OSes, and joins all environment artifacts with `--require-platforms`.
It preserves source line endings so cross-platform hashes are comparable.
The only permitted Windows skip is the POSIX fork case, with passing evidence
required from its matching Linux environment. Configuring CI does not establish
that a remote workflow has run; the report records local execution separately.

To deliberately refresh case references after adding or renaming tests, run
`python scripts/refresh_flag_contracts.py` in the full development environment and
review the native, universal, integration and interaction manifest diffs. This
records test declarations, not passing results.
Then rerun verification; earlier artifacts have stale contract/harness hashes.

The universal interaction suite uses 65 deterministic configurations for all 41
options, with two documented representative values each. It checks every permitted
pair, excluding logging context enabled with correlation disabled. This supplements
individual flag tests and does not exhaust numeric values, arbitrary callbacks,
overload schedules, or all higher-order combinations.

The native interaction suite includes all 50 settings in a deterministic binary
covering array, plus admitted-request rows that prevent filters from hiding
other enabled features. It runs 128 configurations through each native protocol.
`verification/interaction_contracts.json` records selected values and exact test
IDs. The detect-only security mode is a fixed factor, not two distinct behaviors.

Run the standalone real-server checks in an environment containing both local
distributions, Django/DRF, Flask, FastAPI, Uvicorn and psutil:

```bash
python scripts/certify_protocols.py --output build/protocols.json
```

This checks Django WSGI/ASGI, Flask WSGI and FastAPI ASGI over loopback HTTP,
including file transfer, SSE, disconnects, application errors, 404/405 responses,
masking and orderly shutdown. Linux also verifies a two-worker forked server.
FastAPI background failure must preserve the completed response and produce a
separate diagnostic. Every child has an external deadline and cleanup.

Attach a reference benchmark to the flag report with
`--performance path/to/benchmark.json`. The reporter validates the benchmark's
source and harness hashes and evaluates paired throughput, p95/p99 and event-loop
limits using conservative confidence intervals. Missing, noisy or lossy evidence
cannot pass. The command's exit status gates flag contracts and, when requested,
platforms; inspect `performance_acceptance` and `release_accepted` separately.

`scripts/benchmark_universal.py` measures local CPU-path overhead.
`scripts/benchmark_universal_server.py` measures paired real HTTP workloads.
`scripts/stress_universal_memory.py` exercises a blocked sink and bounded shutdown.
These use synthetic data. Review throughput, errors, drops and memory alongside
latency. See the implementation evidence for measured results and open gates;
passing unit tests does not establish the performance contract.

`scripts/benchmark_frameworks.py` exercises real Django/DRF, Flask, and FastAPI
HTTP endpoints, checking response contents, delivery counters, CPU, latency,
memory, and synthetic output faults. See the
[framework benchmark report](docs/benchmarks/2026-12-02-certification.md)
for configurations, commands, raw results, and known environment limitations.
The [December 3 assessment](docs/benchmarks/2026-12-03-certification.md) records
the current source fingerprint, saturation measurements and per-option costs.
Run `scripts/report_profile_costs.py MATRIX WSGI_PROFILES ASGI_PROFILES --output DIRECTORY`
to join the behavior matrix to the measured profiles. The lookup identifies
nested settings covered by parent profiles and gives both native protocols.

To check the saturation, moderate-load and equivalent-mode migration timing
gates against the current checkout, run:

```bash
python scripts/assess_reference_performance.py --directory build --reference-revision 835dfbc3ac7364429c2a8c554c05ce14b48f6a86 --output build/timing-assessment.json
```

The command exits nonzero when a required timing group fails, is inconclusive,
or lacks matching source and harness evidence. The JSON contains per-scenario
intervals and reasons for missing evidence.
It uses disposable loopback servers and temporary SQLite databases. Benchmark
dependencies and CPU affinity must be configured for the machine running it.

`scripts/benchmark_native_migration.py` exports a recorded Git revision into a
temporary directory and compares it with the candidate using identical Django
settings, dependencies, HTTP servers and checked responses. Its default covers
signal metadata under WSGI and ASGI with tiny and 1 KiB payloads. Use
`--mode database --workloads json1k` for the separate real-SQLite comparison.
Record `--reference-revision` explicitly. Five paired runs of 100,000 requests
are required; a short pilot is only a harness check.

For moderate offered load, use `benchmark_frameworks.py --suite moderate --rps N`
with a rate chosen before the candidate run and below baseline saturation.
Keep the same rate for baseline, metadata and capture. The moderate assessor
uses scheduled p95/p99, including client-side waiting, and rejects mismatched
rates or a baseline that cannot sustain 95% of the offered load. These results
do not replace the peak-throughput gate. Additional declared repetitions are
included in the assessment; missing pairs and invalid timings cannot pass.

`scripts/profile_capture_resources.py calibrate --output build/capture-budgets.json`
freezes a standard-library parsing reference before measuring the shared capture
core with `measure --budgets build/capture-budgets.json --output build/capture-resources.json`.
Calibration output cannot be overwritten. The fixed rules, fixtures and harness
hash are validated before measurement. This envelope covers logger capture CPU
and transient allocations, not application buffers or total process RSS.

`scripts/profile_flag_costs.py --output build/flag-costs.json` records one active
configuration for every supported top-level flag and separate baselines. Run it
again with `--frameworks django --django-protocol asgi` for native ASGI. These
whole-server CPU/RSS and allocation profiles are diagnostics, not equivalent
feature parity or exhaustive timing of every value/combination.
`scripts/profile_callback_isolation.py --output build/callback-costs.json` exposes
the scheduling effects of fixed-duration CPU-bound and GIL-holding callbacks.
Do not run benchmarks concurrently with test suites or builds.

- Add or update tests for every behavior change.
- Watch new tests fail before implementing behavior.
- Observability integrations must keep optional third-party packages out of install requirements and must not export headers, bodies, secrets, or high-cardinality IDs as metrics labels.
- First-party metrics must stay disabled by default, keep Prometheus optional, reject unsafe labels, and keep security signals detect-only.
- Keep tests deterministic and isolated.
- Clean up signal listeners in `finally` blocks.
- Use real Django/DRF behavior where practical.
- Update README and `docs/` when settings, support policy, security posture, or operational behavior changes.
