# Flask and FastAPI metadata redesign

The redesigned logger delivered every measured event and improved metadata throughput by 2.1% to 2.7% over the previous package in this pilot. Against the uninstrumented apps, the measured throughput loss was 18.0% to 25.6%. All four metadata workloads exceeded the 5% target.

| Framework and workload | Uninstrumented requests/s | Previous requests/s | Redesigned requests/s | Previous loss | Redesigned loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flask, tiny GET, metadata | 5,280 | 3,869 | 3,965 | 27.10% | 25.56% |
| Flask, 1 KiB JSON POST, metadata | 4,156 | 3,257 | 3,352 | 21.85% | 19.74% |
| FastAPI, tiny GET, metadata | 7,844 | 6,051 | 6,166 | 22.07% | 20.24% |
| FastAPI, 1 KiB JSON POST, metadata | 6,331 | 5,023 | 5,124 | 19.70% | 17.99% |
| Flask, 1 KiB JSON POST, header and body capture | 4,160 | 2,668 | 2,812 | 36.15% | 34.98% |
| FastAPI, 1 KiB JSON POST, header and body capture | 6,198 | 3,181 | 3,180 | 48.70% | 48.85% |

Requests/s are medians across three processes per variant. Each loss is the mean of three within-round comparisons to the uninstrumented app. The uninstrumented app never calls `instrument()`. Both logged variants receive the same request ID, use the same synchronous output callback in the delivery worker and drain before shutdown.

The new metadata path skips unused body observers and submits ordinary, bounded metadata to the existing delivery queue in a single critical section. The tests retain a general path for custom policies, payload capture and logging context. The pilot used the pure-Python package. Its package-file fingerprint, recorded independently by each server, was `c7a5665f957481b404411c25f1bb06a84877a4b1c2d91f309181fb83b1376a88`.

## Method and delivery checks

Each of the 54 processes received 500 warmup requests before measurement. Three rounds rotated the uninstrumented, previous and redesigned variants through all three positions. A Linux WSL reference host ran Waitress with one application thread for Flask and Uvicorn for FastAPI. The server used CPU 4 and the client used CPU 6, with eight persistent connections. Each metadata measurement sent 20,000 requests. Each body-capture measurement sent 15,000 requests.

All 990,000 measured responses matched the expected status and JSON. Including warmup, the redesigned logger delivered 246,000 metadata events and 93,000 capture events. Its counters showed zero drops, failures, unflushed events or remaining queue charges. The callback checked the first three events in each logged process for the synthetic secret.

An earlier partial attempt ended after the load-generator process received SIGSEGV. The table uses a complete fresh series with fault reporting enabled. The release benchmark uses five 100,000-request repetitions, paired confidence intervals and separate latency, disabled-mode, recovery and native Django migration gates.

## Reproduction

The evidence archive contains the pilot driver, HTTP harness, both complete pure-Python package trees, raw rows and file hashes. Its SHA-256 is `e49e7034d28c243ba7aede650e66bde2a021f36c6453f8566e99076c9b36e7a3`. [Download the benchmark evidence](2026-12-08-metadata-redesign.zip)

Extract the archive into an empty directory on the reference Linux host. The benchmark environment used CPython 3.13.18, Flask 3.1.3, FastAPI 0.165.0, Waitress 3.0.2, Uvicorn 0.55.0 and psutil 7.2.2. From that directory, use fresh output filenames.

```bash
python pilot.py --shipping previous --candidate candidate --output metadata-repeat.json
python pilot.py --shipping previous --candidate candidate --mode capture --workloads json1k --requests 15000 --output capture-repeat.json
```
