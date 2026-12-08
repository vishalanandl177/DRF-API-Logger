# Flag costs, output failures and memory

The benchmark measured 186 configurations and exercised 48 fault phases. 10 of 10 capture fixtures met their frozen CPU and allocation limits. A callback that held the Python interpreter lock for 20 ms raised HTTP p99 to 143.7 ms on DRF WSGI, 122.0 ms on Flask WSGI and 41.5 ms on FastAPI ASGI. [Flag cost lookup](behavior-and-cost.csv), [measured configurations](profile-costs.csv), [capture, callback and recovery results](costs-and-recovery.md)

## Per-flag measurements

The lookup covers 132 supported top-level flag cells with dedicated profiles, 155 nested cells linked to their parent profile, 15 integration contracts and 364 explicitly rejected cells. The options column records the values and prerequisites used for each configuration. [Flag cost lookup](behavior-and-cost.csv), [all 186 profiles](profile-costs.csv)

Each Linux profile used a fresh process, 100 warmup requests and 1,000 measured 1 KiB JSON POSTs at concurrency four. A separate 20-request serial probe measured peak traced allocation. DRF used 51 profiles on each protocol, Flask used 42 and FastAPI used 42. The server ran on logical CPU 4, the client on CPU 6 and Waitress used one application thread. All 186,000 measured requests passed the response checks. CPU and RSS figures include the whole server process. Each configuration has one traffic measurement, so its standalone effect depends on the prerequisites and run-to-run variation.

| Framework | Configuration | Requests/s | CPU µs/request | HTTP p99 ms | Peak RSS MiB |
| --- | --- | --- | --- | --- | --- |
| DRF WSGI | baseline | 2,384 | 430 | 7.52 | 45.0 |
| DRF WSGI | database output | 956 | 1,072 | 10.86 | 49.7 |
| DRF ASGI | baseline | 1,315 | 737 | 4.19 | 48.7 |
| DRF ASGI | database output | 844 | 1,166 | 6.43 | 54.0 |
| Flask | baseline | 4,043 | 254 | 7.26 | 35.7 |
| Flask | request body | 2,959 | 348 | 6.34 | 35.9 |
| FastAPI | baseline | 5,716 | 180 | 1.14 | 48.0 |
| FastAPI | request body | 3,627 | 283 | 1.67 | 48.5 |

## Callback latency

Each phase sent 500 tiny requests at concurrency four. Waitress used four application threads. The CPU-bound callback spent 20 ms of thread CPU per invocation. The GIL-holding callback paused for 20 ms while keeping the global interpreter lock. The table gives requests/s and HTTP p99 in milliseconds. Each drop count is the change in the logger counter during that phase.

| Framework | Initial healthy | CPU bound | Holding GIL | Final healthy | Drops CPU / GIL |
| --- | --- | --- | --- | --- | --- |
| DRF WSGI | 2,508 / 7.07 | 45 / 151.67 | 48 / 143.70 | 2,321 / 6.71 | synchronous |
| Flask WSGI | 5,207 / 4.77 | 3,669 / 14.40 | 131 / 122.01 | 5,058 / 4.66 | 434 / 256 |
| FastAPI ASGI | 5,863 / 1.25 | 1,927 / 11.84 | 639 / 41.49 | 5,951 / 1.37 | 431 / 402 |

DRF invoked the signal synchronously in the request. Flask and FastAPI sent output to a worker in the application process. That worker still competes for CPU and the interpreter lock. The queue can drop events when output is congested, and a slow callback can raise HTTP latency.

## Faults and recovery

The 48 fault records include slow output, exceptions, worker exits, application errors, blocked output, shutdown and native database recovery. Both universal adapters delivered new events after a sink exception and a worker exit. The separate long-stall probes sent 1,000 requests, waited 5.5 seconds, sent another 1,000 and then sent 100 recovery requests. The table shows the second stalled sample, subsequent deliveries after release, and the shutdown duration from a separate blocked-output process.

| Framework | Pending events | Pending bytes | Dropped events | Delivered after release | Blocked close ms |
| --- | --- | --- | --- | --- | --- |
| Flask WSGI | 64 | 406,514 | 1,936 | 164 | 50.11 |
| FastAPI ASGI | 64 | 400,463 | 1,936 | 159 | 50.11 |

The broken SQLite writer recorded 500 failed inserts and subsequently inserted every one of the next 500 requests. With a blocked writer, Django's default unbounded queue later inserted 2,000 events and counted 0 drops. With the 262,144-byte opt-in cap it inserted 69 events and counted 1,931 drops.

## Bounded memory

The in-process ASGI probe submitted one initial event and six batches of 10,000 request states with a blocked sink. The queue limit was 32 events and 131,072 bytes. The six samples showed 32 pending events, 10,229 accounted queue bytes, 0 reserved capture bytes, 3 process threads and 25,833,472 bytes of RSS. The last sample recorded 59,969 drops. Shutdown returned in 10.10 ms.

## Capture fixtures

Each fixture used 20 warmups, five timed batches of 100 events and five individual peak-allocation measurements. Every fixture delivered all 525 events. The table compares the worst observed CPU and allocation with the previously frozen limits.

| Fixture | Body bytes | Chunks per direction | CPU µs/event, worst / limit | Traced bytes, worst / limit | Result |
| --- | --- | --- | --- | --- | --- |
| json1k | 1,024 | 1 | 50.73 / 598.48 | 15,870 / 337,936 | passed |
| request_boundary | 32,768 | 1 | 169.65 / 1,969.26 | 276,756 / 1,861,648 | passed |
| request_over | 32,769 | 1 | 103.77 / 1,212.87 | 170,556 / 1,334,464 | passed |
| response_boundary | 65,536 | 1 | 163.87 / 1,892.65 | 334,334 / 2,383,008 | passed |
| response_over | 65,537 | 1 | 24.25 / 502.65 | 6,044 / 263,360 | passed |
| many_keys | 18,218 | 1 | 3,811.99 / 5,851.36 | 324,535 / 4,458,816 | passed |
| too_many_nodes | 23,472 | 1 | 937.68 / 7,222.68 | 224,362 / 5,155,888 | passed |
| too_deep | 69 | 1 | 52.43 / 600.89 | 17,413 / 320,320 | passed |
| malformed | 32,046 | 1 | 68.54 / 1,588.13 | 100,770 / 802,128 | passed |
| chunked | 8,192 | 256 | 196.05 / 970.12 | 75,486 / 987,792 | passed |

Measurements used Python 3.13.18 on Linux WSL2. The raw archive and receipt bind the measurements, calibrated limits, installed package file hashes and flag matrix to source `1c2966ceb97a4abf13747f94b026ad28577e56c8915a668bf604b0d4fc0e5467`. The sustained throughput and paired fault-latency acceptance gates are assessed separately. [Resource receipt](resource-receipt.json), [raw observations](resource-observations.zip), [functional certification](README.md)
