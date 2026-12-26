# Experimental rail trajectory cache

Off by default. To enable for the current PowerShell session, run

    $env:KINOKO_RAIL_CACHE='1'

Launch the optimizer from that shell. To disable it, set the variable to '0'. Only search engines on course IDs 7 (Wario's Gold Mine) and 11 (Maple Treeway) select worker/ksw-rail.exe. Replays and final verification use the standard worker. Other courses keep the standard worker.

The separate build replaces only the smooth rail cubic Bezier evaluation in a temporary copy of Kinoko's RailInterpolator.cc. Each process keeps 8192 direct-mapped entries outside the race heap. Entries compare the segment address, exact curve parameter bits, direction and all four control points. Hits return the position and tangent. Time advancement, speed, rail transitions, deferred rotations, collision checks and race RNG still run locally. No cache entry stores or restores an entire actor. Linear rails bypass the cache. Hits and misses append two counters to the go reply and do not change the result rows.

Rebuild from the project root with python -B worker/build_rail.py Kinoko using the pinned submodule, matching prebuilt build/liblibkinoko.a and MinGW. Rebuild after any worker or Kinoko source changes. The installed ksw.exe is untouched.

Run python -B test_rail.py for full replays and six snapshots with five continuations each per track. The test includes WGM frame 1715, X -7. Run python -B runs/rail_cache/check.py new_run with an unused run name for paired eight-worker Rolling trials. These compare RKG bytes and CSV data except elapsed_s. Outputs are under runs/rail_cache.

Seed 27, 560-frame suffix, 32 samples per configuration. WGM searched 303788 frames and matched six files with 6635742 hits and 1181631 misses. Maple Treeway searched 388519 frames and matched nine files with 744066 hits and 32972 misses. One timing pair per track showed 0.8726 to 0.8869 s on WGM and 1.1295 to 1.1050 s on Maple Treeway. This is a correctness smoke test. No repeatable speedup has been established.
