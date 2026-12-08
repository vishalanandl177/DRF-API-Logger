# Per-flag costs and recovery, December 8

**All ten capture fixtures passed their original CPU and allocation limits. A slow output callback can still slow the application.** In the GIL-holding callback probe, p99 HTTP latency reached 156 ms on DRF, 102 ms on Flask and 42 ms on FastAPI. The universal adapters kept serving requests and counted dropped events. Full performance certification still requires the paired saturation and fault-latency gates.

## Finding a flag's cost

The 666-cell lookup connects each supported top-level setting to the measured configuration for that framework and protocol. It contains 132 supported top-level cells with their own profiles, 155 nested cells linked to their parent profile, 15 integration-contract cells and 364 unsupported cells. The flag's `options` column in the profile table records the values and prerequisites exercised. For example, the `enabled` profile sets `enabled=False`. [Behavior and cost lookup](behavior-and-cost.csv), [measured profile table](profile-costs.csv)

The Linux reference ran 186 fresh server processes: 51 DRF WSGI, 51 DRF ASGI, 42 Flask WSGI and 42 FastAPI ASGI. Each profile sent 100 warmup requests and then measured 1,000 closed-loop 1 KiB JSON POSTs at concurrency four. A separate 20-request serial probe measured peak traced allocation. The 186,000 measured HTTP responses matched the fixture and passed the harness's connection checks. Waitress used one application thread for these profiles; the server and client were pinned to logical CPUs 4 and 6 respectively.

CPU per request includes the framework, server and logger. Peak RSS is the server process high-water observation during the run. Traced allocation includes framework and transport work during the serial probe. Each configuration has one short timing observation. Prerequisite settings and differences between runs limit claims about the incremental cost of an individual option.

| Example profile | Requests/s | Server CPU, µs/request | HTTP p99, ms | Peak RSS, MiB |
| --- | ---: | ---: | ---: | ---: |
| DRF WSGI, baseline | 1,550 | 623 | 8.67 | 45.0 |
| DRF WSGI, database output | 625 | 1,577 | 17.41 | 49.7 |
| DRF ASGI, baseline | 885 | 1,073 | 7.68 | 48.7 |
| DRF ASGI, database output | 560 | 1,672 | 12.09 | 54.0 |
| Flask, baseline | 2,634 | 381 | 7.79 | 35.7 |
| Flask, request-body capture | 1,735 | 581 | 7.22 | 36.2 |
| FastAPI, baseline | 4,462 | 225 | 1.51 | 47.7 |
| FastAPI, request-body capture | 2,654 | 380 | 2.94 | 48.5 |

Queue settings also affected delivery. With a 262,144-byte output budget, the full profiles counted 19 drops on Flask and 32 on FastAPI. FastAPI counted two drops with a 32-event capacity. These counters include warmup, measurement and the serial allocation probe.

## Callback impact

The following single-run diagnostics used 500 tiny GETs per phase, four concurrent clients and four Waitress threads for WSGI. Each process received 100 warmup requests. The sequence was healthy, CPU-bound, healthy, GIL-holding, healthy. The CPU-bound callback consumed 20 ms of thread CPU per output attempt. The GIL-holding callback paused for 20 ms while retaining the interpreter lock. Universal output capacity in this fault harness was 64 events and 1 MiB.

| Framework | Initial healthy requests/s and p99 | CPU-bound requests/s and p99 | GIL-holding requests/s and p99 | Drops during CPU / GIL phases |
| --- | ---: | ---: | ---: | ---: |
| DRF WSGI, synchronous signal | 1,518 / 9.23 ms | 43 / 152.58 ms | 47 / 155.94 ms | Synchronous |
| Flask WSGI, delivery worker | 3,663 / 6.37 ms | 1,715 / 18.77 ms | 197 / 102.40 ms | 429 / 324 |
| FastAPI ASGI, delivery worker | 4,027 / 4.05 ms | 1,420 / 12.85 ms | 671 / 41.63 ms | 425 / 405 |

FastAPI event-loop p99 lag reached 41.66 ms during the GIL-holding phase. In the final healthy phase, Flask reached 3,190 requests/s and FastAPI reached 4,097. A separate 500-request I/O-delay phase reduced DRF's synchronous signal throughput from 1,498 to 188 requests/s. Flask and FastAPI counted 430 and 431 drops respectively during that phase. All measured callback phases returned the expected HTTP responses.

## Recovery, memory and capture

- **Output failure and shutdown.** The 48 fault records include slow output, exceptions, application errors, blocked output, recovery and shutdown. Both universal adapters delivered future events after an output exception and a worker exit. With output blocked, Flask returned from shutdown in 50.92 ms and FastAPI in 50.18 ms. Separate long-stall probes sent 1,000 requests, waited 5.5 seconds, sent a second 1,000 and then 100 recovery requests. Each adapter held 64 pending events while stalled, counted 1,936 drops and resumed delivery after the sink was released.
- **Native storage.** The SQLite exception probe counted 500 failed writes and then inserted all 500 requests in the recovery phase. In a separate blocked-store test, Django's default unbounded queue retained all 2,000 events until release. With the 262,144-byte cap enabled, it inserted 69 events and counted 1,931 drops.
- **Bounded memory.** An in-process ASGI request-state probe submitted six batches of 10,000 requests to a blocked sink after one initial event. With a 32-event cap and 131,072-byte queue budget, all six samples showed 32 pending events, 10,227 accounted queue bytes, zero reserved capture bytes, three threads and RSS of 25,579,520 bytes. The final drop count was 59,969. Shutdown returned in 10.15 ms. This scope covers one runtime and these configured budgets.
- **Capture envelope.** Ten fixture shapes covered 1 KiB JSON, the 32/64 KiB request/response boundaries and one byte over each, many keys, excess nodes, deep nesting, malformed JSON and chunked input. Each fixture used 20 warmups, five timed batches of 100 events and five individual peak-allocation probes. All 525 events per fixture were delivered. The closest CPU result was the many-key case at 5,312.59 µs/event against a frozen limit of 5,851.36 µs/event. The calibration file matches the previously frozen SHA-256.

The evidence uses Python 3.13.18 on Linux WSL2, Django 6.1.3, DRF 3.18.3, Flask 3.1.3 and FastAPI 0.165.0. The receipt binds the raw inputs, installed context, matrix and generated CSV files to runtime fingerprint `f297b96b17de3244c28c0a1dd72cf26ffed230b991a22440767385234d038759`. The archive contains the ten JSON input files. The full installed flag suite used the versions listed in the separate functional report. [Resource receipt](resource-receipt.json), [raw resource observations](resource-observations.zip), [functional certification](README.md)
