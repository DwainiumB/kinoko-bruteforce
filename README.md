# Teresa

Makes Mario Kart Wii time trial ghosts faster. Load a finished ghost, choose which part of the race to improve, and
watch the gains come in. Every ghost it saves has been replayed to its time.

![Teresa with a Moonview Highway ghost loaded](docs/teresa.png)

Races are simulated by [Kinoko](https://github.com/vabold/Kinoko), a re-implementation of the game's physics, on
every CPU core. This is not part of Kinoko and is not supported by its authors.

**A result is a Kinoko result.** Play the ghost back in Dolphin or on a console before you call it a time.

Teresa was called Kinoko CPU brute-forcer up to version 0.1.0. That beam search is still included.

## What you need

- Windows 10 or 11, 64-bit. You do not need Python to use the download.
- Your own copy of Mario Kart Wii, as a disc image (`.iso`, `.wbfs`, `.rvz`) or as a folder it was extracted to. No
  game files are included, and none may be added to this repository.
- For a disc image: the [Dolphin emulator](https://dolphin-emu.org) on the same PC, and about 200 MB of space.
- A finished three-lap ghost (`.rkg`), driven with manual drift.

## Quick start

1. Download `Teresa-win64.zip` from the [Releases page](https://github.com/DwainiumB/kinoko-bruteforce/releases) and
   unzip the whole folder somewhere you can write to.
2. Double-click `Teresa.exe`. It is not signed, so Windows may warn you the first time: choose More info, then Run
   anyway.
3. Choose your disc image or game folder when it asks. It asks only once.
4. Drop your ghost on the window, choose what to improve and press Start.

Results are saved in the `runs` folder. The [desktop guide](DESKTOP.md) explains every search and setting.

### Legal inputs only

The game sets the hop/drift input itself, and only while A and B (or R) are both held. Every search follows that rule,
and a ghost that breaks it is refused.

### From a command prompt

`teresa-search.exe`, in the same folder, runs the searches without the app:

```
teresa-search section GHOST.rkg --last 130 --minutes 20
teresa-search race my_ghosts
teresa-search check my_ghosts
```

[SECTION_SEARCH.md](SECTION_SEARCH.md) covers sections and endings, which find the most on an already strong ghost.
Add `--help` after `race` or `section` for all options.

## Running from the source code

You need 64-bit Python 3.11 with numpy (`python -m pip install numpy`). The compiled workers are included.

1. Download this repository.
2. Double-click `Teresa.bat`. If nothing opens, run `python -B desktop.py` to see why.

`python teresa_search.py` takes the same commands as `teresa-search`. `Optimize.bat`, `Refine.bat`, `Recover.bat` and
`BenchmarkSuite.bat` start single tools.

## Beam search over several ghosts

The original search builds a run from several ghosts of one course and combo: their own inputs, small stick changes,
and splices from one ghost to another. From the source code, drag a folder of ghosts onto `Search.bat`, or run:

```
python gamefiles.py <your disc image or extracted game folder>
python cpu_beam.py my_ghosts
```

The three fastest ghosts in the folder are used, and the course, character and vehicle are read from
them. You will see something like this:

```
Luigi Circuit, Funky Kong on the Spear: 3 ghosts, effort normal, 16 workers
  1:08.733  ghost-a.rkg
  1:08.736  ghost-b.rkg
  1:08.754  ghost-c.rkg
Searching...
    4%  lap 1 of 3  1s
   ...
   97%  lap 3 of 3  25s
  found a finish: 1:08.722

Found 1:08.722: 0.011s faster than your best ghost (1:08.733). (search 25s, 26s in all)
Saved to runs\luigi-circuit_1-08-722.rkg
Checked: the saved ghost replays to 1:08.722 from the start line.
Verified on kinoko.
```

### How hard to search

| Command | What it does | Luigi Circuit, 16 cores |
| --- | --- | --- |
| `python cpu_beam.py my_ghosts --effort quick` | A fast first look, from the 2 fastest ghosts. | 7 s, found 1:08.727 |
| `python cpu_beam.py my_ghosts` | The normal search, from the 3 fastest ghosts. | 25 s, found 1:08.722 |
| `python cpu_beam.py my_ghosts --effort deep` | A wider search, from the 5 fastest ghosts. | 81 s, found 1:08.718 |

Ghosts that take different lines give the search more to work with than several near-copies of one run.

### Other everyday options

| Option | Meaning |
| --- | --- |
| `--out FILE` | Where to save the result. The default is `runs/<course>_<time>.rkg`. |
| `--top-ghosts N` | Use the N fastest ghosts of the folder. |
| `--no-grafts` | Do not splice one ghost's inputs into another's run; only vary each ghost on its own. |
| `--workers N` | Worker processes. The default is one per processor core. |
| `--seed N` | The same options and seed always give the same result; another seed gives another try. |
| `--start-rkg FILE --start-frame N` | Start from frame N of an existing run instead of the start line. |
| `--verbose` | Also print the search's own numbers for every step. |

`python cpu_beam.py --help-all` lists every option, including the ones for searching a single section of a track
and for changing how runs are scored. Those are for experienced users.

## Building the compiled parts

You only need this after changing the C++ code. It needs CMake, Ninja and a MinGW-w64 g++ with C++23 (GCC 13 or newer).

```
git submodule update --init
python worker/build.py
python worker/build_rail.py Kinoko
```

Kinoko is a git submodule, pinned to the commit the worker was written against. If g++ is not on your PATH, add
`--mingw-bin <folder with g++.exe>` to `worker/build.py`. Run `python check.py my_ghosts` afterwards. `build_beam.py`,
`build_pulses.py` and `build_search.py` build the three helper libraries.

## Making the download

`package.py` makes `dist/Teresa-win64.zip`; see the top of that file. `test_package.py` then tries the zip the way a new
user gets it.

## How it works

[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) explains the worker, the shared snapshots and the beam search. The
[development notes](docs/notes/README.md) cover the other searches, with tests and measurements.

## Limits

- **Windows only.** The snapshot sharing uses Windows write watch and named shared memory.
- **Tied to one Kinoko commit.** The worker copies a hand-written list of Kinoko's global variables. After updating
  Kinoko, rebuild and run `check.py` before trusting any result.
- **Kinoko's accuracy is the tool's accuracy.** Anything Kinoko does not simulate exactly will not match the game.
- **Written ghosts have no lap splits or Mii.** Only the inputs and the final time are filled in.
- `--policy` (a neural network that proposes inputs) is experimental and no trained policy is included.

## Licence

MIT, see [LICENSE](LICENSE). Kinoko is MIT too; its notice is in [NOTICE](NOTICE).
