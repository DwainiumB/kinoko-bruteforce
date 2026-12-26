# Short fixed-work check

DS Yoshi Falls, Spear, seed 0, 16 workers, beam 16, 12 edits per window, one local pass, limit 8. Each row is the mean of two old and two new runs in ABBA order. Each run includes worker startup and verification. Wall time uses perf_counter. Python host CPU includes NumPy. Average worker cores equal summed worker CPU seconds divided by elapsed seconds. The counters are approximate on short runs.

Mode | Old seconds | New seconds | Time saved | Python CPU old / new (s) | Worker cores old / new | Output
---|---:|---:|---:|---:|---:|---
beam | 1.540 | 1.460 | 5.2% | 0.703 / 0.609 | 2.45 / 2.32 | identical
refine | 1.652 | 1.234 | 25.3% | 0.391 / 0.305 | 2.11 / 2.41 | identical
recovery | 3.036 | 2.369 | 21.9% | 0.594 / 0.453 | 3.64 / 4.23 | identical
auto | 5.535 | 3.882 | 29.9% | 1.531 / 0.984 | 3.15 / 3.98 | identical

Identical means all four final RKG files in the row matched byte for byte. This measures fixed search settings with reduced redundant work, not equal simulated frame counts. It does not predict results for other courses, budgets or background loads.
## Implementation notes

- Worker processes are reused inside one Auto search, timed trial or continuous session for the same race and compatible buffer sizes. Fresh replay verification is separate. Existing processes finish their current session on their original code.
- Small dispatches grab one job at a time and only wake workers with potential work. The shared queue still distributes larger batches in pairs.
- Local searches cache bounded prefix snapshots, discarding snapshots beyond a changed window. Saturated steering pulses identical to the reference reuse its score. Recovery reads only final states for trajectory scoring, while complete suffix trials still inspect finish frames.
- Input validation reuses the most recent matching file contents within a single optimizer call. New verified ghosts and final output still receive independent replay checks.

## Repeating a short check

Run python -B perf_check.py runs/my-profile --profile for per-mode cProfile text and process CPU metrics. Choose a fresh output path. Omit --profile for timings without cProfile. Add --modes auto to time only Auto. The profiling helper uses psutil, which is already installed on the development PC. The optimizer has no new runtime dependency.

Initial profile reports are in runs/perf-profile. Source snapshots for the earlier implementation are in runs/perf-before/code. Paired runs are in runs/perf-old1, runs/perf-new1, runs/perf-new2 and runs/perf-old2. Run python -B test_performance.py for the short snapshot, worker and recovery checks.
