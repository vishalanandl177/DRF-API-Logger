# Verify every logger flag across Django/DRF, Flask, and FastAPI

Status updated 2026-12-02: all 666 enumerated framework/contract cells and all
18 required installed-package environments pass. Real-server protocol checks
also pass. The full 9-million-request reference fails the retained performance
gate; other resource-profile gates remain open. See the
[current assessment](../validation/flag-verification/README.md). Functional
completion does not establish full release certification.

## Objective and support boundary

Produce traceable evidence for every public setting, nested configuration key,
and integration option on all three frameworks. A supported option must have
observable behavioral proof. An unsupported option must have a tested rejection
at the applicable public logger configuration boundary. No blank matrix cells or
silent reinterpretation of settings are acceptable.

Preserve the previously agreed framework support model:

| Configuration surface | Django/DRF | Flask | FastAPI |
| --- | --- | --- | --- |
| Native `DRF_API_LOGGER_*` / `DRF_LOGGER_*` | Native behavior and compatibility | Reject when supplied as universal logger options | Reject when supplied as universal logger options |
| Universal `LoggerConfig` | Explicit config rejected by native Django integration | Verify supported behavior through Flask | Verify supported behavior through FastAPI |
| `instrument()` discovery and integration arguments | Select/validate native WSGI or ASGI integration | Select Flask WSGI integration | Select FastAPI ASGI integration |

This verifies support boundaries; it does not add Django database/admin/ORM
profiling/Prometheus/security integrations to Flask or FastAPI. Conceptually
similar options are compared only where semantics are intentionally equivalent.

Framework self-discovery does not imply discovery or translation of every setting
in the application's environment. Test the documented logger entry points:
native Django settings, `LoggerConfig(...)`, and `instrument(...)`. Merely placing
an arbitrary `DRF_*` key in Flask's unrelated `app.config` is not currently a
logger input. Document this distinction and test that it cannot silently enable
a claimed feature. If configuration ingestion or misplaced-setting diagnostics
are added later, treat them as separate behavior changes with their own tests.

## Current evidence and gaps

The current checkout has 50 entries in
[`tests/flag_contracts.json`](../../tests/flag_contracts.json) and 41 fields in
[`LoggerConfig`](../../packages/api-logger/src/api_logger/config.py), represented
in the [universal inventory](../../packages/api-logger/tests/flag_contracts.json).
The [planning matrix](2026-11-30-all-framework-flag-matrix.csv) seeds all 91
top-level names and 273 framework cells. Every cell is initially `unverified`;
expected support is not a passing test result. Nested and integration rows are
added during the first implementation stage, so 273 is not the final case count.

Observed gaps to address first:

- Native inventory discovery collects matching string constants and verifies
  referenced test files exist. It neither proves settings-read completeness nor
  binds flags to individual behavioral assertions.
- Universal inventory checks field/default equality and includes useful common
  behavior tests. These do not prove every field through both real adapters.
- Some native inventory descriptions are stale: tracing callback import/header
  handling and histogram validation descriptions predate the regression fixes
  in `tests/test_universal_prerequisites.py`. Reconcile source, documentation,
  and test evidence before using those descriptions as expected behavior.
- Dictionary-valued policy/security settings require individually identified
  nested cases. A parent-setting row alone cannot certify its children.
- The [framework benchmarks](../benchmarks/2026-11-30-framework-analysis.md)
  exercised selected combinations. They are performance/fault evidence, not a
  complete flag certification; noisy Windows WSGI results cannot resolve tight
  acceptance thresholds.

## Stage 1 - Reconcile the inventory and freeze the contracts

Extend the existing manifests rather than introduce a competing authoritative
inventory. Add a combined report generator that reads them. Discover settings
reads through AST analysis of `settings.NAME`, `getattr`, `hasattr`, helper
accessors, and registration tables. Match dataclass fields and policy schemas.
List dynamic accesses and exclusions explicitly for manual review. Cross-check
README, Sphinx docs, examples, callback return schemas, and constructor arguments.

Give each contract a stable ID and these fields:

- Public name/path, namespace, source references, documented versus observed
  behavior, and compatibility decision if they disagree.
- Default, accepted types/values, units, boundary behavior, normalization,
  rejection/fallback mechanism, prerequisites, and evaluation lifetime.
- Framework/protocol support, affected sinks, output expectations, and work that
  must not occur when disabled or filtered.
- Exact test identifiers and parameter/subtest IDs, required environments,
  performance profile, and interaction coverage.
- Separate execution evidence: source hash, environment/dependency versions,
  outcome, artifact path, and reason for failure, skip, or missing evidence.

