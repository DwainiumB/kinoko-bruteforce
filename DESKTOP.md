# Teresa desktop

Double-click `Teresa.exe`. Keep it together with the other files it came with. It runs on 64-bit Windows 10 or 11 and does not need Python.

## First start

The app asks for your own copy of Mario Kart Wii. You do this once. Choose one, or drop it on the window:

- **A disc image** (ISO, WBFS, RVZ, WIA, GCZ or CISO). Only the race files are copied into the `game` folder here, about 200 MB. This needs [Dolphin](https://dolphin-emu.org) on the computer. If the app cannot find it, it asks for your `Dolphin.exe`.
- **An extracted game folder**, one with `Race\Common.szs` in it. The files are used where they are.

**File > Game files** changes this later. `teresa-search game DISC_IMAGE_OR_FOLDER` does the same from the command line.

## A search in four steps

1. **Load a ghost.** Drop a finished three-lap `.rkg` driven with manual drift anywhere on the window, or press Open ghost. Several files or a folder give a list to choose from.
2. **Choose what to improve** in the Search list:
   - **Ending** searches the last frames before the finish (130 by default). A new search starts after each one ends, until you press Stop or the time limit is reached. Start here with a very fast ghost.
   - **Section** searches between two frames, then tries to carry the lead to the finish. It ends by itself.
   - **Walk back** starts at the ending and works back to a frame. It ends by itself.
   - **Whole race** makes small fixes along the whole race with the Adaptive, Auto, Beam, Refine or Recovery method. Best for normal player ghosts.
3. **Press Start.** Pause freezes the search and its clock. Stop keeps everything found so far. So does closing the window.
4. **Export.** Select a line in the list and press Export selected, or double-click the line.

## The race timeline

It shows speed, laps, landings and item uses. Frames are numbered like in the web viewer, with the intro and countdown: GO is frame 413. Move the mouse over it to read a frame. The grey strip below the speed line is steady ground, the best place to end a section. The blue area is the part to be searched:

- Section: drag from start to end. Drag to the right edge (or type the finish frame) to search up to the finish; that repeats like Ending.
- Ending and Walk back: click where the search should begin.

You can also type the frames.

## Settings

The time limit is in minutes; `90s`, `10m` and `2h` also work, and 0 means no limit. Pauses do not count. **More settings** holds the rest. Rest the mouse on any setting for an explanation.

**View** switches between Light and Dark. Match Windows, the default, uses whichever Windows is set to. The choice is remembered.

## Continuing

When a search ends or you stop it, **Open folder** appears under the results and opens the folder of that run.

**File > Saved runs** lists earlier runs from the app, newest first. You can also drop a run folder on the window. A saved run keeps its settings; only the time limit can change. Continuing a section run starts new searches from its best ghost with new random numbers.

**New run from best** loads the best ghost of this run as a new starting point, so you can improve another part of the race.

The best ghost is also in the run folder, named after its track and vehicle: `MH-Flame-Runner-best.rkg`. **Export selected** suggests a name with the time: `MH-Flame-Runner-1m40s853.rkg`.

## Legal inputs only

The game sets the hop/drift input itself, and only while A and B (or R) are both held. Every search follows that rule, and so does every saved ghost. A ghost that already breaks it is refused, with the first frame where it happens. Every stick direction is allowed: the Wii Wheel reaches them all, but the GameCube controller cannot reach the outer corners.

## Reading the results

- The numbers are in the status bar. Best shows how much is missing to the next whole millisecond, also before a search starts.
- While Ending, Section or Walk back runs, the progress bar shows how far the current search is. "Tries count" is the share of runs that finish the section properly.
- A best score at a frame is a lead in the middle of the race. Only a faster finish enters the list, and an unfinished lead is not picked up when you continue.
- Every listed ghost was replayed in Kinoko to its time. That does not check it in Dolphin.

Runs are saved in the `runs` folder beside the app.
