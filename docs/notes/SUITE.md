# Equal-time benchmark suite

From the project folder, run BenchmarkSuite.bat or use PowerShell.

    python suite.py
    python suite.py --seconds 60 --workers 16 --seeds 0 1 2 --modes auto refine recovery
    python suite.py --cases "my test ghosts" --seconds 30 --modes beam --dedup legacy

The first command runs 20 trials, about four minutes plus checks. The second reserves 90 minutes of search for the ten supplied cases. The earlier benchmark.py remains the original Quick comparison. The new suite tests the unified optimizer.

## Test cases

Each RKG in suite-inputs is a separate test. The ghosts belong to their players and are not in the repository, so make the folder and add your own. The ten cases used here cover Koopa Cape, Maple Treeway, N64 Bowser's Castle, Rainbow Road and DS Yoshi Falls. The three first courses each have a Spear and a Flame Runner run. Rainbow Road pairs a Flame Flyer with a Shooting Star. DS Yoshi Falls pairs a Flame Flyer with a Spear.

Supply --cases with a directory of matching-format files to replace this set. Only files ending in .rkg directly in that directory are selected. Every input must be a completed three-lap manual ghost and must replay exactly in Kinoko. Invalid sets stop in preflight. No input is modified. Each case uses a single starting ghost, so this suite does not exercise multi-ghost grafting.

## Protocol

The suite runs serially, shuffling case, seed and mode combinations with a fixed ordering seed. Each combination receives a fresh wall-clock allowance and the same worker count. Startup within the optimizer, search, serialization and in-search checks count toward the deadline. Preflight and the final independent replay are outside the clock. A running native batch can finish after the cutoff. Its late result is discarded. elapsed_s includes shutdown. frames counts executed simulation frames including checks inside the trial and any last batch. Time budgets do not guarantee identical frame counts or CPU usage. Run with the machine otherwise idle for reduced noise.

Auto uses the actual optimizer pipeline with a compact benchmark configuration. It uses beam width 16, one local pass per stage, 12 proposals per window and a limit of eight corrections. These settings allow all stages to run on a short budget. Increase --beam, --samples, --limit and --seconds for larger tests. Use --wide for expanded recovery. After a complete cycle the fastest verified ghost becomes the next input and the seed advances by 100003. Seeds identify starting conditions. Timing and machine load can change how many cycles finish.

## Results

Every invocation creates a new runs/suite-* folder. config.json records settings and hashes. results.csv has one row per trial. Summary.md groups gains by mode, track and vehicle. The authoritative replay is verified.rkg in each trial folder. Intermediate cycle folders may be incomplete when the deadline interrupts a stage. Failures are logged separately and never counted as ties. To rebuild a summary use python suite_report.py followed by a run directory.

Compare modes on the same inputs, seeds, workers and budget. A larger gain can reflect a less optimized starting ghost or a different route. These are Kinoko measurements, with no Dolphin verification.

Adaptive is available with --modes auto beam adaptive. See [ADAPTIVE.md](ADAPTIVE.md) for its per-stage seed streams and allocation.csv.
