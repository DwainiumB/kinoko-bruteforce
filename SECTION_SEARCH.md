# Section search

Section search works on one section of a ghost deeply. The other modes try a few edits everywhere. This one puts
thousands of runs per generation into one window, using the methods that worked on Wario's Gold Mine. Nothing in it is
specific to that course: the finish line, last checkpoint, fall height, landings and good end frames come from the ghost and track.

Frames are numbered like in the web viewer, with the intro and countdown: GO is frame 413. `checkpoint.json` counts from GO. Results are Kinoko-only, not checked in Dolphin.

## Use

Open the folder with `teresa-search.exe`, type `cmd` in the address bar and press Enter. Then type one of these, with the path of your ghost:

    teresa-search section GHOST.rkg --list                                good frames to end a section on
    teresa-search section GHOST.rkg --last 130 --minutes 20               the ending, scored on the finish
    teresa-search section GHOST.rkg --from 5843 --to 6063                 a section in the middle
    teresa-search section GHOST.rkg --from 5843 --to 6063 --carry         ... and take its lead to the finish
    teresa-search section GHOST.rkg --walk 6113 --minutes 10              ending first, then further back step by step

Start with the ending. It is the only place where every gain counts directly. Give it 10 to 20 minutes and more than one
`--seed`: short runs depend a lot on luck. Then use `--walk`, then single sections with `--carry`.

The desktop app has it too: Ending, Section and Walk back. See `DESKTOP.md`.

Each run gets a folder under `runs` (or `--out`): `search.log`, `checkpoint.json`, `result.json`, `TRACK-VEHICLE-best.rkg`, such as `MH-Flame-Runner-best.rkg` (the input until the finish
gets faster), and `line-FRAME.npy` for a lead in the middle of the race. `--line line-FRAME.npy` plays that lead first and goes on from it.

Faster finishes are saved while the search runs. Ctrl+C stops it and keeps them. `--resume RUN` goes on from the best ghost, `--repeat`
keeps searching an ending with new random numbers, and `--seconds` limits the whole run.

## What it does, and the WGM lesson behind it

| Part | Why |
|---|---|
| 4096 runs per generation on 6 islands, one window | Small populations never left the ghost's own line |
| Soft islands: a run that misses the last checkpoint or falls too low still gets a score | Faster endings are first found as runs that do not count |
| Soft islands cycle from lenient to strict (`--cycle`) | New here. Fixed ones collapsed onto the best line. See the test below |
| Exploring islands: no sharing, restart when stuck (`--explore`, `--restart`) | Otherwise all islands end on one line |
| Edits that move hop, drift, trick and item edges, slide the rest of the window, or shift everything after a landing | Real gains changed several inputs together |
| Half of the main islands' children edit one 80 or 40-frame window that sweeps back from the end | The part of the recovery mode that worked |
| Section ends are moved to steady ground (`--exact-row` turns it off) | Leads measured in the air, a drift or a boost often vanish |
| Same line, height, heading, drift and charge, and still ahead 30 frames later (`--after`) | Early arrivals with less charge or a boost started early are fake leads |
| Proof: the ghost's own inputs are played after every section | Shows how far the lead really lasts |
| `--carry`: from one whole frame up, match the ghost's state N frames early and replay its inputs N frames early | Leads under a frame bleed away. Whole frames can be carried |
| Items stay on the ghost's frames in sections, and are free in finish searches (`--lock-items`) | Otherwise a section search just burns a mushroom early |
| `--focus A,B` | Wall tricks and take-offs need bigger changes in a few frames |
| `--loose`, `--side-free`, `--push` | Bats and other pushes: count boost left at the end, not only time |
| `--wheelie-rule` | Costs .3 ms per extra frame of turning in a wheelie without a boost, in sections |
| Every saved ghost is replayed from the file by a fresh worker | A gain only counts if the file replays to it |

## Tests, 25 December 2026 (WGM no-glitch 3 laps, community 1:44.983)

Frames 6578 to the finish. Three seeds side by side, 5 workers each, 2.2 minutes:

| Search | Saved per seed (ms) | Mean |
|---|---|---|
| Our earlier WGM finish search | 4.98, 5.25, 5.20 | 5.14 |
| This one, fixed soft islands | 5.22, 5.22, 5.55 | 5.33 |
| This one, cycling soft islands (default) | 11.82, 17.72, 0.07 | 9.87 |
| Same, three soft islands | 3.58, 10.63, 9.09 | 7.77 |

All 16 cores:

| Run | Time | Result |
|---|---|---|
| Ending of the 1:44.983 | 10 min | 42.34 ms saved, 1:44.941 (exact 104940.478), still improving. Last mushroom 3 frames earlier |
| Ending of our 1:44.886 | 4 min | 0.027 ms saved, still 1:44.886 |
| Frames 5423-5645 of the 1:44.983 with `--carry` | 4.5 min | 3.1 ms ahead at 5645, 0.5 at 5827, lost in the wall trick. No faster finish |
| Two-frame lead at frame 6063 (from our 1:44.886) carried on the 1:44.919, 0.8 min per search, 8 workers | 4.6 min | 1:44.910, 8.97 ms saved: about a quarter of the lead survived |
| Two-frame lead at frame 5645, same settings | 3.2 min | Lost on the climb and wall trick. No faster finish |

For comparison, the recovery mode saved at most 4.17 ms on the same ghost in 20 minutes.

## Limits

- Tested on one track and a bike. Other tracks and karts should work, but have not been tried.
- `--carry` works, but keeps only part of a lead with short searches. Give it several minutes per search, and expect trouble at wall tricks.
- `--focus`, `--loose`, `--push`, and `--walk` are ported or combined from tools that worked, but were not benchmarked here.
- A lead under one frame in the middle of the race usually does not reach the finish. The tool says so instead of hiding it.
- Three-lap manual ghosts only. Lap splits and Mii data in saved ghosts are blank, as with the other modes.
