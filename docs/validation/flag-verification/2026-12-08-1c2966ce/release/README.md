# Release performance assessment

**Certification verdict: failed.** Source `1c2966ceb97a4abf13747f94b026ad28577e56c8915a668bf604b0d4fc0e5467` passed all 666 functional cells across 18 installed environments. 20,184 tests passed, and all six Windows fork skips passed in the corresponding Linux environments. [Functional certification](../README.md)

| Performance gate | Verdict |
| --- | --- |
| steady | failed |
| moderate-flask | inconclusive |
| moderate-fastapi | inconclusive |
| native-database | inconclusive |
| native-migration | passed |
| sink-latency | failed |
| bounded-memory | passed |
| capture-resources | passed |

## Paired throughput and latency

| Series | Framework or protocol | Payload | Mode | Throughput loss, mean [95% CI] | p95 / p99 budget ratio, 95% CI | Loop p99 delta, 95% CI (ms) | Verdict |
| --- | --- | --- | --- | ---: | --- | --- | --- |
| steady | django | tiny | disabled | 2.99% [1.328 to 4.658%] | -0.827 to 2.551 / -0.267 to 0.751 | n/a | inconclusive |
| steady | flask | tiny | disabled | -0.93% [-3.026 to 1.160%] | -2.949 to 0.853 / -0.870 to 0.819 | n/a | passed |
| steady | flask | tiny | metadata | 26.47% [24.490 to 28.459%] | 2.501 to 3.792 / -3.121 to -2.551 | n/a | failed |
| steady | flask | json1k | metadata | 22.00% [20.906 to 23.091%] | -1.567 to 0.414 / -2.163 to -1.560 | n/a | failed |
| steady | fastapi | tiny | disabled | 0.62% [-4.455 to 5.693%] | -5.176 to 6.889 / -2.807 to 3.636 | n/a | inconclusive |
| steady | fastapi | tiny | metadata | 20.24% [17.547 to 22.938%] | 2.279 to 3.878 / 0.815 to 1.778 | 0.326 to 0.563 | failed |
| steady | fastapi | json1k | metadata | 16.21% [12.259 to 20.161%] | 2.044 to 3.972 / 0.752 to 1.797 | 0.345 to 0.654 | failed |
| moderate-flask | flask | json1k | metadata | -0.00% [-0.000 to 0.000%] | 0.277 to 0.636 / 0.879 to 2.681 | n/a | inconclusive |
| moderate-fastapi | fastapi | json1k | metadata | -0.00% [-0.001 to 0.001%] | -0.462 to 1.380 / -0.282 to 1.091 | -0.066 to 0.284 | inconclusive |
| native-database | wsgi | json1k | database | -3.24% [-7.007 to 0.522%] | -2.297 to -0.077 / -2.153 to -0.161 | n/a | passed |
| native-database | asgi | json1k | database | -11.92% [-38.211 to 14.367%] | -7.136 to 2.397 / -5.260 to 1.613 | n/a | inconclusive |
| native-migration | wsgi | tiny | signal | -0.48% [-1.671 to 0.701%] | -0.163 to 0.105 / -0.095 to 0.089 | n/a | passed |
| native-migration | wsgi | json1k | signal | -0.69% [-1.305 to -0.070%] | -0.208 to 0.139 / -0.296 to 0.229 | n/a | passed |
| native-migration | asgi | tiny | signal | -0.59% [-1.477 to 0.305%] | -0.549 to 0.026 / -0.767 to 0.061 | n/a | passed |
| native-migration | asgi | json1k | signal | -0.16% [-1.284 to 0.959%] | -0.401 to 0.411 / -0.349 to 0.484 | n/a | passed |
| sink-latency | flask | tiny | slow, saturation | n/a | 1.927 to 5.766 / 0.124 to 0.560 | n/a | failed |
| sink-latency | flask | tiny | fail, saturation | n/a | -0.980 to 1.765 / -3.408 to -1.722 | n/a | inconclusive |
| sink-latency | flask | json1k | slow, saturation | n/a | -1.978 to 3.858 / -1.362 to 1.010 | n/a | inconclusive |
| sink-latency | flask | json1k | fail, saturation | n/a | -3.412 to 0.761 / -3.353 to -1.531 | n/a | passed |
| sink-latency | flask | json1k | slow, moderate | n/a | -7979.529 to 16964.090 / -5605.714 to 11917.767 | n/a | inconclusive |
| sink-latency | flask | json1k | fail, moderate | n/a | -0.310 to 1.360 / -4.047 to 9.250 | n/a | inconclusive |
| sink-latency | fastapi | tiny | slow, saturation | n/a | 1.902 to 3.821 / 0.814 to 2.008 | 0.300 to 0.566 | failed |
| sink-latency | fastapi | tiny | fail, saturation | n/a | 1.905 to 3.138 / 0.772 to 1.542 | 0.197 to 0.489 | failed |
| sink-latency | fastapi | json1k | slow, saturation | n/a | 1.501 to 3.380 / 0.509 to 2.045 | 0.256 to 0.562 | failed |
| sink-latency | fastapi | json1k | fail, saturation | n/a | 1.242 to 2.472 / 0.478 to 1.576 | 0.123 to 0.566 | failed |
| sink-latency | fastapi | json1k | slow, moderate | n/a | -0.691 to 1.307 / -0.437 to 0.596 | -0.115 to 0.207 | inconclusive |
| sink-latency | fastapi | json1k | fail, moderate | n/a | -0.764 to 1.786 / -0.579 to 1.296 | -0.126 to 0.324 | inconclusive |

