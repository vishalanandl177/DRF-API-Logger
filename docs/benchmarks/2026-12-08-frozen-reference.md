# December 8 reference checkpoint

**The original candidate failed the 5% metadata throughput gate on Flask and FastAPI.** This record identifies the implementation that produced those measurements. Any successor needs its own performance and flag decisions.

| Framework | Saturated workload | Mean metadata throughput loss | 95% paired interval |
| --- | --- | ---: | ---: |
| Flask | Tiny GET | 27.61% | 26.23% to 29.00% |
| Flask | 1 KiB JSON POST | 21.76% | 20.55% to 22.96% |
| FastAPI | Tiny GET | 21.09% | 19.71% to 22.47% |
| FastAPI | 1 KiB JSON POST | 16.82% | 13.91% to 19.74% |

Each comparison used five predeclared pairs of 100,000 requests with 500 warmup requests per process. At moderate load, Flask failed its metadata p99 budget. Its mean paired increase was 5.38 times the allowed increase, with a 95% interval of 1.17 to 9.60. FastAPI's moderate metadata result was inconclusive for p95, p99 and event-loop p99. Its event-loop delta interval was -0.042 to +0.848 ms against the 0.250 ms limit.

| FastAPI at 2,500 offered requests/s | Scheduled p95, median across five runs | Scheduled p99, median across five runs |
| --- | ---: | ---: |
| Baseline | 0.521 ms | 1.270 ms |
| Metadata | 0.554 ms | 1.377 ms |
| JSON capture | 645.909 ms | 653.053 ms |

FastAPI's capture client fell behind its scheduled arrivals following the restart. The three December 8 capture runs had post-dispatch p95 around 4.5 to 4.8 ms, while scheduled p95 ranged from 646 to 3,510 ms. Eight of the 15 moderate-load rows were completed on December 3 and seven on December 8. All five baseline/metadata pairs stayed within one session. The source, interpreter, dependencies and affinity matched. The reboot and five-day interval matter for interpreting absolute latency and the difference between sessions.

The application returned valid responses through injected output failures, and future delivery recovered. The standalone stalled-sink stress processed 60,000 requests with 32 pending events at saturation, three threads and RSS of 24,154,112 bytes in all six samples. The short fault probes recorded loss and recovery. The paired 100,000-request latency gate for slow and failing sinks remained unverified on this source.

The December 3 functional matrix recorded 302 supported and 364 unsupported framework cells across 18 environments, with 18,584 test executions. At that checkpoint some unsupported nested settings shared their parent setting's rejection test. The subsequent requirement for individually named nested rejection tests must be verified against the successor source. [December 3 functional evidence](../validation/flag-verification/functional-2026-12-03.json)

The checkpoint's coverage review covered seven tracked native files changed since 1.4.1. Including newly added files reveals eight missing statements in `drf_api_logger/compatibility.py`, `configuration.py` and `universal.py`. Four are in the standalone masking fallback. Candidate requalification includes a distinct execution with the optional companion absent.

## Reproducing the checkpoint

The archive includes the frozen source input ZIP, source manifest, Linux environment and package origins, pre-resume rows, complete healthy HTTP runs, fault records, memory samples and the full paired intervals. The archive SHA-256 is `681438cd924c2ad4514164c19c8a324528d622a9a941ba1a37c49dbc16c48226`. The runtime source SHA-256 is `02140b9ee338ad15b41f42b8703833519e8ac2c8d33cc1b9135ef68c737135b2`. [Source and evidence archive](2026-12-08-frozen-reference.zip)

Extract both ZIPs. Run the assessment command from the repository with the extracted inputs and evidence directories. The native migration comparison accepts a Git checkout containing the recorded 1.4.1 commit. This historical bundle covers the saturation, moderate-load and short fault observations above. The assessor reports missing groups separately and exits nonzero for an unmet gate.

```text
python scripts/assess_reference_performance.py --measured-checkout <source-dir> --directory <evidence-dir> --reference-revision 835dfbc3ac7364429c2a8c554c05ce14b48f6a86 --output <assessment.json>
```

## Requalifying a successor

| Evidence | Source requirement |
| --- | --- |
| Individual flags, interactions, installed environments and real-server protocols | Rerun on the frozen successor runtime, contracts and tests. Record the installed module origins and package fingerprints. |
| Universal latency, throughput, capture, queues, callback effects and per-flag cost | Run the affected adapters and common paths against the successor implementation. Compare against the unchanged healthy application and the original numerical limits. |
| Slow and failing output timing | Compare each fault independently with the uninstrumented app on the two saturated endpoint shapes and on moderate JSON traffic. Use five fresh-process triplets, 100,000 requests per member, and account for delivered, dropped and failed output. Report scheduled moderate-load latency and the FastAPI event-loop delta. |
| Native migration against 1.4.1 | Record the full native tree, interpreter and dependencies, benchmark harness and complete imported logger module hashes in four real request-path probes covering WSGI/ASGI and signal/SQLite. A matching component scope permits reuse of original native measurements with both whole-source hashes and the original verdict. A changed component requires a fresh native comparison. |
| Coverage and distributions | Bind coverage and builds to the successor source before and after execution. Verify observed standalone fallback lines against the installed package. Record the four archive hashes and the distribution checks. |

The source-specific native comparison uses `scripts/reference_component_scope.py capture` on each measured installation, followed by `compare` on the two scope files. Runtime-wide performance and functional conclusions remain tied to the source on which their suites ran.
