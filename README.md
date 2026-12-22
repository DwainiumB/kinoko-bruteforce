# Kinoko CPU brute-forcer

A beam search for Mario Kart Wii time trials. Give it a few finished ghosts of one course and combo, and it writes a
ghost that is as fast as the best of them or faster. It builds the run from the ghosts' own inputs, small stick
changes to them, and splices from one ghost to another.

Races are simulated by [Kinoko](https://github.com/vabold/Kinoko), a re-implementation of the game's physics, on
every CPU core. On a 16-core desktop a full three-lap search takes about half a minute.

**A result is a Kinoko result.** Play the ghost back in Dolphin or on a console before you call it a time.

This is not part of Kinoko and is not supported by its authors.

## What you need

- Windows 10 or 11, 64-bit. The tool does not run on Linux or macOS yet.
- Your own copy of Mario Kart Wii, as a disc image (`.iso`, `.wbfs`, `.rvz`) or as a folder it was extracted to. No
  game files are included, and none may be added to this repository.
- For a disc image: the [Dolphin emulator](https://dolphin-emu.org) on the same PC. Its own DolphinTool opens the
  image. An extracted folder needs nothing.
- A few ghosts (`.rkg`) of the course you want to search, all with the same character and vehicle.

You do not need to install Python or anything else to use the download.

## Quick start

1. Download `kinoko-bruteforce-win64.zip` from the Releases page and unzip it anywhere.
2. Put your ghosts in the `my_ghosts` folder.
3. Drag the `my_ghosts` folder onto `Search.bat`.
4. The first time, it asks where your game is. Drag your disc image, or your extracted game folder, into the window
   and press Enter. If it cannot find Dolphin it asks for your Dolphin folder too. Both answers are remembered.

A window shows the search and tells you where the result was saved (the `runs` folder).

To check that everything is in place, double-click `Search.bat` and press Enter. It lists anything that is missing
and how to fix it.

### The game's files

Only two things are read: `Race/Common.szs` and the course files in `Race/Course`. From a disc image, just those
are copied into a `game` folder next to the tool (about 170 MB). An extracted folder is used where it is.

To set the game up again, or by hand:

```
kinoko-search game "D:\Games\Mario Kart Wii.rvz"
```

You can also set the `KINOKO_FILESYSTEM_ROOT` environment variable to the folder that contains `Race`, or copy the
`Race` folder next to the tool. Either is used before the remembered answer.

### From a command prompt

The same program takes options. In the unzipped folder:

```
kinoko-search my_ghosts
kinoko-search check my_ghosts
```

The rest of this page writes `python cpu_beam.py`, which is how you run it from the source code. With the download,
type `kinoko-search` instead (`kinoko-search check` for `python check.py`, `kinoko-search game` for
`python gamefiles.py`).

## Running from the source code

You need Python 3.10 or newer with numpy (`python -m pip install numpy`), plus the worker:

1. Download this repository.
2. Download `ksw.exe` from the Releases page into the `worker` folder, or build it (see
   [Building the worker](#building-the-worker)).
3. Set up the game's files: `python gamefiles.py <your disc image or extracted game folder>`
4. Put your ghosts in a folder, for example `my_ghosts`, and check everything:

   ```
   python check.py my_ghosts
   ```

   It must end with `All good`.

`Search.bat` works here too: drag a ghost folder onto it.

## Running a search

```
python cpu_beam.py my_ghosts
```

That is all. The three fastest ghosts in the folder are used, and the course, character and vehicle are read from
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

## Building the worker

You only need this if you do not use the released `ksw.exe`. It needs CMake, Ninja and a MinGW-w64 g++ with C++23
(GCC 13 or newer).

```
git submodule update --init
python worker/build.py
```

Kinoko is included as a git submodule, pinned to the commit the worker was written against, so the first command
fetches the right version into the `Kinoko` folder. (Cloning with `git clone --recurse-submodules` does the same.)
If g++ is not on your PATH, add `--mingw-bin <folder with g++.exe>`. Run `python check.py my_ghosts` afterwards.

## Making the download

`package.py` packs the search into `kinoko-search.exe` with PyInstaller and zips it with the worker. See the top of
that file.

## How it works

[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) explains the worker, the shared snapshots and the search.

## Limits

- **Windows only.** The snapshot sharing uses Windows write watch and named shared memory.
- **Tied to one Kinoko commit.** The worker copies a hand-written list of Kinoko's global variables. After updating
  Kinoko, rebuild and run `check.py` before trusting any result.
- **Kinoko's accuracy is the tool's accuracy.** Anything Kinoko does not simulate exactly will not match the game.
- **Written ghosts have no lap splits or Mii.** Only the inputs and the final time are filled in.
- `--policy` (a neural network that proposes inputs) is experimental and no trained policy is included.

## Licence

MIT, see [LICENSE](LICENSE). Kinoko is MIT too; its notice is in [NOTICE](NOTICE).
