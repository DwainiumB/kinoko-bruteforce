# Beam profile and parity checks

Two measurements per backend in Python, native, native, Python order. Times are mean milliseconds, with 16 workers, seed 1 and diverse selection. Full runs include startup and fresh Kinoko verification. Tracing was disabled during timing.

Case | Phase | Python (ms) | C++ path (ms) | Reduction
---|---|---:|---:|---:
single | build | 94.24 | 17.24 | 81.7%
single | select | 40.60 | 8.58 | 78.9%
single | search | 496.06 | 392.01 | 21.0%
single | total | 819.26 | 655.54 | 20.0%
multi | build | 571.87 | 52.72 | 90.8%
multi | select | 285.89 | 20.92 | 92.7%
multi | search | 2570.19 | 1837.10 | 28.5%
multi | total | 2854.33 | 2120.52 | 25.7%

Single uses DS Yoshi Falls and width 16. Multi uses three Luigi Circuit ghosts and width 32. Build and select are parts of the search loop. Short tests on one computer are sensitive to system load.

## Correctness

Seed 1 compares the unmodified implementation with native execution. Seed 2 compares the retained Python backend with the native path using legacy deduplication. Each step checks generated input bytes including lookahead, snapshot parent IDs, labels, and ordered survivor indexes. Final files were replayed in Kinoko.

Case | Seed | Steps | Candidates | Final RKG
---|---:|---:|---:|---
single | 1 | 176 | 14470 | byte-identical
multi | 1 | 207 | 107340 | byte-identical
single | 2 | 176 | 14495 | byte-identical
multi | 2 | 206 | 106770 | byte-identical
## Operation

The standard Beam path automatically uses beam_native.dll through native_beam.py. Existing desktop searches pick up the change when a new optimizer process starts. Each step passes padded inputs, reference positions, parent states and raw NumPy PCG64 words to the native helper. Python continues to own all buffers, compute scores and call the existing physics workers. Protected lineages and stable tie order are preserved. The DLL is loaded from this project directory only.

Run python -B build_beam.py to rebuild with MinGW-w64 g++ and C++20. Stop running optimizations first so Windows can replace the DLL. The build disables floating-point contraction and does not use fast math. The Kinoko worker needs no rebuild.

Use --beam-backend python or --beam-backend native on cpu_beam.py for explicit comparisons. Use --verbose to see the active backend. The KINOKO_BEAM_BACKEND environment variable also works with the unified optimizer. Auto uses Python for missing or incompatible libraries, policy search, hold, SMT and reverse children, custom search windows, partial or foreign ghosts, state alignment and Pareto ranking. Native selection requests Python for nonfinite or ambiguous boundary cases. A forced native configuration rejects unsupported generation settings.

Run python -B test_native_beam.py for fast selection and fallback checks. To repeat a short profile, use a new output folder for each invocation.

    python -B profile_beam.py runs/beam-py-example --backend python
    python -B profile_beam.py runs/beam-cpp-example --backend native

Use --trace to record step fingerprints, which adds overhead. The original cpu_beam.py and its seed 1 fingerprints are in runs/beam-reference. Only the tested inputs are confirmed byte-identical. Timed adaptive runs may choose different stages as relative performance changes.