Do not change a documented valid default to make strict universal validation fit
legacy Django. Characterize undocumented invalid inputs, record discrepancies,
and isolate any proposed behavior fix from test expansion.

Expand at least these nested surfaces into individual rows:

| Surface | Required individual keys/cases |
| --- | --- |
| Native policy | `default`, `rules`; decisions `log`, `database`, `signal`, `headers`, `request_body`, `response_body`, `mask_keys`, `reason`, `policy_error`; each decision in default and matching-rule positions |
| Native policy selectors | Singular/plural forms of `route`, `url_name`, `namespace`, `app_name`, `view_name`, `method`, `status_code`, `status_class`, plus `path_prefix` |
| Universal policy | `default`, `rules`, rule `match`/`set`; decisions `log`, `headers`, `request_body`, `response_body`, `query`, `client_ip`, `mask_keys`, `reason`; defaults and rule overrides |
| Universal selectors | `method`, `methods`, `route`, `routes`, `path_prefix`, `status_code`, `status_codes`, `status_class`, `status_classes`; empty rules, ordered matches, selector/rule count and length limits |
| Security actor tracking | `enabled`, `strategy`, `include_user_id`, `include_ip`, `include_user_agent_family` |
| Security body inspection | `enabled`, `max_body_bytes`, `inspect_request_body`, `inspect_response_body` |
| Security rule groups | `auth_abuse`, `token_abuse`, `route_scan`, `admin_probe`, `object_id_enumeration`, `payload_attack_patterns`, `resource_abuse`, `data_exfiltration`, `business_logic_hooks` |
| Security callback result | `actor_type`, `business_action`, `resource_type`, `flow_name`, `is_sensitive_route`; rejected/ignored extra values according to native contract |
| Collection/enum settings | Each allowed metrics group, exporter, label, path mode and security strategy/mode; empty/unknown/duplicate values and documented fallback |
| Integration API | `framework`, `protocol`, `config`, `sink`; auto/explicit/mismatched values; application factories, wrappers, repeated calls, shutdown and async shutdown |

Exit: every discovered setting/key has a reviewed contract or an explicit
internal-only exclusion. No unexplained source/docs/manifest discrepancy remains.

## Stage 2 - Build an executable evidence matrix

Extend the existing unittest suites and add shared scenario fixtures. Use native
Django WSGI and ASGI apps with DRF routes, actual Flask apps, and actual FastAPI
apps. Core-only tests remain valuable but cannot count as adapter verification.

For every supported flag, require:

1. Omitted/default value and explicit default agree where the contract says so.
2. Enabled/non-default behavior changes the expected event, sink operation,
   header, database row, metric, or lifecycle state.
3. Disabled behavior and unmet prerequisites have the documented effect.
4. Invalid types/values, empty values and boundary values produce the specified
   error/fallback without leaking the supplied value.
5. Correct timing of configuration reads: import, app/worker initialization,
   first lazy construction, or live request lookup.
6. Application responses, request/body consumption, streaming, exception
   propagation, and unrelated logger behavior remain correct.
7. A meaningful negative control detects the feature being ignored. Use
   observable assertions and targeted interventions, not tests that restate
   the implementation or merely assert a getter's return value.

For unsupported flags, submit each name through the actual logger API and verify
the rejection type/message category, no partial instrumentation, no worker or
database side effects, and a still-usable application. For Django, pass valid
non-default universal config values before testing `instrument()` rejection, so
constructor validation cannot accidentally stand in for the framework check.

Run Django system checks explicitly: a system-check error is not equivalent to a
constructor exception or a web-server startup rejection. Verify those mechanisms
separately without changing legacy startup behavior implicitly.

Use exact unittest method plus subtest/scenario IDs in the manifests. A small
result adapter must preserve individual subtest outcomes in JSON/JUnit, including
framework and protocol. Fail the evidence gate for unresolved or undiscovered
test IDs. A test-file path, skipped test, or passing inventory test earns no
behavioral pass by itself.

## Stage 3 - Verify each family end to end

