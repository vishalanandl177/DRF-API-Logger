# DRF API Logger consumer assessment

## Scope and results

On December 11, 2026, the local comparison used the published 1.5.0 wheel (SHA-256 `74aa8d5f3766ac20a395455e6a3c9039011a90bf50240d6565468422a5e8c4c0`) and a newly built wheel from PR #139 at `0a3e6a775b4982c7183f70fc609c1c7468a668df`. Both declare version 1.5.0. The fixture environment used Python 3.13, Django 6.0.11, Django REST Framework 3.17.2, Flask 3.1.3, FastAPI 0.167.0, and Starlette 1.10.0. Results describe these fixtures. Production sink identities, ACLs, retention periods, proxy settings, installed dependency versions, and forwarded stdout were unavailable.

The same three protected consumer apps ran against each wheel in isolation, using a separate module search path for each artifact. Each app exercised four profiles (middleware absent, defaults, realistic capture, route exclusion), three requests per profile (denied, invalid, accepted), and a write counter. The positive control was a benign body field retained when capture was enabled. The native Django fixture collected signals and the universal fixtures used an in-process callback. The full Django suite separately covered persistence and admin access.

| Outcome | Published wheel | PR wheel |
|---|---|---|
| Authorization result, validation result, and write count | Passed in 12/12 profiles | Passed in 12/12 profiles |
| Sensitive-data and event assertions | 9/12 profiles passed. The capture profile retained a synthetic camelCase credential on all three frameworks. | 12/12 profiles passed |
| Django admin reader matrix | Authorization gaps found in earlier source review are present in the wheel | All 20 role/surface assertions passed on PR source |

Anonymous and ordinary application users were redirected at the PR Django admin. Staff lacking log-view permission were denied. A staff reader granted model view permission could use the list, detail, chart, single export, and bulk export. Flask and FastAPI delivered records to a callback in these tests. They did not supply an HTTP log reader. Access to a deployed collector requires separate verification.

## Findings on the assessed commit (0a3e6a7)

- **Sensitive content in non-JSON Django bodies.** The native decoder returns decoded form, XML, and text bodies when JSON parsing fails. Body redaction visits dictionary and list keys but passes strings through. An admitted request with a form body and a logged JSON response can therefore retain sensitive form values. This is a static finding, independent of the camelCase fix. Prefer omitting unstructured content, parse and redact explicitly supported structured formats, and use synthetic persistence and signal assertions for each supported content type.
- **Sensitive Django correlation sources.** With native correlation enabled, configured headers can become request or trace IDs if their values meet identifier syntax. The correlation dictionary is copied into signal metadata. The candidate's universal configuration guard covers Flask/FastAPI. Apply equivalent validation to native Django settings and custom mask keys. Keep dedicated non-secret header names.
- **Request buffering before the capture limit.** The native Django middleware accesses the complete request body before comparing its length with the logger's capture limit. That limit bounds logged output; memory use also depends on Django and ingress upload limits. This is a source-level availability concern. The universal worker benchmark below does not measure it.
- **DRF dependency advisories.** PyPI's per-version advisory feed returned three active advisories for locally installed djangorestframework 3.17.2, all listing 3.18.2 as fixed. They cover content negotiation, request decoding, and token revocation. Confirm deployment versions and affected features. No advisories were returned for drf-api-logger 1.5.0 by that feed. The check covered 26 installed runtime packages in the logger, three framework, and Prometheus dependency closure.
- **Credential impact and host compromise.** A log reader can see sensitive values if a capture path retains them. A source review of the runtime packages found dynamic imports for callback paths supplied by settings. The reviewed code and checks yielded no evidence of a remotely controlled command or a host takeover. No production environment or credential was accessed.

## Verification and limits

The candidate passed 1,558 Django tests and 1,160 universal adapter tests, including cancellation, context isolation, worker recovery, and real-server streaming checks. Its wheel and sdist passed strict Twine checks. Inspection of both wheels found no native binaries, startup .pth files, or entry-point declarations. This was a wheel inventory and targeted source review, not a full supply-chain audit.

The existing bounded worker test generated 60,000 synthetic events with a blocked sink. The queue peaked at 32 pending records and 10,218 bytes. The final sample counted 59,969 drops including the initial control event in the workload accounting. Shutdown took about 10.2 ms. This demonstrates bounded memory behavior and expected loss of audit records under backpressure on this runtime, not a production latency or durability guarantee.

Run the new consumer and role checks from the repository root:

```sh
.venv/bin/python -m django test verification.test_consumer_boundaries verification.test_log_reader_roles --settings=tests.test_settings
```

For a published-wheel comparison, run the consumer module from a directory outside the checkout with the wheel installed, the fixture settings available, and ROOT_URLCONF pointing to the consumer module. Ensure both imported logger modules resolve to that wheel. The role matrix is a regression check for the hardened candidate. Release-level confirmation needs a new published artifact and validation of the consuming applications' settings.


## Compatibility revision

The 1.5.1 candidate restores legacy URL, forwarded-IP and non-JSON output by
default. The findings above describe the recorded baseline. Use the opt-in
route-template, proxy-network and structured-body controls described in the
README to harden existing deployments. Global and declarative-policy mask
keys also apply to correlation header selection. The development environment
uses DRF 3.18.3. Runtime dependency floors are unchanged.

The upgrade job checks schema, migration history, old and new rows on two
SQLite aliases, ordinary CSV output, Django responses and signals, and Flask
and FastAPI consumer events across a 1.5.0 → candidate → 1.5.0 sequence.
Do not infer deployment-specific backend, throughput or sink ACL guarantees
from this fixture.
