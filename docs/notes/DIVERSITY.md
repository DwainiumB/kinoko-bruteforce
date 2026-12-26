# State diversity experiment

Run from the project folder in PowerShell. It uses the extracted Race data named in settings.json.

    python cpu_beam.py ghosts --effort quick --top-ghosts 3 --seed 0
    python cpu_beam.py ghosts --effort quick --top-ghosts 3 --seed 0 --dedup legacy
    python test_selection.py
    python benchmark.py

The benchmark creates a new timestamped folder with paired logs, ghosts and results.md. The initial runs are in bench. baseline.py is the unmodified original search. Search.bat uses the updated source by default.

## What changed

The diverse selector keeps the original ordering. A second candidate can occupy the same X/Z, speed and drift bucket if its heading (5 degree bins), height (20 units), status flags except throttle and brake, MT/SMT charge stages, mushroom stock or hop direction differs. It examines the state after the segment, before lookahead. Only one extra candidate is allowed per bucket and at most one eighth of the beam can be used this way. With fewer than eight slots the algorithm falls back to legacy behavior. Parent limits and protected ghost lineages are unchanged. Protected originals can still exceed the nominal beam size.

The quota and bin widths are experimental. Quantization can still split nearby states across boundaries or merge distinct trajectories. Angular velocity and exact boost timers are unavailable in the current result rows.