| Family | Required evidence |
| --- | --- |
| Enablement and filtering | Logging off, methods/status filters, route/path/namespace exclusions, sampling 0/intermediate/1; deterministic RNG for functional boundaries; event count and ordering; no accidental UUID/RNG/serialization/body read/worker startup where forbidden |
| Capture and masking | Header/query/request/response directions independently; nested secrets, repeated/encoded keys, case variants, malformed/partial JSON, invalid UTF-8, multipart/compressed/binary bodies; limits at zero where valid and limit-1/limit/limit+1; final response and stream unchanged |
| Correlation, tracing, context | Incoming header precedence, absent/generated/invalid IDs, custom callback precedence and failure; concurrent requests, nested contexts, streaming, cancellation and background tasks; no cross-request context leakage |
| Policy | Every selector matches and does not match; ordered overlapping rules; hard capture/masking limits cannot be bypassed; native callback transform/error semantics; universal callback rejection; log/database/signal gates and reason fields |
| Native storage and callbacks | DB/signal off/on combinations; actual multi-database routing; batch size versus byte capacity; custom handler transform/drop/raise; independent signal payload; schema/admin display offset and filters; no default worker change |
| Profiling | Enablement prerequisites, profile sampling independent of event sampling, SQL tracking on/off, exceptions, multiple connections and restoration of pre-request connection state |
| Metrics and security | Recorder/exported values and labels, not just getter values; exporter none and missing optional dependency; endpoint/path/status; lazy registry configuration; safe labels and namespace; body inspection independent of storage policy; rule activation, actor identity switches, TTL expiry and state bounds; detect-only behavior |
| Resource limits | Independent queue count and byte exhaustion, in-flight ownership, maximum event size, capture byte/buffer/age limits, JSON depth/node ceilings, processing permits and optional-field omission; all reservations released on success, error and cancellation |
| Recovery and shutdown | Recovery on/off, backoff bounds, one half-open probe, restart count/window exhaustion/reset, stalled live worker not duplicated, exited worker replaced, counters retained, failed events not replayed; deadline and outstanding-event accounting |
| Discovery and lifetime | All frameworks installed together; actual app selects integration; mixed Django/DRF routes; WSGI and ASGI Django handlers; unknown/decorated/mounted apps; explicit override conflicts; idempotent instrumentation; app-factory isolation; no import-time frameworks/workers/global logging changes |

Use barriers/events and controlled clocks for deterministic races and expiry.
Use subprocesses for import-time settings, registry/model initialization, optional
dependency absence, worker-exit and fork cases. Every intentional hang/fault gets
an external deadline and process cleanup; never terminate the test runner itself.
Distinguish logger failures from application failures: cancellation and application
`BaseException` must retain their protocol/process semantics. Exercise reentrant
output, recursive logging, default console output and explicitly supplied Python
loggers; check for deadlocks, duplicate encoding and unexpected logger/handler
reconfiguration. Record legacy callback limitations separately from universal
failure-isolation guarantees.

Native callback latency, unbounded default storage, and body limits that apply
after Django buffers the request remain explicit legacy contracts. Verification
must expose those costs, not silently impose universal semantics on Django.

## Stage 4 - Exercise interactions and platforms

Generate constrained pairwise cases for the complete supported configuration
space. Publish selected values, constraints, seed and a report of all covered
and excluded pairs. Validate invalid combinations separately. Pairwise coverage
supplements these explicit higher-order cases:

- DB x signal x policy x custom handler, including both outputs off.
- Metrics master x exporter x groups x API/security/profiling x endpoint.
- Correlation x logging context x tracing x skip/filter/sampling.
- Header/query/body capture x policy x masking x security inspection.
- Status-dependent rules x exceptions x streaming/disconnect/background failure.
- Queue limits x capture budgets x processing permits x backoff x shutdown.
- Recovery disabled x capture expiry; restart-window exhaustion x later expiry.
- Repeated instrumentation x configuration conflicts x app factories x fork/reload.

Freeze the execution matrix from the checked-in support ranges before running:
the five native tox environments, universal minimum/current environments,
framework-free core, native install without core, and wheel-installed adapters.
Run required cases on Linux and Windows. Use a maintained interpreter patch for
new reference runs and retain the recorded 3.13.0 baseline crash as an environment
diagnostic. Do not silently substitute environments or count missing interpreters
as passes; acceptance must fail on required environment skips even though current
local tox permits skipping missing interpreters.

Protocol verification includes native Django WSGI and ASGI, Flask WSGI, and
FastAPI ASGI. Do not invent Flask ASGI support by testing only a generic ASGI
wrapper. Linux runs must exercise real fork behavior and a real multi-process
server. Real-server suites cover streaming/SSE, file transfer, client disconnect,
background errors and graceful shutdown where supported by the protocol.

## Stage 5 - Attach performance evidence to the flags

Keep behavioral correctness and performance as separate result columns. A
functionally passing flag can still block release through resource or latency
regressions. Never drop/mask fewer events just to make throughput look better.

- Every flag maps to a cost classification and performance profile. Assert
  forbidden work per flag with counters/spies. Measure active costly options
  individually and in their meaningful interaction groups.
