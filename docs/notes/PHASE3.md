# Phase 3 performance check

**Phase 3 is closed.** The current production defaults are retained. Reopen performance work when a real search reveals a measurable bottleneck.

The completed work includes native population management, [worker scheduling](SCHEDULING.md), session-scoped engine and replay reuse, [candidate reuse](CANDIDATE_REUSE.md) and [steering-pulse snapshots](PULSES.md). Final ghost verification still uses a fresh worker.

[Small-batch pipelining](SMALL_BATCH.md) and the [rail trajectory cache](RAIL_CACHE.md) remain opt-in. Neither showed a repeatable speedup. The final cache checks matched 60 snapshot continuations and 15 integrated files across WGM and Maple Treeway, excluding elapsed time in logs. These were short fixed-work tests.

## Initial performance check

The baseline is the local physics-aware optimizer immediately before these changes. Measurements used Wario's Gold Mine 1:44.983, seed 27, 8 workers, the last 560 frames, one pass, 32 samples and correction limit 8. The input is runs/exact-refine/input.rkg. Recovery includes a rolling sweep.

## Profile before changes

The cProfile Recovery run spent 1.918 s in CpuEngine.run out of 2.477 s in recover.run. This includes waiting for Kinoko jobs. Pulse recovery accounted for 0.767 s including simulation. The largest Python search cost was 2,852 island mutations taking 0.111 s cumulatively. In rolling-only mode 1,953 mutations took 0.070 s. The Recovery profile recorded 0.048 s for crossing, 0.018 s for driving proposals and 0.006 s for checkpoint lead. Timings overlap and should not be added. Gate math, physics proposals and checkpoint matching remain in NumPy and Python.

## Changes

* search_native.cpp moves mutation of stick ranges, drift edges and tick quantization into a CPython extension. Random draws use the existing generator in the same order. Build with `python build_search.py` on Windows using MinGW and matching CPython development headers. The included extension is for CPython 3.11 x64 on Windows. A missing extension falls back to Python. Set KINOKO_PY_MUTATIONS=1 before launch to force Python mutation.
* Recovery stores common edit prefixes in temporary native snapshot slots 33 through 63. Multiple pulse variants resume from the same state. This reserves 31 additional slots if the pool did not already have them, roughly 16 MiB of mapped address space in this test.
* Rolling search reuses the current verified trajectory instead of replaying it again at sweep startup.

## Unprofiled wall time

Two runs per version in before, after, after, before order. Timed optimizer.run after imports, including worker creation and verification. These are short fixed-work measurements, not a general speed guarantee.

| Search | Before | After | Time reduction | Simulated frames before | After |
|---|---:|---:|---:|---:|---:|
| Recovery | 2.236 s | 1.859 s | 16.9% | 1,819,135 | 1,486,218 |
| Rolling | 0.898 s | 0.777 s | 13.5% | 381,913 | 375,208 |

The installed mutation microbenchmark measured 43.156 ms in Python and 9.785 ms in C++ per 4,000 mutations (median of five). Run `python -B test_search_native.py` to repeat the timing and 2,000 byte and random-state comparisons.

## Verification

The fixed-work before and after runs produced identical RKG bytes and CSV fields except elapsed_s. The Python fallback matched the Recovery baseline too. Rolling regression runs compared all three WGM ghosts plus the controlled retention fixture. Normal and wide pulse repair checks matched 5 and 39 ranked patches respectively. Timed sessions can change their results because a faster search can execute more work before a deadline.

The runs/phase3 folder contains the profiles, baseline sources, logs, checksums and the two measurement scripts. From the project root run `python -B runs/phase3/compare.py` to recheck saved results. The original profiles are rolling.prof and recovery.prof.
