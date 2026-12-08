# Native SQLite supplementary crossover

The original ASGI migration comparison was **inconclusive**. The separate five-block confirmation was **passed**. The release assessment retains the original ASGI verdict. The original WSGI comparison passed and received no supplementary runs. [Original SQLite primary](primary.json), [certified candidate](../README.md)

| Metric | Limit | Primary mean [95% CI] | Primary verdict | Supplementary mean [95% CI] | Supplementary verdict |
| --- | ---: | ---: | --- | ---: | --- |
| Throughput loss | 3% | -11.922% [-38.211% to 14.367%] | inconclusive | -0.597% [-2.571% to 1.378%] | passed |
| p95 latency budget ratio | 1 | -2.369 [-7.136 to 2.397] | inconclusive | -0.131 [-0.929 to 0.668] | passed |
| p99 latency budget ratio | 1 | -1.823 [-5.260 to 1.613] | inconclusive | -0.103 [-0.985 to 0.780] | passed |

## Workload and evidence

The crossover ran 20 fresh application processes. Each served 500 warmup and 100,000 measured 1 KiB JSON POST requests on ASGI. All 2,000,000 measured responses passed and all 2,010,000 expected SQLite inserts completed, including warmup. The five blocks alternated ABBA and BAAB, starting with ABBA. A was release 1.4.1 and B was the primary candidate. Each block contributes one comparison of its two member means per version. The intervals use the five predeclared block estimates. [Predeclared plan](plan.json), [block means and intervals](supplementary.json)

A latency ratio of 1.0 uses the entire permitted increase. The allowance is the larger of 3% of reference latency and 0.05 ms at p95 or 0.10 ms at p99. An interval crossing its limit is inconclusive.

The measured native source was `f297b96b17de3244c28c0a1dd72cf26ffed230b991a22440767385234d038759`. Its native code and dependencies match those exercised by the certified candidate `1c2966ceb97a4abf13747f94b026ad28577e56c8915a668bf604b0d4fc0e5467` in the WSGI/ASGI signal/database verification. The archive contains the raw member starts/completions, original primary report, environment, tested harnesses and native component traces. [Raw evidence](evidence.zip), [SHA-256 receipts](checksums.json)
