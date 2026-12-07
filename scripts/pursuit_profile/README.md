# Isolated pursuit solver profile

The final recorded comparison, raw samples and source hashes are in [recorded-report.md](recorded-report.md).

This opt-in harness compiles the production `CNavigationFlow.cpp` and its public header unchanged. It measures the
flow solver behind a small deterministic map/snapshot adapter. It does **not** build or measure the full game,
`CNavigationService`, snapshot chunk caching and locks, Python factories, controller scheduling, rendering, or map turns.

The production `CNavigation.h` declarations, coordinate hash and allocator templates are included unchanged. The runner
extracts the exact `Coords` definition/constants and navigation budget implementations from each source revision to
avoid the unrelated SDL/Python header dependencies. Generated extracts and source copies are retained in the output
directory. The adapter implements four-neighbor bounded maps, directed connector fees, mutation journals and mutable
unversioned cell providers. Its storage is outside the navigation budget; the reported peak is the production flow
solver's charged storage, not full-game navigation memory.

## Run

From the repository root, with Python 3 and a C++20 GCC compiler available:

```sh
python3 scripts/pursuit_profile/run.py --baseline 36e2873cb035b8cbd29e6b28dc804d14222f2030 --output /tmp/nouraajd-pursuit-profile
```

The destination must not already exist. By default the after version is a copied snapshot of the current working tree;
`--after COMMIT` selects a fixed revision instead. No repository sources are edited. `--baseline-only` records the old
solver before any implementation changes. Both versions use the same compiler, `-O3 -DNDEBUG -march=native -pthread`,
without LTO. Source SHA256 hashes, exact compiler commands, compiler version, CPU information and affinity are recorded.

One warmup and seven measured rounds use a fixed randomized order across workloads and versions. Each sample starts a
fresh process, constructs its fixed fixture, warms its field where specified, then times only requested solver calls. Fixture setup,
snapshot construction, independent oracle calculation and result checks are outside the timed interval. The first call
that builds the field is verified but excluded from the timing except in `cold_field`, where its single timed turn
includes the initial field construction. Time is summed over 64 turns for stationary targets, 12 turns for moving/edited
maps, and three turns for dynamic providers. In `moving_chasers`, each start advances to its verified returned step
after every query while the target moves. Other cases retain fixed starts. Every implementation receives identical
requests and must return identical checksums. These are routing-work identifiers, not committed game turns.

## Workloads and verification

The default matrix uses 1, 32, 128 and 512 distinct chaser positions on 64-by-64 maps:

| Workload | Behavior |
| --- | --- |
| `cold_field` | First requested field construction and its initial chaser queries |
| `warm_stationary` | Repeated queries against an already settled field with a fixed target |
| `moving_goal` | The target alternates between neighboring destinations |
| `moving_chasers` | Target alternates while all chasers advance along their returned routes |
| `weighted_maze` | Alternating target on weighted terrain with bent passages |
| `terrain_edit` | One cell alternates between blocked and passable with journaled revisions |
| `directed_connectors` | Weighted maze with directed long-distance connectors and unequal reverse fees |
| `dynamic_provider` | Unversioned live cell-cost changes requiring revalidation |

Every timed request is checked against an independent reverse Dijkstra implementation over the raw fixture. Checks
cover result status, exact minimum cost and whether the returned first step belongs to an optimal legal route. The
driver also requires identical request/completion/unreachable/deferred counts and identical result checksums across
all compared versions and modes. The maps are small enough that the matrix is expected to complete without deferring.
It therefore does not replace the engine's work-limit, lifetime, shutdown, exception and asynchronous integration tests.

The output includes per-sample milliseconds, complete request counts, result checksums, expansions, repairs/rebuilds,
cache hits, peak charged bytes, dynamic samples/revalidations and adapter cell reads. `results.csv` contains raw samples;
`summary.csv` reports median/minimum/maximum. Wall-clock values are diagnostics, never CI performance gates. Comparing
before scalar with after scalar isolates the new solver implementation; after batch is reported as an additional API
mode and must be identified separately.

## Sanitizers

For focused memory/undefined-behavior checks of both production solvers and their adapters:

```sh
python3 scripts/pursuit_profile/run.py --sanitize --samples 1 --warmups 0 --chasers 32 --output /tmp/nouraajd-pursuit-sanitizers
```

This uses `-O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined` with the same scenario/oracle checks. Sanitized
timings are not comparable with optimized timings. Native engine tests, coverage and platform validation remain separate.
On hosts that run under `ptrace`, LeakSanitizer cannot operate. An explicitly recorded `ASAN_OPTIONS=detect_leaks=0`
allows address/undefined-behavior checks to run there; it does not provide leak-checking evidence. Sanitizer environment
variables are retained in `metadata.json`.
