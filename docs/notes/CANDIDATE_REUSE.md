# Exact candidate reuse

Recovery and Refine allocate a bounded results cache after preparing each window. The key contains every input bit through the last editable frame, padded with that window's unchanged suffix. The starting snapshot, remaining inputs and reference are fixed for the lifetime of the cache. A new window always starts empty, even when the same snapshot slot number is reused. Eviction can cause another simulation. It cannot substitute a different candidate.

Direct races supply finish scores, unmodified pulse endpoints and gate scores. Pulse batches simulate only distinct byte sequences and restore duplicate ranks. Gate search and island evolution reuse matching scores across stages and generations. A gate score alone never qualifies as a finish. Rolling search reuses completed finish evaluations, including the frame offset of a shared proof prefix. Fresh replay of saved improvements is unchanged.

Deterministic Beam children share work only within one expansion and one parent slot with identical segment and look-ahead bytes. Ranking, parent caps and protected ghost entries still see the full candidate list. Policy-driven Beam bypasses reuse because sampling has per-child seeds.

## Short checks

WGM 1:44.983, seed 27, 16 workers, 560 frames, one Recovery pass, 32 samples and limit 8. The baseline is the version after the scheduling changes. Two trials per version alternated old/new/new/old. Search pool frame counts exclude independent verification. Logical candidate counts in the logs are unchanged.

| Metric | Before | After |
|---|---:|---:|
| Simulated search frames | 1,382,774 | 1,256,680 |
| Worker snapshot loads | 8,107 | 7,471 |
| Mean worker CPU seconds | 9.617 | 8.742 |
| Mean total seconds | 1.554 | 1.733 |

The two new trials took 1.994 and 1.472 seconds. The measured reduction in work did not establish faster end-to-end execution. See runs/reuse/paired for raw measurements and runs/reuse/before for baseline source.

From the project root run `python -B test_reuse.py` for exact input matching, parent isolation, wall probes, gate and finish separation and slot replacement. Use `python -B runs/phase3/reuse_check.py runs/reuse/another-pair` with a fresh output path to repeat the short comparison. The Beam and three-ghost rolling comparisons checked RKG bytes and CSV fields other than elapsed_s. Timing and output paths can differ. Time-limited searches can explore different numbers of candidates.
