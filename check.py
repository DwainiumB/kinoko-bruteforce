#!/usr/bin/env python3
"""Check that everything is in place, and that the worker reproduces your ghosts.

    python check.py                 # is everything installed?
    python check.py my_ghosts       # ... and do these ghosts replay correctly?

For each ghost it replays the race from the start line and compares the finish time with the one in the ghost. It
then cuts the same replay into pieces handed between worker processes, and checks that every frame is identical:
this is what the search relies on. Run it after building, and again after every Kinoko update.
"""

import os
import sys
import time


def line(ok, what, fix=""):
    print(f"  {'OK     ' if ok else 'MISSING'}  {what}" + (f"\n           -> {fix}" if not ok and fix else ""), flush=True)
    return ok


def setup_ok():
    good = line(sys.platform == "win32" and sys.maxsize > 2 ** 32, "64-bit Windows",
                "the tool only runs on 64-bit Windows with 64-bit Python for now")
    if not getattr(sys, "frozen", False):
        good &= line(sys.version_info >= (3, 10), f"Python 3.10 or newer (this is {sys.version.split()[0]})",
                     "install a newer Python from python.org")
    try:
        import numpy  # noqa: F401
        good &= line(True, "numpy")
    except ImportError:
        return line(False, "numpy", "run:  python -m pip install numpy")
    from cpu_engine import FROZEN, KSW
    from gamefiles import GAME_CMD, game_root
    good &= line(os.path.exists(KSW), "the worker (worker/ksw.exe)",
                 "the worker folder of the download is missing: unzip the whole download again" if FROZEN else
                 "download ksw.exe from the release page into the worker folder, or build it: python worker/build.py")
    root = game_root()
    fix = (f"run:  {GAME_CMD} <your Mario Kart Wii disc image, or the folder it was extracted to>\n"
           f"              (or just start a search: it asks for it the first time)")
    if not root:
        return line(False, "the game's files", fix) and good
    courses = os.path.join(root, "Race", "Course")
    n = len([f for f in os.listdir(courses) if f.lower().endswith(".szs")]) if os.path.isdir(courses) else 0
    ok = os.path.isfile(os.path.join(root, "Race", "Common.szs")) and n > 0
    good &= line(ok, f"the game's files in {root} ({n} course files)",
                 "that folder has no Race\\Common.szs and Race\\Course: " + fix)
    return good


def raw_inputs(frames):
    import numpy as np
    a = np.zeros((len(frames), 4), np.int32)
    for i, (b, t, sx, sy) in enumerate(frames):
        a[i] = (b, np.float32(sx).view(np.int32), np.float32(sy).view(np.int32), t)
    return a


def check_ghost(path):
    """Replay one ghost uncut and in pieces. Prints what it finds; returns whether everything matched."""
    import numpy as np
    from cpu_engine import COLS, CpuEngine
    from names import CHARACTERS, COURSES, VEHICLES, name_of
    from rkg import decode_rkg, parse_rkg
    STAGE, TIMER = COLS.index("stage"), COLS.index("timerMs")
    ok_all = True
    course, character, vehicle, frames = decode_rkg(path)
    want = parse_rkg(open(path, "rb").read())["timeMs"]
    raw = raw_inputs(frames)
    n = len(raw)
    seg = 37
    with CpuEngine(course, character, vehicle, workers=4, frames_cap=n + 4 * seg + 64) as eng:
        # 1. one uncut replay
        eng.inputs[:n] = raw
        j = eng.jobs(1)
        j["parent"], j["dest"], j["frames"] = -1, -1, n
        t = time.perf_counter()
        eng.run(1)
        dt = time.perf_counter() - t
        rows = eng.rows[:n].copy()
        eng.make_slots(64)
        fin = rows[:, STAGE] >= 4
        got = int(rows[fin.argmax(), TIMER]) if fin.any() else None
        good = got == want
        from cpu_beam import clock
        print(f"  {os.path.basename(path)}  ({name_of(COURSES, course)}, {name_of(CHARACTERS, character)}, "
              f"{name_of(VEHICLES, vehicle)})")
        print(f"     finish time: ghost says {clock(want)}, replay gives "
              f"{clock(got) if got is not None else 'no finish'}: " + ("SAME" if good else "DIFFERENT"), flush=True)
        ok_all = good

        # 2. the same replay in 37-frame pieces handed between workers through shared snapshots
        pieces = [(s, min(seg, n - s)) for s in range(0, n, seg)]
        got_rows = np.zeros_like(rows)
        slot = -1
        for k, (s, cnt) in enumerate(pieces):
            # 4 identical jobs so that different workers take part; each saves to its own slot
            jj = eng.jobs(4)
            for w in range(4):
                dst = 4 * (k % 8) + w + 8
                eng.inputs[n + w * seg:n + w * seg + cnt] = raw[s:s + cnt]
                jj[w] = (slot, dst, cnt, n + w * seg, n + w * seg, 0) + (0,) * 8
            eng.run(4, batch=1)
            for w in range(1, 4):
                if not np.array_equal(eng.rows[n:n + cnt], eng.rows[n + w * seg:n + w * seg + cnt]):
                    print(f"     piece {k}: workers disagree")
                    ok_all = False
            got_rows[s:s + cnt] = eng.rows[n + ((k * 7) % 4) * seg:n + ((k * 7) % 4) * seg + cnt]
            slot = 4 * (k % 8) + (k * 5) % 4 + 8   # continue from a different worker's snapshot each time
        same = np.array_equal(got_rows, rows)
        print(f"     handed between workers in {len(pieces)} pieces: {'IDENTICAL' if same else 'DIFFERENT'}"
              f"   ({n / dt:,.0f} frames a second on one core)", flush=True)
        ok_all &= same
    return ok_all


def main():
    print("Setup:")
    if not setup_ok():
        print("\nFix the lines marked MISSING, then run this again.")
        return 1
    from cpu_beam import find_ghosts
    from cpu_engine import CHECK_CMD
    paths, _ = find_ghosts(sys.argv[1:])
    if not paths:
        print(f"\nEverything is in place. To test real races too:  {CHECK_CMD} my_ghosts")
        return 0
    print("\nGhosts:")
    bad = []
    for path in paths:
        try:
            if not check_ghost(path):
                bad.append(path)
        except (RuntimeError, ValueError) as e:
            print(f"  {os.path.basename(path)}: {e}")
            bad.append(path)
    if bad:
        print(f"\n{len(bad)} of {len(paths)} ghosts did NOT check out. Do not search from them:")
        for p in bad:
            print("  " + p)
        return 1
    print(f"\nAll good: {len(paths)} ghost{'s' if len(paths) != 1 else ''} replayed correctly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