Each timing series used its predeclared five repetitions. A latency budget ratio of 1.0 uses the entire allowed increase. The disabled, universal metadata and native migration throughput-loss limits are 2%, 5% and 3%, respectively. An interval crossing a limit is inconclusive. Sink-fault rows retain counted losses and compare against the bare application.

## Scheduled and service latency

| Framework | Offered requests/s | Mode | Achieved requests/s | Scheduled p95 / p99 (ms) | Post-dispatch p95 / p99 (ms) |
| --- | ---: | --- | ---: | ---: | ---: |
| django | 800 | baseline | 800.0 | 0.511 / 0.635 | 0.456 / 0.576 |
| django | 800 | capture | 800.0 | 0.698 / 0.862 | 0.638 / 0.800 |
| django | 800 | metadata | 800.0 | 0.651 / 0.781 | 0.590 / 0.717 |
| flask | 1,800 | baseline | 1,800.0 | 0.385 / 0.475 | 0.339 / 0.422 |
| flask | 1,800 | capture | 1,800.0 | 3.404 / 6.691 | 2.599 / 5.778 |
| flask | 1,800 | metadata | 1,800.0 | 0.432 / 0.888 | 0.380 / 0.675 |
| fastapi | 2,500 | baseline | 2,500.0 | 0.506 / 0.700 | 0.450 / 0.652 |
| fastapi | 2,500 | capture | 2,500.0 | 1.282 / 2.608 | 1.232 / 2.312 |
| fastapi | 2,500 | metadata | 2,500.0 | 0.563 / 0.846 | 0.510 / 0.788 |

Native DRF timings were measured on `f297b96b17de3244c28c0a1dd72cf26ffed230b991a22440767385234d038759`. The candidate matched that checkout's native code, harnesses, dependencies and logger modules imported by all four native WSGI/ASGI signal/database cases. The raw intervals were retained. Universal timings were collected on the certified candidate.

The machine-readable assessment includes every gate and confidence interval. The archive contains the seven raw timing series, native component traces, environment and collection harnesses. Additional per-flag resource and recovery measurements are linked separately. [Assessment](summary.json), [full timing evidence](timing-evidence.zip), [per-flag costs and recovery](../costs-and-recovery.md)
