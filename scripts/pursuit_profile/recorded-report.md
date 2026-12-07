# Recorded pursuit solver results — 7 December 2026

**The isolated production solver completed identical work with exact matching results.** For 128 moving chasers over
12 turns, the median fell from 192.005 ms to 116.701 ms through scalar calls and 111.760 ms through the batch API.
This is 1.65× and 1.72× respectively for the measured solver workload. It is not a full-game or frame-time speedup.

## Scope and reproducibility

- Production `CNavigationFlow.cpp` and its public header were compiled unchanged on both sides.
- Baseline revision: `36e2873cb035b8cbd29e6b28dc804d14222f2030`.
- Measured after revision: [`de84fa6858acb71ac6ccdb18097757385b95ebec`](https://github.com/lisu188/fall-of-nouraajd/commit/de84fa6858acb71ac6ccdb18097757385b95ebec).
- GCC 14.2.0; AMD EPYC 9V74; Linux x86-64; execution pinned to available CPU 0.
- Both versions: `-std=c++20 -O3 -DNDEBUG -march=native -pthread`; no LTO.
- 64 × 64 maps; 1, 32, 128 and 512 chasers; eight scenarios; before scalar, after scalar and after batch.
- One warmup round and seven measured rounds with a fixed randomized order across scenario/count/version/mode.
- 672 timed process samples plus 96 warmup process samples. Fixture setup and independent oracle checks are untimed.
- Each non-cold scenario first builds and validates its retained field outside the timer. `cold_field` times initial field construction.
- `moving_chasers` advances starts after each validated step. Other cases use fixed starts. Turns are routing work identifiers.
- Timings sum all stated turns, rather than reporting time per request or game frame.
- Map/snapshot adapters replace the engine boundaries. SDL, Python callbacks, actual chunk locking, service scheduling and map-turn integration are not measured.
- Allocation peaks cover the production flow solver and exclude adapter map/snapshot storage.

| Source | SHA256 |
| --- | --- |
| Before `CNavigationFlow.cpp` | `5300d0bdfa06a32d42df476e3a7024724d3a4925480d4450bb1342ef18c52a1b` |
| Measured after `CNavigationFlow.cpp` | `8abe7c7b1cc398e5aae64740cfd06463f4e399fe333cbc7e2bd321d976460903` |
| Measured after `CNavigationFlow.h` | `0540e4569d1c69a5ba01958ff63cd48c5a33234fad2be18dd5f7152fa97806b2` |
| Measured benchmark fixture | `362a73044e8a55b203d99b03382cce0e7950c15aede9799c4e8b79b1e3c3cef8` |

All five measured after source/header hashes, the fixture and the runner match the named measured commit. Earlier
development runs are excluded. Later formatting changed source hashes but produced byte-identical optimized executables,
as documented below. [recorded-metadata.json](recorded-metadata.json) retains exact compiler commands, flags, CPU
information, measured source hashes and the formatting equivalence evidence.

```sh
python3 scripts/pursuit_profile/run.py --samples 7 --warmups 1 --output /workspace/scratch/adb6135807ac/pursuit-profile-release-guarded
```

Use a new nonexistent output directory when reproducing. To reproduce the measured source and fixture hashes exactly,
check out `de84fa6858acb71ac6ccdb18097757385b95ebec` and pass `--after de84fa6858acb71ac6ccdb18097757385b95ebec`. The current formatted runner and fixture produce the same optimized executables.
The full method is documented in [README.md](README.md).

## Formatting equivalence

After the seven-round measurement, the changed C++ files and benchmark fixture were formatted, and the Python runner
was formatted. Both release executables were rebuilt from those formatted files using the original compiler and flags.
A direct comparison of the **complete executable files** found both byte-for-byte identical to their measured versions:

| Executable | Bytes | SHA256, identical before and after formatting |
| --- | ---: | --- |
| Baseline scalar | 146,648 | `fa04238f99b598782e4208fdbead704e90cd5c2f9c3690b0015f09abc60c321d` |
| Optimized scalar/batch | 139,440 | `62fb75605a3cba04ea217cf04579fb715de1bbc33bc96156f539bcca2446b53f` |

The formatted production flow source has SHA256 `d4ba5a71a25e8301cf8728f2d1a896b727a92ba9905d41b57969c13e3768092e`;
the formatted fixture has SHA256 `b99cfef8eaed5314852c90a768bbc7214913de1369108bdf34f436e990807652`. All formatted source/header hashes, compiler commands and
complete executable hashes are recorded in the metadata's `formatting_equivalence` section.

A focused rebuild and smoke run then passed all eight scenarios with 32 chasers in all three configurations:
**24 cases and 12,288 completed requests**, with zero deferred or unreachable results. Independent Dijkstra checks passed;
all exact result checksums and every recorded work counter matched the original measurements. Smoke timing values are
excluded from the tables. The original seven-round raw data and summaries remain unchanged.

```sh
python3 scripts/pursuit_profile/run.py --samples 1 --warmups 0 --chasers 32 --output /tmp/nouraajd-pursuit-format-smoke
```

## Complete median matrix

All times are milliseconds; lower is better. Speedup is before-scalar median divided by the corresponding after median.
Values below 1.00× indicate a slower median. Minimum/maximum values for every row appear in
[recorded-summary.csv](recorded-summary.csv); every raw sample is in [recorded-results.csv](recorded-results.csv).

| Scenario | Chasers | Turns | Before scalar | After scalar | After batch | Scalar speedup | Batch speedup |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| cold_field | 1 | 1 | 8.990 | 6.025 | 5.872 | 1.49× | 1.53× |
| cold_field | 32 | 1 | 8.605 | 5.632 | 6.153 | 1.53× | 1.40× |
| cold_field | 128 | 1 | 8.812 | 5.774 | 5.969 | 1.53× | 1.48× |
| cold_field | 512 | 1 | 9.352 | 5.991 | 5.930 | 1.56× | 1.58× |
| warm_stationary | 1 | 64 | 0.086 | 0.114 | 0.095 | 0.75× | 0.90× |
| warm_stationary | 32 | 64 | 0.940 | 1.106 | 0.831 | 0.85× | 1.13× |
| warm_stationary | 128 | 64 | 4.716 | 4.800 | 3.841 | 0.98× | 1.23× |
| warm_stationary | 512 | 64 | 15.677 | 17.290 | 12.575 | 0.91× | 1.25× |
| moving_goal | 1 | 12 | 199.431 | 113.069 | 116.919 | 1.76× | 1.71× |
| moving_goal | 32 | 12 | 189.928 | 109.983 | 117.582 | 1.73× | 1.62× |
| moving_goal | 128 | 12 | 183.016 | 115.389 | 111.421 | 1.59× | 1.64× |
| moving_goal | 512 | 12 | 195.060 | 113.607 | 115.593 | 1.72× | 1.69× |
| moving_chasers | 1 | 12 | 195.165 | 112.502 | 114.606 | 1.73× | 1.70× |
| moving_chasers | 32 | 12 | 190.310 | 112.048 | 115.267 | 1.70× | 1.65× |
| moving_chasers | 128 | 12 | 192.005 | 116.701 | 111.760 | 1.65× | 1.72× |
| moving_chasers | 512 | 12 | 194.918 | 113.612 | 119.661 | 1.72× | 1.63× |
| weighted_maze | 1 | 12 | 141.001 | 84.746 | 82.971 | 1.66× | 1.70× |
| weighted_maze | 32 | 12 | 146.183 | 88.119 | 87.253 | 1.66× | 1.68× |
| weighted_maze | 128 | 12 | 153.495 | 92.881 | 93.337 | 1.65× | 1.64× |
| weighted_maze | 512 | 12 | 147.329 | 97.571 | 97.497 | 1.51× | 1.51× |
| terrain_edit | 1 | 12 | 0.124 | 0.081 | 0.093 | 1.52× | 1.33× |
| terrain_edit | 32 | 12 | 0.252 | 0.302 | 0.204 | 0.84× | 1.24× |
| terrain_edit | 128 | 12 | 0.972 | 1.062 | 0.716 | 0.91× | 1.36× |
| terrain_edit | 512 | 12 | 3.033 | 3.279 | 2.301 | 0.92× | 1.32× |
| directed_connectors | 1 | 12 | 1.389 | 0.915 | 0.801 | 1.52× | 1.73× |
| directed_connectors | 32 | 12 | 147.409 | 91.032 | 90.228 | 1.62× | 1.63× |
| directed_connectors | 128 | 12 | 160.923 | 94.688 | 97.325 | 1.70× | 1.65× |
| directed_connectors | 512 | 12 | 173.559 | 99.108 | 100.034 | 1.75× | 1.73× |
| dynamic_provider | 1 | 3 | 14.411 | 10.490 | 10.580 | 1.37× | 1.36× |
| dynamic_provider | 32 | 3 | 23.802 | 19.751 | 19.106 | 1.21× | 1.25× |
| dynamic_provider | 128 | 3 | 54.895 | 49.049 | 48.343 | 1.12× | 1.14× |
| dynamic_provider | 512 | 3 | 172.515 | 164.933 | 166.749 | 1.05× | 1.03× |

## Per-turn view for 128 chasers

These values divide each median total by its number of turns. They are average solver time per routing turn,
not separately sampled per-turn latency or game-frame measurements. Each configuration completes the stated requests
per sample; seven measured samples contribute to each median.

| Scenario | Requests per sample | Before scalar ms/turn | After scalar ms/turn | After batch ms/turn |
| --- | ---: | ---: | ---: | ---: |
| cold_field | 128 | 8.8119 | 5.7740 | 5.9689 |
| warm_stationary | 8,192 | 0.0737 | 0.0750 | 0.0600 |
| moving_goal | 1,536 | 15.2513 | 9.6157 | 9.2851 |
| moving_chasers | 1,536 | 16.0004 | 9.7251 | 9.3133 |
| weighted_maze | 1,536 | 12.7913 | 7.7401 | 7.7781 |
| terrain_edit | 1,536 | 0.0810 | 0.0885 | 0.0596 |
| directed_connectors | 1,536 | 13.4102 | 7.8907 | 8.1104 |
| dynamic_provider | 384 | 18.2984 | 16.3498 | 16.1144 |

For every matrix row, requests per sample equal chasers × turns. Counts and timings for all sample sizes are retained
in the raw and summary CSV files.

## Interpretation and limitations

The largest improvements occur during field construction and repair. Stable heap handles remove coordinate hashing from
heap comparisons/swaps, while fused cell reads fetch walkability and terrain cost together. This experiment measures
the combined implementation change; it does not isolate a causal percentage for each optimization.

Batching saves repeated field acquisition and repeated persistent-goal checks. It is most useful when an already settled
field serves many starts. At 128 chasers, stationary warm queries changed from 4.716 ms to 4.800 ms through scalar
calls and 3.841 ms through the batch API over 8,192 requests. The batch path is 1.23× faster than the old scalar
path. The observed before/after scalar ranges were 4.322–12.052 and 4.660–5.651 ms. Small scalar overhead
changes should be assessed against these ranges and their small absolute cost, rather than generalized to frame time.

Batching is not uniformly faster than the new scalar solver when propagation dominates. Both new columns are reported
separately so improvements in the kernel are not attributed to grouping alone.

The dynamic-provider case retains per-start validation. With 512 chasers all modes perform 6,681,069
revalidations; medians are 172.515 ms before, 164.933 ms after scalar and 166.749 ms after batch. This workload remains
dominated by revalidation. The adapter uses native array reads, so these measurements do not estimate Python-provider
latency. Worker scheduling is outside the harness and has no measured speedup here.

## Equal-work and memory checks

All **1,809,024 timed requests completed** in the final matrix; there were zero deferred, unreachable or failed results.
Each request matched independent reverse Dijkstra on status, exact minimum cost and legality/optimality of the first
step. Before/after scalar/batch checksums matched, including exact first-step choices. Work counters were deterministic
across repetitions within each configuration. Expansion and dynamic-revalidation counts matched across compared modes.

The 128-chaser examples below cover each scenario’s entire timed interval.

| Scenario | Expansions in every mode | Cell reads before | Cell reads after scalar | Cell reads after batch | Peak charged bytes before / after |
| --- | ---: | ---: | ---: | ---: | ---: |
| cold_field | 4,096 | 112,397 | 64,519 | 64,392 | 387,888 / 387,688 |
| warm_stationary | 0 | 16,384 | 16,384 | 8,256 | 387,888 / 387,688 |
| moving_chasers | 65,219 | 2,476,817 | 1,380,616 | 1,379,094 | 390,192 / 389,224 |
| weighted_maze | 57,475 | 1,940,685 | 1,095,821 | 1,094,297 | 347,184 / 347,112 |
| directed_connectors | 57,427 | 1,940,000 | 1,095,399 | 1,093,875 | 347,568 / 347,368 |
| dynamic_provider | 8,192 | 1,676,269 | 1,676,269 | 1,676,269 | 567,848 / 567,648 |

New node/cell/heap counters are included in the CSV. Their baseline values are marked `unavailable`, because the old
production source has no such counters; no invented baseline count is used. Adapter cell reads are measured on both sides.

## Address and undefined-behavior checks

Both exact measured production sources, before later formatting, were also built with
`-O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined`.
All eight scenarios with 32 chasers passed for before scalar, after scalar and after batch (24 configurations), including
all oracle/checksum assertions. Sanitized timings are excluded from the performance comparison.

```sh
ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=halt_on_error=1 python3 scripts/pursuit_profile/run.py --sanitize --samples 1 --warmups 0 --chasers 32 --output /workspace/scratch/adb6135807ac/pursuit-profile-sanitizers-guarded
```

LeakSanitizer initially aborted because this execution host operates under `ptrace`. Leak detection was then explicitly
disabled; the successful runs establish address/undefined-behavior checks, **not leak-checking evidence**. The exact
environment appears in [recorded-sanitizer-metadata.json](recorded-sanitizer-metadata.json), with per-scenario output in
[recorded-sanitizers.csv](recorded-sanitizers.csv).

This isolated profile does not replace native engine regression tests, CI coverage, Windows validation or a live-game
MCP session. Those outcomes must be reported separately.