- Compare new Flask/FastAPI instrumentation to the same uninstrumented app.
  Compare native Django changes to a recorded unchanged native revision with
  identical settings, callbacks and storage. Do not confuse migration overhead
  with the total cost of enabling logging against an uninstrumented baseline.
- Preserve the [existing performance contract](2026-11-30-universal-api-logger-review.md):
  disabled throughput loss <=2%; universal metadata <=5%; native equivalent-mode
  migration <=3%, with the original p95/p99 limits and event-loop p99 lag increase
  <=250 microseconds. Do not relax these gates to fit current measurements.
- Calibrate baseline variability before evaluating thresholds. Run five paired
  baseline/candidate repetitions with at least 100,000 completed requests per
  required latency scenario, plus warmup. Record errors, offered load, delivery,
  drops, CPU, RSS/allocations, event-loop lag, threads, startup and shutdown.
- Use tiny and representative endpoints, moderate and near-saturation load,
  healthy/slow/failing sinks, and capture fixtures from 1 KiB through boundary and
  adversarial payloads. Freeze numerical capture CPU/allocation ceilings after
  baseline calibration and before candidate optimization; missing ceilings remain
  an open gate, not an implied pass.
- Cover I/O-bound, CPU-bound and GIL-holding callbacks separately. Bounded threads
  do not guarantee scheduling isolation from arbitrary callbacks. Keep native
  synchronous callback costs explicitly visible in reports.

An uncertain threshold result is `inconclusive`; it does not pass. The latest
diagnostic benchmarks already show the 5% metadata gate is unmet. Completing
functional flag tests alone will not close it.

## Stage 6 - Correct defects and make the evidence a CI gate

For each verified defect: first add a failing behavior test, then make a small
isolated fix, rerun that family and its interactions, and rerun affected resource
profiles. Separate new defects from existing accepted compatibility behavior and
from benchmark/environment failures. Preserve existing valid APIs, defaults,
migrations, signal payloads, callback timing, and stored formats.

Planned file changes:

| Files | Work |
| --- | --- |
| `tests/flag_contracts.json`, `packages/api-logger/tests/flag_contracts.json` | Reconciled per-flag and nested contracts with exact test IDs |
| `tests/test_flag_inventory.py`, `packages/api-logger/tests/test_flags.py` | Source/schema/docs completeness and evidence-reference checks |
| New `tests/test_flag_contracts.py`, `packages/api-logger/tests/test_flag_contracts.py` | Native and adapter behavioral scenario suites; reuse existing focused suites |
| New test-only contract fixtures/result adapter | Framework factories, case IDs, fault controls, traceable JSON/JUnit outcomes |
| `tox.ini`, `.github/workflows/universal-tests.yml`, applicable native test workflow | Required environments, real OS/protocol coverage, no silent required skips |
| `scripts/benchmark_frameworks.py` and related benchmark tools | Explicit flag profiles and stable paired reference runs |
| Existing README, TESTING.md, Sphinx configuration/operations/migration docs | Generated/reconciled support table, accurate defaults and limitations |
| `docs/validation/flag-verification/` | Source-hashed contract matrix, individual outcomes, interaction coverage, benchmark and failure artifacts |

Runtime files change only for defects proven by these tests. No publication or
default migration is part of verification.

## Completion criteria

- Every discovered top-level/nested/integration contract has an outcome for each
  framework and all required protocol/environment variants.
- Supported cases are behaviorally verified; unsupported cases have verified
  boundary rejection. Unknown keys, misspellings, and misplaced configuration are
  covered according to their documented entry points.
- Zero unresolved required `unverified`, `failed`, `inconclusive`, or skipped cases.
  An `unsupported_verified` result is explicitly distinct from feature support.
- All specified invalid/boundary/lifetime cases, constrained pairs and high-risk
  combinations have execution evidence. Arbitrary user callbacks and the infinite
  space of numeric/string values are not claimed to be exhaustively enumerated.
- Application/protocol invariants, masking, failure accounting, context isolation,
  bounded retention in bounded modes, and backward compatibility pass.
- No overall coverage regression; the engineering skill's 100% modified-file
  coverage target is reported explicitly. Coverage percentages do not substitute
  for contract evidence. Any unmet coverage target remains visible.
- Required performance budgets pass on a calibrated environment. Missing Linux
  execution or unresolved host variability cannot be labeled successful.
- Documentation matches the resulting support matrix and measured limitations.

Deliver two conclusions independently: (1) flag behavior/support verification,
and (2) performance/release acceptance. Only after both pass can the package be
described as verified against this complete documented contract set.
