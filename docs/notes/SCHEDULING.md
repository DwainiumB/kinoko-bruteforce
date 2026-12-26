# Worker scheduling and replay reuse

The comparison baseline is the physics-aware optimizer with the Phase 3 native mutation helper and pulse snapshots already installed. The four files changed in this pass are backed up under runs/phase3/before-scheduling.

## Changes

* A verified input retains a private read-only copy of the trajectory through the first finish row and the worker page count. Recovery uses that copy for its reference and sizes the cold snapshot pool from the measured heap usage. Saved improvements and final results still undergo fresh replay.
* Rolling starts from the nearest available valid Recovery anchor. Slot 2 holds a clean fallback point. Slots 0 and 1 alternate between the current state and the state after the proposed locked step. Proof candidates share that step and simulate just their variable continuation. If a locked prefix hits a respawn or finish, the full proof simulation is retained.
* For variable-length pulse jobs, the worker queue starts longer jobs first and assigns one job per claim. Explicit input, output and snapshot indices keep result order stable. Short uniform jobs can use pairs. The worker count and explicit batch overrides remain unchanged.

## Fixed-work check

WGM 1:44.983, 16 workers, seed 27, last 560 frames, 32 samples, 8 corrections, one Recovery pass including rolling. Two trials per version, in old/new/new/old order. Runtime is the mean after imports, including optimizer startup and verification. Single-job counters cover the search pool only, excluding the separate verification processes.

| Metric | Before | After | Reduction |
|---|---:|---:|---:|
| Single-job search frames | 42,106 | 9,882 | 76.5% |
| Single-job worker time | 256.45 ms | 68.48 ms | 73.3% |
| Multi-job worker time | 1.367 s | 1.296 s | 5.2% |
| All search pool frames | 1,459,398 | 1,382,774 | 5.25% |
| Total runtime | 2.609 s | 2.288 s | 12.3% |

These are combined changes on one short workload. The multi-job time includes the effect of less repeated simulation. Timing varied between sessions. Timed searches may complete more work and consequently find different results.

Run from the project folder with a fresh output directory using `python -B runs/phase3/schedule_check.py runs/phase3/schedule-recheck`. See runs/phase3/schedule-pairs for the measured trials. Each run checks the baseline RKG bytes and CSV data except elapsed_s. The separate worker sweep in runs/phase3/scheduled checked 8, 16 and 24 workers plus an explicit batch of one. The rolling comparison of runs/phase3/native and runs/phase3/scheduled-rolling matched 22 files across all three WGM inputs and a controlled retention case. Normal and wide pulse tests, island reproducibility and exact resume also passed.
