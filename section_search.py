"""Deep search of ONE section of a ghost: the methods that worked on Wario's Gold Mine, on any course.

    python section_search.py GHOST.rkg --list                       good frames to start or end a section on
    python section_search.py GHOST.rkg --last 130                   the last 130 frames, scored on the finish
    python section_search.py GHOST.rkg --from 5843 --to 6063        a section in the middle of the race
    python section_search.py GHOST.rkg --from 5843 --to 6063 --carry     ... and take the lead on to the finish
    python section_search.py GHOST.rkg --walk 6113                  from the ending back to frame 6113, step by step
    python section_search.py --resume RUN_FOLDER                    go on from the best ghost of an earlier run

Frames are numbered like in the web viewer, with the intro and countdown: GO is frame 413. Inside this file, and in
checkpoint.json, rows count from GO. See SECTION_SEARCH.md. Results are Kinoko-only.
"""
import argparse
import json
import math
import msvcrt
import os
import random
import signal
import sys
import time
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import numpy as np

from cpu_beam import DSI, FLI, HSI, MI, MTI, PXI, PYI, PZI, QXI, SI, STAGE, TIMER, clock, fwd, raw_block
from continuous import atomic, save_best
from cpu_engine import CpuEngine, default_workers
from gamefiles import HERE
from names import ghost_name
from refine import best_name, verify
from rkg import GO_FRAME as GO, decode_rkg, encode_rkg, legal, parse_rkg

HOME = Path(HERE)
P = 1000 / 59.94                 # one frame in ms
EXACT = 19
GROUND, HOP, DRIFT, BOOST, SHROOM, WHEELIE, RESPAWN = (1 << i for i in (2, 3, 4, 5, 6, 7, 14))
XYZ = [PXI, PYI, PZI]
BUTTONS, TRICK, X, Y = range(4)  # columns of a "line": the whole race's inputs, sticks as whole steps -7..7
BAD = 1e6                        # cost of a run that does not count, plus how far off it was
MAX_ROWS = 4_000_000             # rows per generation (640 MB)


FRAME = 413                                                   # the frame number people see for race row 0 (GO)


class Halted(Exception):
    """Stopped by the user or the time limit. Everything found so far is saved."""


class Control:
    """Active time, pause, stop and status. Speaks the same files as continuous.py, so the desktop app can drive it.
    Also set as CpuEngine.budget, which counts simulated frames and keeps Ctrl+C away from the workers."""
    isolate_workers = True

    def __init__(self, seconds=None, seconds_before=0., frames_before=0):
        self.panel = Path(os.environ["KINOKO_PANEL"]) if os.environ.get("KINOKO_PANEL") else None
        self.began, self.paused_seconds = time.monotonic(), 0.
        self.limit = seconds or math.inf
        self.seconds_before, self.frames = seconds_before, frames_before
        self.halted = False
        self.folder = self.session = None
        self.stage = self.note = ""
        self.progress = {}                                    # the current search: seconds, limit, its best result in ms
        self.generations = self.searches = 0
        self.next_poll = self.next_save = 0

    def check(self):                                          # called by the engine. Batches are always completed
        pass

    def now(self):
        """Seconds of this session without pauses."""
        return time.monotonic() - self.began - self.paused_seconds

    def command(self):
        if not self.panel:
            return "run"
        try:
            if time.time() - (self.panel / "alive").stat().st_mtime > 60:
                return "stop"
            return (self.panel / "command").read_text().strip()
        except FileNotFoundError:
            return "stop"
        except PermissionError:
            return "run"

    def status(self, paused=False):
        if not self.panel or not self.session:
            return
        s = self.session
        try:
            atomic(self.panel / "status.json", json.dumps(dict(
                paused=paused, stage=self.stage, note=self.note, frames=self.frames, seconds=self.seconds_before + self.now(),
                session=self.now(), sections=self.generations, stages=self.searches, ms=math.ceil(s.best), exact_ms=s.best, **self.progress)).encode())
        except PermissionError:
            pass

    def poll(self):
        """Once per generation. True = finish up."""
        if self.now() >= self.limit:
            self.halted = True
        if self.halted or time.monotonic() < self.next_poll:
            return self.halted
        self.next_poll = time.monotonic() + .25
        action = self.command()
        if action == "pause":
            self.session.checkpoint()
            shown = self.now()
            while action == "pause" and not self.halted:
                self.paused_seconds += self.now() - shown     # the clock stands still
                self.status(True)
                time.sleep(.1)
                action = self.command()
                self.halted |= (self.folder / "STOP").exists()
            self.paused_seconds += self.now() - shown
        self.halted |= action == "stop" or (self.folder / "STOP").exists()
        self.status()
        if time.monotonic() >= self.next_save:
            self.session.checkpoint()
        return self.halted


def to_raw(g):
    out = np.empty(g.shape, np.int32)
    out[..., 0], out[..., 3] = g[..., BUTTONS], g[..., TRICK]
    out[..., 1] = (g[..., X] / np.float32(7)).astype(np.float32).view(np.int32)
    out[..., 2] = (g[..., Y] / np.float32(7)).astype(np.float32).view(np.int32)
    return out


def flags(rows):
    return rows[..., FLI].astype(np.int64)


def heading(rows):
    return np.arctan2(*fwd(*np.moveaxis(rows[..., QXI:QXI + 4], -1, 0)))


def turn(a, b):
    """Angle between two headings, degrees."""
    return np.abs(np.degrees((a - b + np.pi) % (2 * np.pi) - np.pi))


def pos(x):
    return np.maximum(x, 0)


class Race:
    """The reference ghost, its trajectory, and the workers."""

    def __init__(self, ghost, workers, pop, rows=MAX_ROWS):
        self.head = parse_rkg(ghost.read_bytes())
        if self.head["laps"] != 3 or self.head["driftAuto"] or not self.head["timeMs"]:
            raise ValueError("Use a completed manual-drift three-lap ghost")
        *self.combo, frames = decode_rkg(str(ghost))
        frames = list(frames) + [(0, 0, 0., 0.)] * 40
        self.inputs = np.array([[b, t, round(x * 7), round(y * 7)] for b, t, x, y in frames], np.int32)
        if not np.array_equal(to_raw(self.inputs), raw_block(frames)):
            raise ValueError("The ghost holds stick values outside the game's 15 steps")
        self.eng = CpuEngine(*self.combo, workers=workers, frames_cap=rows + 20000, jobs_cap=pop + 16)
        try:
            self.ref = self.play(self.inputs)
            done = np.flatnonzero(self.ref[:, STAGE] >= 4)
            if not len(done):
                raise ValueError("The ghost does not finish in Kinoko")
            self.finish = int(done[0])                       # frame where the race logic reports the finish
            self.exact = float(self.ref[self.finish, EXACT])
            if math.ceil(self.exact) != self.head["timeMs"]:
                raise ValueError(f"Header says {self.head['timeMs']} ms, Kinoko gives {self.exact}")
            self.lines = self.eng.checkpoint_lines()
            self.last_cp = self.before_finish()
            self.eng.make_slots(4)
        except BaseException:
            self.eng.close()
            raise

    def before_finish(self):
        """The checkpoint area a run must be in on the row before the line: the nearest one that leads to the
        finish line and holds the ghost there. (Its own event may be missing: a fast run enters several at once.)"""
        at = self.ref[self.finish - 2, [PXI, PZI]]
        left, right = self.lines[0].astype(float)
        mid = (left + right) / 2
        found = []
        for i, (l0, r0) in enumerate(self.lines[1:].astype(float), 1):
            p0, p1, a, b = left - l0, right - r0, at - left, at - r0
            if -p0[1] * a[0] + p0[0] * a[1] >= 0 and p1[1] * b[0] - p1[0] * b[1] >= 0:
                found.append((np.hypot(*((l0 + r0) / 2 - mid)), i))
        if not found:
            raise ValueError("No checkpoint area holds the ghost on the row before the finish")
        return min(found)[1]

    def play(self, line, frames=None, parent=-1, dest=-1, start=0):
        """Rows of one run of a line. A copy: the shared buffer is overwritten by the next batch."""
        stop = len(line) if frames is None else frames
        n = stop - start
        self.eng.inputs[:n] = to_raw(line[start:stop])
        j = self.eng.jobs(1)
        j["parent"], j["dest"], j["frames"], j["probe"] = parent, dest, n, 2
        self.eng.run(1)
        return self.eng.rows[:n].copy()

    def result(self, line):
        """Exact finish in ms and its frame, None if the line does not finish."""
        rows = self.play(line)
        done = np.flatnonzero(rows[:, STAGE] >= 4)
        if not len(done) or not rows[done[0], EXACT]:
            return None, None
        return float(rows[done[0], EXACT]), int(done[0])

    def lead(self, rows, row):
        """(ms ahead of the ghost at its position on this race row, distance off its line). Pure time, no penalties."""
        k = GO + row
        g = self.ref[k, XYZ]
        v = g - self.ref[k - 1, XYZ]
        speed = max(math.hypot(v[0], v[2]), 1e-6)
        n = np.array([v[0], v[2]]) / speed
        lo = k - 60
        part = rows[lo:k + 12]
        d = (part[:, [PXI, PZI]] - g[[0, 2]]) @ n
        hit = np.flatnonzero((d[1:] >= 0) & (d[:-1] < 0))
        if not len(hit):
            return -999., 999.
        f = hit[np.argmin(np.abs(part[hit + 1, 2:5] - g).sum(1))] + 1
        u = -d[f - 1] / (d[f] - d[f - 1])
        at = part[f - 1, XYZ] + u * (part[f, XYZ] - part[f - 1, XYZ]) - g
        return (k - (lo + f - 1 + u)) * P, math.hypot(-at[0] * n[1] + at[2] * n[0], at[1])

    def gates(self):
        """Quality of every race row as the end of a section: 3 good, 2 usable, 1 weak, 0 never."""
        fl = flags(self.ref[GO:self.finish])
        n = len(fl)
        quality = np.zeros(n, int)
        ground = (fl & GROUND) > 0
        calm = ground & ((fl & (HOP | DRIFT)) == 0) & (self.ref[GO:self.finish, DSI] == 0)
        plain = calm & ((fl & (BOOST | SHROOM)) == 0)
        for q, before, after, ok in ((1, 3, 2, ground), (2, 5, 4, calm), (3, 5, 4, plain)):
            for r in range(max(before, 20), n - after):
                if ok[r - before:r + after].all():
                    quality[r] = q
        return quality

    def snap(self, row, reach=60):
        """A gate in the air, a drift or a boost gives leads that are gone right after. Move it to a steady row."""
        q = self.gates()
        best = max(range(max(1, row - 5), min(len(q), row + reach + 1)), key=lambda r: (q[r], -abs(r - row)), default=row)
        return (best, int(q[best])) if row < len(q) and q[best] > q[row] else (row, int(q[min(row, len(q) - 1)]))


class Finish:
    """Exact finish time. Soft islands also see how close a run that did not count came."""

    def __init__(self, race, soft, explore_soft):
        self.race, self.soft, self.explore_soft = race, soft, explore_soft
        self.end = race.finish + 2                            # last frame simulated
        self.tail = 45
        self.base = race.exact
        left, right = race.lines[0]
        d = np.array([right[1] - left[1], left[0] - right[0]], float)
        self.dir, self.mid = d / np.hypot(*d), (left + right).astype(float) / 2
        self.along, self.half = np.array([-self.dir[1], self.dir[0]]), np.hypot(*d) / 2
        # Race timer by frame. It shows the final time from the finish on, but other runs may cross later.
        k = race.finish
        d = (race.ref[k - 2:k, [PXI, PZI]] - self.mid) @ self.dir
        self.timer = race.ref[:, TIMER].copy()
        self.timer[k:] = race.exact + d[0] / (d[1] - d[0]) * P + np.arange(len(self.timer) - k) * P
        # The two sides of the last checkpoint's area (MapdataCheckPoint::checkSector), as inward normals.
        l0, r0 = race.lines[race.last_cp].astype(float)
        p0, p1 = left - l0, right - r0
        self.sides = ((np.array([-p0[1], p0[0]]) / max(np.hypot(*p0), 1e-6), left.astype(float)),
                      (np.array([p1[1], -p1[0]]) / max(np.hypot(*p1), 1e-6), r0))
        self.nose = np.linspace(-.8, .8, 9)
        self.plane = np.full(len(self.nose), -np.inf)          # respawn height by tilt, learnt from runs that fell

    def cost(self, rows):
        n = np.arange(len(rows))
        done = rows[:, :, STAGE] >= 4
        f = done.argmax(1)
        t = rows[n, f, EXACT]
        d = (rows[:, :, [PXI, PZI]] - self.mid) @ self.dir
        near = np.nan_to_num(np.abs(d).min(1), nan=1e5)
        ok = done.any(1) & (t > 0)
        self.cache = d, ok
        return np.where(ok, t, BAD + near)

    def estimate(self, rows):
        """(line-crossing time, units outside the last checkpoint, units too low, distance if it never got there)."""
        n = np.arange(len(rows))
        d = (rows[:, :, [PXI, PZI]] - self.mid) @ self.dir
        cross = (d[:, 1:] >= 0) & (d[:, :-1] < 0)
        f = cross.argmax(1) + 1
        u = -d[n, f - 1] / np.where(d[n, f] == d[n, f - 1], 1, d[n, f] - d[n, f - 1])
        first = self.end + 1 - rows.shape[1]
        t = self.timer[np.minimum(first + f + 1, len(self.timer) - 1)] + u * P
        before = rows[n, f - 1][:, [PXI, PZI]]
        miss = np.zeros(len(rows))
        for normal, point in self.sides:
            miss = np.maximum(miss, -(before - point) @ normal)
        fallen = (flags(rows) & RESPAWN) > 0
        q = rows[:, :, QXI:QXI + 4]
        tilt = 2 * (q[..., 1] * q[..., 2] - q[..., 0] * q[..., 3])
        at = fallen.argmax(1)
        side = np.abs((rows[:, :, [PXI, PZI]] - self.mid) @ self.along)
        seen = fallen.any(1) & (at > 0) & (np.abs(d[n, at]) < 600) & (side[n, at] < self.half + 1500)
        if seen.any():
            np.maximum.at(self.plane, np.abs(tilt[n, at][seen][:, None] - self.nose).argmin(1), rows[n, at, PYI][seen])
        known = np.isfinite(self.plane)
        low = np.zeros(len(rows))
        if known.any():
            level = np.interp(tilt[n, f], self.nose[known], self.plane[known])
            low = pos(level - rows[n, f, PYI])
        low += 3 * fallen[n, f]
        lost = ~cross.any(1) | (side[n, f] > self.half + 1500) | (fallen[n, f - 1])
        return t, miss, low, np.where(lost, BAD + np.nan_to_num(np.abs(d).min(1), nan=1e5), 0)

    def soft_cost(self, rows, cost, lam):
        """Crossing time, plus lam ms per unit outside the last checkpoint and 1.3 lam per unit too low."""
        t, miss, low, lost = self.estimate(rows)
        value = np.where(lost > 0, lost, t + lam * miss + 1.3 * lam * low)
        # Looks right but did not count (another rule failed): keep it behind everything explained.
        value = np.where((cost >= BAD) & (lost == 0) & (miss + low <= 0), BAD * 1.1, value)
        return np.where(cost < BAD, cost, value)


class Gate:
    """Time to the ghost's position on one row. tight: same line and state, and still ahead `after` rows later."""

    def __init__(self, race, row, tight, after, side_free, push):
        self.race, self.row, self.tight, self.side_free, self.push = race, row, tight, side_free, push
        self.after = after if tight else 0
        self.end = GO + row + self.after + 6
        self.tail = 40 + self.after
        self.base = row * P
        if self.end >= race.finish:
            raise ValueError("The section ends too close to the finish: search to the finish instead")

    def cross(self, rows, k):
        ref = self.race.ref
        g, v = ref[k, XYZ], ref[k, XYZ] - ref[k - 1, XYZ]
        speed = max(math.hypot(v[0], v[2]), 1e-6)
        n = np.array([v[0], v[2]]) / speed
        d = (rows[:, :, PXI] - g[0]) * n[0] + (rows[:, :, PZI] - g[2]) * n[1]
        past = d >= 0
        i = np.arange(len(rows))
        f = past.argmax(1).clip(min=1)
        u = -d[i, f - 1] / np.where(d[i, f] == d[i, f - 1], 1, d[i, f] - d[i, f - 1])
        bad = ~past.any(1) | past[:, 0]
        first = self.end + 1 - rows.shape[1]
        return d, f, u, bad, (first + f - 1 + u - GO) * P, g, v, n, speed

    def cost(self, rows):
        ref, k = self.race.ref, GO + self.row
        d, f, u, bad, t, g, gv, n, gs = self.cross(rows, k)
        i = np.arange(len(rows))
        now, old, base = rows[i, f], rows[i, f - 1], ref[k]
        v = now[:, XYZ] - old[:, XYZ]
        sp = np.hypot(v[:, 0], v[:, 2])
        at = old[:, XYZ] + u[:, None] * v - g
        lat, hgt = np.abs(at[:, 2] * n[0] - at[:, 0] * n[1]), np.abs(at[:, 1])
        ang = np.degrees(np.arccos(np.clip((v[:, 0] * n[0] + v[:, 2] * n[1]) / np.maximum(sp, 1e-6), -1, 1)))
        charge = now[:, MTI] - base[MTI]
        drift = (now[:, DSI] != base[DSI]) | ((base[DSI] > 0) & (np.sign(now[:, HSI]) != np.sign(base[HSI])))
        bad = bad | (lat > 600) | (hgt > 300) | ((flags(now) & RESPAWN) > 0) | (now[:, MI] != base[MI])
        pen = 2.5 * pos(-charge) + 30 * drift
        if self.tight:
            older = rows[i, (f - 2).clip(min=0)]
            vy = v[:, 1] - (1 - u) * (v[:, 1] - (old[:, PYI] - older[:, PYI]))
            pen += (.4 * pos(lat - 1) + .4 * pos(hgt - 2) + 16 * pos(np.abs(vy - gv[1]) - .05) + 20 * pos(gs - sp)
                    + 12 * pos(ang - .1) + 4 * pos(turn(heading(now), heading(base)) - .3) + .5 * pos(charge - 5))
            if self.after:                                    # a boost that only started earlier is gone by then
                late = self.cross(rows, k + self.after)
                t = np.maximum(t, np.where(late[3], self.base + 200, late[4] - self.after * P))
        else:
            wide = self.side_free >= 100
            pen += ((.15 if wide else .25) * pos(lat - self.side_free) + (.1 if wide else .25) * pos(hgt - (40 if wide else 10))
                    + 10 * pos(gs - sp) + (3 if wide else 5) * pos(ang - (3 if wide else .5)))
            if self.push:                                     # movement beyond the engine speed = boost left to run
                def extra(a, b):
                    return (a[..., [PXI, PZI]] - b[..., [PXI, PZI]] - np.stack(fwd(*np.moveaxis(a[..., QXI:QXI + 4], -1, 0)), -1)
                            * a[..., SI, None]) @ n
                m = k - (self.end + 1 - rows.shape[1])
                pen += self.push * (extra(base, ref[k - 1]) - extra(rows[:, m], rows[:, m - 1]))
                pen += 2 * self.push * pos(base[SI] - rows[:, m, SI] - .3)   # a slower engine is not extra push
        return np.where(bad | ~np.isfinite(t + pen), BAD + np.nan_to_num(np.abs(d).min(1), nan=1e5), t + pen)


class Early:
    """Be exactly where the ghost is n frames later. Then its own inputs can be replayed n frames early."""

    def __init__(self, race, row, n):
        self.race, self.row, self.n = race, row, n
        self.end, self.tail, self.base = GO + row + 1, 4, row * P

    def cost(self, rows):
        k = GO + self.row
        m = k - (self.end + 1 - rows.shape[1])
        r, b = rows[:, m], self.race.ref[k + self.n]
        dv = (rows[:, m] - rows[:, m - 1])[:, XYZ] - (b - self.race.ref[k + self.n - 1])[XYZ]
        charge = r[:, MTI] - b[MTI]
        off = (.1 * np.linalg.norm(r[:, XYZ] - b[XYZ], axis=1) + 4 * np.linalg.norm(dv, axis=1)
               + turn(heading(r), heading(b)) + 3 * np.abs(r[:, SI] - b[SI]) + .4 * pos(-charge) + .1 * pos(charge)
               + 8 * (r[:, DSI] != b[DSI]))
        bad = ((flags(r) & RESPAWN) > 0) | (r[:, MI] != b[MI]) | ~np.isfinite(off)
        return np.where(bad, BAD, (self.row - self.n) * P + off)


class Mutator:
    """Input edits on (rows, 4) windows. Kinds and odds follow the WGM search."""

    def __init__(self, rng, width, landings, focus, items):
        self.r, self.w, self.landings, self.focus, self.items = rng, width, landings, focus, items

    def __call__(self, g, local=None):
        r = self.r
        if local:
            self.edits(g, *local, shifts=False)
        elif self.focus and r.random() < .5:
            self.rework(g)
        else:
            if self.landings and r.random() < .2:             # change a flight, move everything after it by a row
                land = r.choice(self.landings)
                f = r.randrange(max(0, land - 90), land)
                g[f:min(land, f + r.choice((1, 3, 5, 10, 25, 60))), r.choice((X, Y))] = r.randint(-7, 7)
                self.slide(g, max(0, land + r.randint(-3, 2)), len(g), r.random() < .25)
            self.edits(g, 0, self.w)
        if self.items is not None:
            g[:, BUTTONS] = (g[:, BUTTONS] & ~4) | self.items
        return legal(g)

    @staticmethod
    def slide(g, a, b, later, n=1):
        part = g[a:b].copy()
        if len(part) > n:
            if later:
                g[a + n:b] = part[:-n]
            else:
                g[a:b - n] = part[n:]

    def edits(self, g, lo, hi, shifts=True):
        r = self.r
        for _ in range(r.choice((1, 1, 2, 3, 5))):
            k = r.random()
            f = r.randrange(lo, hi)
            s = slice(f, min(hi, f + r.choice((1, 1, 2, 3, 5, 10, 25))))
            if k < .28:
                c = r.choice((X, X, Y))
                g[s, c] = np.clip(g[s, c] + r.choice((-3, -2, -1, 1, 2, 3)), -7, 7)
            elif k < .50:
                g[s, r.choice((X, Y))] = r.randint(-7, 7)
            elif k < .58:
                g[s, X], g[s, Y] = r.choice((-7, 0, 7)), r.choice((-7, 0, 7))
            elif k < .66:
                m = s.stop - s.start
                g[s, X], g[s, Y] = [r.randint(-7, 7) for _ in range(m)], [r.randint(-7, 7) for _ in range(m)]
            elif k < .84:                                     # start or end a hop / drift sooner or later
                on = g[lo:hi, BUTTONS] & 2
                e = np.flatnonzero(on[1:] != on[:-1])
                if len(e):
                    i, n = lo + int(e[r.randrange(len(e))]), r.choice((1, 1, 2, 3))
                    t, src = (slice(i + 1, min(hi, i + 1 + n)), i) if r.random() < .5 else (slice(max(lo, i + 1 - n), i + 1), i + 1)
                    g[t, BUTTONS] = (g[t, BUTTONS] & ~10) | (g[src, BUTTONS] & 10)
            elif k < .90:
                g[s, BUTTONS] ^= 10
            elif k < .94:
                if shifts:
                    self.slide(g, f, hi, r.random() < .5)
            elif k < .97:
                g[s, TRICK] = r.choice((0, 0, 1, 2) if r.random() < .8 else (3, 4))
            else:                                             # item press a row sooner or later
                on = g[lo:hi, BUTTONS] & 4
                e = np.flatnonzero(on[1:] != on[:-1])
                if len(e):
                    first = lo + int(e[0])
                    if r.random() < .5:
                        g[first + (r.random() >= .5), BUTTONS] ^= 4
                    else:                                     # the whole press, one or two rows
                        n = r.choice((-2, -1, 1, 2))
                        g[lo:hi, BUTTONS] = (g[lo:hi, BUTTONS] & ~4) | np.roll(on, n)

    def rework(self, g):
        """Bigger changes in the focus rows: tricks, hops, gas, a new stick shape, or the whole block slid."""
        r = self.r
        lo, hi = self.focus
        for _ in range(r.randint(1, 3)):
            f, k = r.randrange(lo, hi), r.random()
            s = slice(f, min(self.w, f + r.choice((1, 2, 3, 4, 6, 9))))
            if k < .18:
                g[s, TRICK] = r.randint(0, 4)
            elif k < .36:
                on = np.flatnonzero(g[lo:hi, TRICK] > 0)
                if len(on):
                    i = lo + int(on[r.randrange(len(on))])
                    d = g[i, TRICK] if r.random() < .6 else r.randint(1, 4)
                    g[i, TRICK] = 0
                    g[min(max(i + r.randint(-6, 6), 0), self.w - 1), TRICK] = d
            elif k < .56:
                g[s, BUTTONS] = (g[s, BUTTONS] & ~10) | (10 if r.random() < .6 else 0)
            elif k < .80:
                g[s, X], g[s, Y] = r.randint(-7, 7), r.randint(-7, 7)
            elif k < .88:
                g[s, BUTTONS] ^= 1
            else:
                self.slide(g, f, hi, r.random() < .5, r.choice((1, 1, 2, 3)))


class Search:
    def __init__(self, race, a, say, control, found):
        self.race, self.a, self.say, self.control, self.found = race, a, say, control, found
        self.runs = 0

    def search(self, line, start, goal, seeds=(), minutes=None, flat=None, title="", lock_items=None, seed=0, focus=None):
        """Evolve rows start.. of `line`. Returns (new line, gain in ms on the goal's own scale)."""
        a, race, control = self.a, self.race, self.control
        if control.poll():
            raise Halted
        control.searches += 1
        minutes, flat = minutes or a.minutes, flat or a.flat
        A, B, end = GO + start, min(goal.end, len(line) - 1) , goal.end
        if isinstance(goal, (Gate, Early)):
            B = GO + goal.row
        W, F = B - A + 1, end - A + 1
        if W < 4:
            raise ValueError("The section is empty or too short")
        N = min(a.pop, max(256, MAX_ROWS // F))
        N -= N % a.islands
        M, tail = N // a.islands, min(goal.tail, F)
        base = np.concatenate([line, np.zeros((max(0, end + 1 - len(line)), 4), np.int32)])[:end + 1]
        start_rows = race.play(base, A, dest=0)                # snapshot 0 = the state before the section
        lock = isinstance(goal, (Gate, Early)) if lock_items is None else lock_items
        items = race.inputs[A:B + 1, BUTTONS] & 4 if lock else None
        rng = random.Random((a.seed << 20) + seed)
        ground = (flags(race.ref[A:B + 1]) & (GROUND | HOP)) > 0
        landings = [i for i in range(9, W) if ground[i] and not ground[i - 8:i].any()]
        focus = focus or a.focus
        focus = [min(max(x - start, 0), W) for x in focus] if focus else None
        mutate = Mutator(rng, W, landings, focus if focus and focus[1] - focus[0] > 1 else None, items)
        pool = [base[A:B + 1].copy()] + [s[A:B + 1].copy() for s in seeds]
        if items is not None:
            for g in pool:
                g[:, BUTTONS] = (g[:, BUTTONS] & ~4) | items
        G = np.empty((N, W, 4), np.int32)
        for i in range(N):
            s = pool[i % len(pool)]
            G[i] = s if i % M < len(pool) else mutate(s.copy())
        soft = {}
        explore = min(a.explore, a.islands - 1)
        if isinstance(goal, Finish):
            soft = dict(enumerate(goal.soft[:max(0, a.islands - explore - 1)]))
            if goal.explore_soft:
                soft.update({k: goal.explore_soft for k in range(a.islands - explore, a.islands)})
        cycle = a.cycle
        self.free = {k: k * cycle // 2 for k in soft if cycle and k < a.islands - explore}
        rule = a.wheelie_rule if a.wheelie_rule is not None else (0 if isinstance(goal, Finish) else .3)
        allowed = self.slow_turns(race.ref[None, A:B + 1], race.inputs[None, A:B + 1])[0] if rule else 0
        keep = max(8, M // 12)
        best, champion, first = math.inf, pool[0], None
        marks = {k: (math.inf, 0) for k in range(a.islands)}
        t0 = improved = beat = offered = control.now()
        waiting = False
        gen = runs = 0
        self.say(f"{title or 'search'}: frames {start + FRAME}-{'finish' if isinstance(goal, Finish) else goal.row + FRAME}, {N} runs of {F} frames per "
                 f"generation, {a.islands} islands ({len([k for k in soft if k < a.islands - explore])} soft, {explore} exploring), "
                 f"{'items fixed' if lock else 'items free'}, at most {minutes:g} min, stops after {flat:g} min without a gain")
        fixed = to_raw(base[B + 1:end + 1])
        jobs_in = race.eng.inputs[:N * F].reshape(N, F, 4)
        while True:
            jobs_in[:, :W] = to_raw(G)
            jobs_in[:, W:] = fixed
            j = race.eng.jobs(N)
            j["parent"], j["dest"], j["frames"] = 0, -1, F
            j["in_ofs"] = j["row_ofs"] = np.arange(N) * F
            race.eng.run(N, batch=16)
            whole = race.eng.rows[:N * F].reshape(N, F, -1)
            rows = whole[:, F - tail:]
            cost = goal.cost(rows)
            if rule:
                cost = cost + rule * pos(self.slow_turns(whole[:, :W], G) - allowed)
            runs += N
            fit = cost.copy()
            for k, lam in soft.items():
                s = slice(k * M, (k + 1) * M)
                if cycle and k < a.islands - explore:         # let the line get too fast to count, then force it back
                    lam *= 10 ** (1.6 * ((gen + k * cycle // 2) % cycle) / cycle - .8)
                fit[s] = goal.soft_cost(rows[s], cost[s], lam)
            now = control.now()
            control.generations += 1
            self.runs += N
            if first is None:
                first = goal.base
                self.say(f"   start: ghost {self.show(goal, goal.base)}, this line {self.show(goal, float(cost[0]))}, {now - t0:.1f} s per generation")
            b = int(cost.argmin())
            if cost[b] < best - 1e-6:
                if cost[b] < best - 1e-3:
                    improved = now
                best, champion, waiting = float(cost[b]), G[b].copy(), True
                if best < BAD:
                    self.say(f"   gen {gen:4d} {now - t0:5.0f} s  {self.show(goal, best)}")
            elif best >= BAD:                                 # nothing counts yet: restarts use the closest miss
                champion = G[int(np.where(fit < BAD, fit, np.inf).argmin())].copy()
            control.progress = dict(search_seconds=now - t0, search_limit=minutes * 60, search_flat=now - improved, flat_limit=flat * 60,
                                    lead=round(goal.base - best, 3) if best < BAD else None, valid=round(float(np.mean(cost < BAD)), 3),
                                    goal="finish" if isinstance(goal, Finish) else goal.row + FRAME)
            stop = control.poll() or now - t0 > minutes * 60 or now - improved > flat * 60
            if waiting and best < BAD and isinstance(goal, Finish) and (stop or now - offered > 5):
                self.found(np.concatenate([base[:A], champion, base[B + 1:]]))      # saved at once, not after the search
                offered, waiting = control.now(), False
            if now - beat > 60 or stop:
                beat = now
                self.say(f"   gen {gen:4d} {now - t0:5.0f} s  {'done' if stop else 'running'}, {runs:,} runs, {np.mean(cost < BAD):.0%} count, islands "
                         + " ".join(f"{goal.base - fit[k * M:(k + 1) * M].min():+.2f}" if fit[k * M:(k + 1) * M].min() < BAD else "none"
                                    for k in range(a.islands)))
            if stop:
                break
            G = self.breed(G, fit, cost, M, keep, explore, champion, marks, gen, mutate, rng, W)
            gen += 1
        new = np.concatenate([base[:A], champion, base[B + 1:]])
        return new, (goal.base - best if best < BAD else -999.)

    def breed(self, G, fit, cost, M, keep, explore, champion, marks, gen, mutate, rng, W):
        count = len(G) // M
        order = cost.argsort()
        new = np.empty_like(G)
        # Main islands spend half their children on one short window that sweeps back from the end, 80 rows then 40.
        size = 80 if gen // 5 % 2 == 0 else 40
        steps = max(1, math.ceil(W / (size // 2)))
        hi = W - (gen // 10 % steps) * (size // 2)
        local = (max(0, hi - size), max(hi, 2)) if W > 2 else None
        for k in range(count):
            exploring = k >= count - explore
            part = k * M + fit[k * M:(k + 1) * M].argsort()
            elite, seen = [], {}
            for i in part:                                    # at most two runs with the same result
                q = round(float(fit[i]), 4)
                if seen.get(q, 0) < 2:
                    seen[q] = seen.get(q, 0) + 1
                    elite.append(G[i])
                    if len(elite) == keep:
                        break
            if exploring:
                top = float(fit[part[0]])
                if top < marks[k][0] - 1e-3:
                    marks[k] = top, gen
                if gen - marks[k][1] > self.a.restart:
                    marks[k] = math.inf, gen
                    for j in range(M):
                        g = champion.copy()
                        for _ in range(rng.randint(2, 5)):
                            mutate(g)
                        new[k * M + j] = g
                    continue
            elif k in self.free and (gen + 1 + self.free[k]) % self.a.cycle:
                pass                                          # a cycling island gets the best line once per cycle
            else:
                elite.insert(1, champion)
                if gen and gen % 40 == 0 and k not in self.free:
                    elite[-3:] = [G[i] for i in order[:3]]
            for j in range(M):
                if j < len(elite):
                    new[k * M + j] = elite[j]
                    continue
                g = elite[int(len(elite) * rng.random() ** 2)].copy()
                if rng.random() < .3:
                    x, y = sorted((rng.randint(0, W), rng.randint(0, W)))
                    g[x:y] = elite[rng.randrange(len(elite))][x:y]
                new[k * M + j] = mutate(g, local if not exploring and rng.random() < .5 else None)
        return new

    @staticmethod
    def slow_turns(rows, inputs):
        """Rows spent turning in a wheelie on the ground with no boost running."""
        f = flags(rows)
        return (((f & WHEELIE) > 0) & ((f & GROUND) > 0) & ((f & (BOOST | SHROOM)) == 0) & (np.abs(inputs[..., X]) >= 3)).sum(1)

    @staticmethod
    def show(goal, x):
        if x >= BAD:
            return "does not count"
        if isinstance(goal, Finish):
            return f"{clock(math.ceil(x))} (exact {x:.4f}, {goal.base - x:+.4f} ms)"
        return f"{goal.base - x:+.3f} ms" + (f" of {goal.n * P:.2f} possible" if isinstance(goal, Early) else "")


class Session:
    """Keeps the best verified ghost, and runs the plans."""

    def __init__(self, race, a, out, say, control, state):
        self.race, self.a, self.out, self.say, self.control, self.state = race, a, out, say, control, state
        self.s = Search(race, a, say, control, self.offer)
        self.best, self.line, self.saved = race.exact, race.inputs, None
        self.n = control.searches                             # a resumed run goes on with fresh random numbers
        control.session, control.folder = self, out

    def checkpoint(self):
        c = self.control
        c.next_save = time.monotonic() + 10
        self.state.update(seconds=c.seconds_before + c.now(), frames=c.frames,
                          planner=dict(count=dict(section=c.searches)), sections=dict(turn=c.generations, bins={}))
        atomic(self.out / "checkpoint.json", json.dumps(self.state, indent=2).encode())

    def note(self, stage, text):
        self.control.stage, self.control.note = stage, text
        self.control.status()

    def finish_goal(self):
        return Finish(self.race, self.a.soft, self.a.explore_soft)

    def offer(self, line, why=None):
        """Replay a whole line. Save it if it beats the best, after a fresh worker replayed the saved file."""
        exact, end = self.race.result(line)
        if exact is None or exact >= self.best:
            return exact
        ms = math.ceil(exact)
        why = why or self.control.stage
        path = self.out / best_name(ms, exact)
        raw = to_raw(line[:end + 1])
        sticks = raw[:, 1:3].copy().view(np.float32)
        path.write_bytes(encode_rkg(*self.race.combo, [(int(b), int(t), float(x), float(y)) for (b, t), (x, y)
                                                     in zip(raw[:, [0, 3]], sticks)], ms))
        verify(path, ms, exact)
        self.best, self.line, self.saved = exact, line.copy(), path
        data = path.read_bytes()
        save_best(self.out, data)
        self.state["history"].append(dict(file=path.name, ms=ms, exact_ms=exact, sha256=sha256(data).hexdigest(), stage=self.control.stage or "section",
                                          seconds=round(self.control.seconds_before + self.control.now(), 3)))
        self.checkpoint()
        self.say(f"NEW BEST {clock(ms)} (exact {exact:.4f}, {self.race.exact - exact:.4f} ms saved), replayed in Kinoko: {path.name}  [{why}]")
        return exact

    def next_seed(self):
        self.n += 1
        return self.n

    def shifted(self, line, row, n):
        """The line up to a race row, then the ghost's own inputs n frames early."""
        k = GO + row + 1
        tail = self.race.inputs[k + n:]
        return np.concatenate([line[:k], tail, np.zeros((n, 4), np.int32)])

    def proof(self, line, row, n=0):
        """Play the ghost's own inputs after the row, n frames early. Returns (line, last row the lead holds, exact finish)."""
        full = self.shifted(line, row, n)
        rows = self.race.play(full)
        last = self.race.finish - GO - 14
        lead0, _ = self.race.lead(rows, row)
        shown, holds = [], row
        for r in range(row, last, 10):
            lead, off = self.race.lead(rows, r)
            if lead < max(.5 * lead0, .02) or off > 40:
                shown.append(f"{r + FRAME}: lost" if off > 40 else f"{r + FRAME}: {lead:+.1f}")
                break
            holds = r
            if (r - row) in (0, 30, 60, 120, 240, 480):
                shown.append(f"{r + FRAME}: {lead:+.2f} ms")
        exact = self.offer(full, f"ghost's inputs {n} frames early after frame {row + FRAME}" if n else f"ghost's inputs after frame {row + FRAME}")
        self.say(f"   proof, ghost's inputs{f' {n} frame(s) early' if n else ''} from frame {row + FRAME}: {', '.join(shown)}; "
                 + (f"finish {self.race.exact - exact:+.3f} ms" if exact is not None else "does not finish"))
        return full, holds, exact

    def section(self, start, stop):
        """A section in the middle. The lead is measured, then replayed on the ghost's own inputs."""
        self.note("section", f"Searching frames {start + FRAME} to {stop + FRAME}.")
        goal = Gate(self.race, stop, not self.a.loose, self.a.after, self.a.side_free, self.a.push)
        line, gain = self.s.search(self.line, start, goal, title="section", seed=self.next_seed())
        return self.settle(line, stop, gain)

    def settle(self, line, row, gain):
        np.save(self.out / f"line-{row + FRAME}.npy", line[:GO + row + 1])
        rows = self.race.play(self.shifted(line, row, 0), GO + row + 12)
        lead, off = self.race.lead(rows, row)
        self.say(f"   frame {row + FRAME}: {lead:+.3f} ms ahead, {off:.1f} units off the ghost's line (score {gain:+.3f}); saved as line-{row + FRAME}.npy")
        self.control.note = f"Frame {row + FRAME}: {lead:+.2f} ms ahead of the ghost. This is not a faster finish yet."
        full, holds, _ = self.proof(line, row)
        n = max(0, int((lead + 1.5) // P))
        if off > 40:                                          # not on the ghost's line any more: not a lead
            lead = min(lead, 0.)
        if n >= 1:
            other, far, _ = self.proof(line, row, n)
            if far >= holds:
                full, holds = other, far
        return full, lead, holds

    def carry(self, start, row):
        """Take a lead to the finish: replay the ghost as far as it holds, repair the next stretch, repeat."""
        line, lead, holds = self.section(start, row)
        last = self.race.finish - GO
        at = row
        while lead >= self.a.min_gain and last - holds > 170:
            begin = max(at, holds - 60)
            gate, quality = self.race.snap(min(max(holds, at) + 90, last - 60), reach=200)
            if last - gate < 70 or gate <= begin + 20 or not quality:
                break
            n = int((lead + 1.5) // P)
            title = f"carry to frame {gate + FRAME}"
            self.note("carry", f"Carrying a {lead:+.2f} ms lead from frame {at + FRAME} to frame {gate + FRAME}.")
            before, tries, seeds = lead, [], [self.race.inputs]
            if n >= 1:
                new, gain = self.s.search(line, begin, Early(self.race, gate, n), seeds=seeds, title=title, seed=self.next_seed())
                tries.append(self.settle(new, gate, gain))
                seeds = [new, self.race.inputs]
            if not tries or gain < n * P - 2.5:               # a weak match does not carry: also try the normal rejoin
                new, gain = self.s.search(line, begin, Gate(self.race, gate, True, self.a.after, 100, 0), seeds=seeds,
                                          title=title, seed=self.next_seed())
                tries.append(self.settle(new, gate, gain))
            # The two scores are not on one scale. What counts is how far the replayed lead lasts, then its size.
            line, lead, holds = max(tries, key=lambda t: (t[2], t[1]))
            np.save(self.out / f"line-{gate + FRAME}.npy", line[:GO + gate + 1])
            at = gate
            self.say(f"   lead {before:+.2f} -> {lead:+.2f} ms")
        if lead < self.a.min_gain:
            self.note("carry", f"The lead was lost by frame {at + FRAME}. No faster finish from it. Try another section or seed.")
            self.say(f"STOPPED: the lead is under {self.a.min_gain} ms at frame {at + FRAME}. Nothing left to carry.")
            return
        begin = max(at, min(holds, last - 80) - 60)
        self.ending(begin, line, "refit the ending")

    def ending(self, start, line=None, title="ending"):
        line, before = self.line if line is None else line, self.best
        self.note(title.split(",")[0], f"Searching from frame {start + FRAME} to the finish.")
        new, _ = self.s.search(line, start, self.finish_goal(), seeds=[self.line] if line is not self.line else [], title=title,
                               lock_items=self.a.lock_items or None, seed=self.next_seed())
        self.offer(new)
        return before - self.best

    def walk(self, stop):
        """Ending first, then start further and further back, always from the best ghost so far."""
        last = self.race.finish - GO
        row, dull = last - min(130, last - stop), 0
        while True:
            gain = self.ending(row, title=f"walk back, frame {row + FRAME}")
            dull = dull + 1 if gain < self.a.min_gain else 0
            self.say(f"STEP frame {row + FRAME}: {gain:+.4f} ms, total {self.race.exact - self.best:+.4f} ms")
            if row <= stop or dull >= 3:
                self.control.note = "Walk back finished: " + ("three steps in a row found almost nothing." if dull >= 3 else f"reached frame {row + FRAME}.")
                self.say("STAGNATED: three steps in a row under the minimum gain" if dull >= 3 else "WALK DONE")
                return
            row = max(stop, row - self.a.step)


def landmarks(race):
    """Rows of landings and of item uses."""
    ground = (flags(race.ref[GO:race.finish]) & (GROUND | HOP)) > 0
    lands = [i for i in range(9, len(ground)) if ground[i] and not ground[i - 8:i].any()]
    items = np.flatnonzero(np.diff(race.ref[GO:race.finish, MI]) < 0) + 1
    return lands, [int(x) for x in items]


def overview(race):
    lap = np.floor(race.ref[GO:race.finish, 14])
    lands, items = landmarks(race)
    return dict(go=FRAME, finish=race.finish - GO + FRAME, laps=[int(np.flatnonzero(lap >= n)[0]) + FRAME for n in (2, 3) if (lap >= n).any()],
                speed=[round(float(x), 1) for x in race.ref[GO:race.finish, SI]], quality="".join(map(str, race.gates())),
                landings=[n + FRAME for n in lands], items=[n + FRAME for n in items])


def list_rows(race):
    q = race.gates()
    print(f"GO on frame {FRAME}, finish on frame {race.finish - GO + FRAME}. Good frames are on the ground, straight, not in a hop, drift or boost.")
    names = {3: "good", 2: "usable (boost running)"}
    r = 0
    while r < len(q):
        e = r
        while e < len(q) and q[e] == q[r]:
            e += 1
        if q[r] >= 2 and e - r >= 3:
            print(f"  {r + FRAME:5d}-{e - 1 + FRAME:<5d} {names[q[r]]:24s} lap position {race.ref[GO + r, 14]:.3f}, speed {race.ref[GO + r, SI]:.1f}")
        r = e
    lands, items = landmarks(race)
    print("Landings:", *(n + FRAME for n in lands))
    print("Items used:", *(n + FRAME for n in items))


def options(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ghost", type=Path, nargs="?")
    ap.add_argument("--resume", type=Path, metavar="RUN", help="continue a run folder with its saved settings")
    ap.add_argument("--from", dest="start", type=int, help="first frame that may change, numbered like in the web viewer (GO is 413)")
    ap.add_argument("--to", default="finish", help="frame where the section ends, or finish (default)")
    ap.add_argument("--last", type=int, help="search the last N frames, scored on the finish")
    ap.add_argument("--walk", type=int, metavar="FRAME", help="start at the ending and work back to this frame")
    ap.add_argument("--carry", action="store_true", help="after a section: carry its lead to the finish")
    ap.add_argument("--list", action="store_true", help="show good frames for sections and stop")
    ap.add_argument("--json", action="store_true", help="--list: everything about the race as JSON, for the desktop app")
    ap.add_argument("--line", type=Path, help="line-FRAME.npy of an earlier run: played before --from")
    g = ap.add_argument_group("search")
    g.add_argument("--minutes", type=float, default=10, help="limit per search (default 10)")
    g.add_argument("--flat", type=float, default=4, help="stop a search after this long without a gain (default 4)")
    g.add_argument("--pop", type=int, default=4096, help="runs per generation (default 4096)")
    g.add_argument("--islands", type=int, default=6)
    g.add_argument("--explore", type=int, default=2, help="islands that search alone and restart when stuck")
    g.add_argument("--restart", type=int, default=150, help="generations without a gain before an exploring island restarts")
    g.add_argument("--soft", default=".3,.12", help="finish: ms per unit of missing the last checkpoint, one island each")
    g.add_argument("--cycle", type=int, default=40, help="generations in which a soft island goes from lenient to strict (0 = fixed)")
    g.add_argument("--explore-soft", type=float, default=.4, help="the same for exploring islands, 0 = off")
    g.add_argument("--workers", type=int, default=default_workers())
    g.add_argument("--seed", type=int, default=0)
    g = ap.add_argument_group("what counts in a section")
    g.add_argument("--loose", action="store_true", help="any line may count, not only the ghost's (check the proof lines)")
    g.add_argument("--side-free", type=float, default=100, help="--loose: units to the side that cost nothing")
    g.add_argument("--push", type=float, default=0, help="--loose: ms per unit of boost push left at the end, e.g. 3.6")
    g.add_argument("--after", type=int, default=30, help="the lead must also be there this many frames later (default 30)")
    g.add_argument("--exact-row", action="store_true", help="do not move --to to a steadier frame nearby")
    g.add_argument("--focus", help="FRAME1,FRAME2: half of all edits rework these frames (wall tricks, take-offs)")
    g.add_argument("--lock-items", action="store_true", help="keep items on the ghost's frames in finish searches too")
    g.add_argument("--wheelie-rule", type=float, help="ms per extra frame of turning in a wheelie without a boost (sections .3, finish 0)")
    g = ap.add_argument_group("plans")
    g.add_argument("--step", type=int, default=60, help="--walk: frames further back per step")
    g.add_argument("--repeat", action="store_true", help="finish searches: start again with new random numbers until stopped")
    g.add_argument("--seconds", type=float, help="limit for the whole run, without pauses")
    g.add_argument("--min-gain", type=float, default=.3, help="ms under which a step counts as nothing")
    ap.add_argument("--out", type=Path, help="new run folder")
    a = ap.parse_args(argv)
    if a.resume:
        if a.ghost or a.out or a.list:
            ap.error("Use --resume RUN with optional --seconds")
        a = resumed(a)
    elif not a.ghost:
        ap.error("Supply a ghost or --resume RUN")
    try:
        if not a.resume:                                      # a saved run already holds rows
            for name in ("start", "walk"):
                if getattr(a, name) is not None:
                    setattr(a, name, getattr(a, name) - FRAME)
            if a.to != "finish":
                a.to = str(int(a.to) - FRAME)
            if a.focus:
                a.focus = ",".join(str(int(x) - FRAME) for x in a.focus.split(","))
        a.settings = {k: v for k, v in vars(a).items() if not isinstance(v, Path) and k not in ("resume", "seconds", "list", "state", "ghost", "out", "line")}
        a.soft = [float(x) for x in a.soft.split(",") if x]
        a.focus = [int(x) for x in a.focus.split(",")] if a.focus else None
        a.stop = None if a.to == "finish" else int(a.to)
    except ValueError:
        ap.error("--soft, --focus and --to take numbers")
    if not a.list and sum(x is not None for x in (a.start, a.last, a.walk)) != 1:
        ap.error("Choose one of --from, --last and --walk (or --list)")
    if a.stop is not None and (a.start is None or a.stop <= a.start):
        ap.error("--to needs --from, and a later frame")
    if a.carry and a.stop is None:
        ap.error("--carry needs --from and --to FRAME")
    if a.focus and (len(a.focus) != 2 or a.focus[0] >= a.focus[1]):
        ap.error("--focus takes two frames")
    if (a.push or a.side_free != 100) and not a.loose:
        ap.error("--push and --side-free need --loose")
    if a.repeat and (a.stop is not None or a.walk is not None):
        ap.error("--repeat is for finish searches")
    if a.seconds is not None and not 0 < a.seconds < math.inf:
        ap.error("--seconds must be positive")
    if min(a.minutes, a.flat, a.workers, a.restart, a.step) <= 0 or a.islands < 2 or a.pop < 16 * a.islands or a.explore < 0 or a.after < 0 or a.seed < 0:
        ap.error("Search budgets must be positive, with at least 2 islands of 16 runs")
    return a


def resumed(a):
    """Settings and best ghost of an earlier run."""
    try:
        state = json.loads((a.resume / "checkpoint.json").read_text(encoding="utf8"))
        entry = state["history"][-1]
        if state["version"] != 1 or state["kind"] != "section" or Path(entry["file"]).name != entry["file"]:
            raise ValueError
        ghost = a.resume / entry["file"]
        if sha256(ghost.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("The saved ghost has changed")
        if (a.resume / "STOP").exists():
            raise ValueError("Remove the STOP marker before restarting this run")
    except (OSError, KeyError, ValueError) as error:
        sys.exit(f"ERROR: {error if type(error) is ValueError and str(error) else 'This folder holds no section search checkpoint'}")
    b = argparse.Namespace(**state["settings"], resume=a.resume, seconds=a.seconds, out=a.resume, ghost=ghost, line=None, list=False, state=state)
    return b


def plan_name(a):
    return "walk back" if a.walk is not None else "section" if a.stop is not None else "ending"


def main(argv=None):
    a = options(argv)
    state = getattr(a, "state", None)
    control = Control(a.seconds, *((state["seconds"], state["frames"]) if state else ()))
    if state:
        control.searches, control.generations = state["planner"]["count"]["section"], state["sections"]["turn"]
    before = signal.getsignal(signal.SIGINT)
    race = lock = log = None
    try:
        signal.signal(signal.SIGINT, lambda *_: setattr(control, "halted", True))
        CpuEngine.budget = control
        race = Race(a.ghost.resolve(), a.workers, a.pop, 0 if a.list else MAX_ROWS)
        if a.list:
            print(json.dumps(dict(overview(race), exact_ms=race.exact))) if a.json else list_rows(race)
            return 0
        last = race.finish - GO
        for name in ("start", "walk"):
            if getattr(a, name) is not None and not 10 <= getattr(a, name) <= last - 10:
                raise ValueError(f"Frames must be between {FRAME + 10} and {FRAME + last - 10}. GO is frame {FRAME}, the finish is frame {FRAME + last}")
        if a.last is not None:
            if not 10 <= a.last <= last - 10:
                raise ValueError(f"The last frames must be between 10 and {last - 10}")
            a.start, a.last = last - a.last, None             # a resumed run keeps the same first row
            a.settings.update(start=a.start, last=None, last_rows=last - a.start)
        if a.stop is not None and a.stop >= last - 40:        # nothing left to carry: score it on the finish itself
            print(f"Frame {a.stop + FRAME} is at the finish (frame {last + FRAME}): searching from frame {a.start + FRAME} to the finish", flush=True)
            a.stop, a.carry = None, False
            a.settings.update(to="finish", carry=False)
        if a.walk is None and a.stop is None:
            a.settings.update(last_rows=last - a.start)
        out = (a.out or HOME / "runs" / datetime.now().strftime("section-%Y%m%d-%H%M%S")).resolve()
        if not state:
            out.mkdir(parents=True)
            data = a.ghost.read_bytes()
            (out / "input.rkg").write_bytes(data)
            state = dict(version=1, kind="section", strategy=plan_name(a), settings=a.settings, options=dict(workers=a.workers, seed=a.seed),
                         history=[dict(file="input.rkg", ms=race.head["timeMs"], exact_ms=race.exact, sha256=sha256(data).hexdigest(),
                                       stage="input", seconds=0)])
        lock = (out / ".session.lock").open("a+b")
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("Another process is using this run") from None
        save_best(out, a.ghost.read_bytes())
        log = (out / "search.log").open("a", encoding="utf8")

        def say(text):
            print(text, flush=True)
            log.write(text + "\n")
            log.flush()

        say(f"{a.ghost.name}: {clock(race.head['timeMs'])}, exact {race.exact:.4f}, finish on frame {last + FRAME}. Output: {out}")
        s = Session(race, a, out, say, control, state)
        s.checkpoint()
        if a.line:
            q = legal(np.load(a.line))
            s.line = race.inputs.copy()
            s.line[:len(q)] = q
        try:
            if a.walk is not None:
                s.walk(a.walk)
            elif a.stop is None:
                s.ending(a.start)
                while a.repeat:
                    s.ending(a.start)
            else:
                row, q = (a.stop, race.gates()[min(a.stop, last - 1)]) if a.exact_row else race.snap(a.stop)
                if row != a.stop:
                    say(f"The section now ends on frame {row + FRAME} instead of {a.stop + FRAME}: steadier, so the lead is easier to trust")
                if q < 2:
                    say("WARNING: no calm frame near the end of this section. A lead measured in a drift, hop or flight often vanishes.")
                (s.carry if a.carry else s.section)(a.start, row)
        except Halted:
            pass
        if control.halted:
            say("Stopped. Everything found so far is saved.")
        s.checkpoint()
        control.status()
        first = state["history"][0]["exact_ms"]
        result = dict(input_exact_ms=first, best_exact_ms=s.best, saved_ms=first - s.best, seconds=state["seconds"],
                      runs=s.s.runs, frames=control.frames)
        (out / "result.json").write_text(json.dumps(result, indent=2))
        say(f"DONE in {control.now() / 60:.1f} min, {s.s.runs:,} runs. " + (f"{clock(math.ceil(first))} -> {clock(math.ceil(s.best))}, {first - s.best:.4f} ms saved: "
            f"{out / ghost_name(race.head, 'best')} (Kinoko only)" if s.best < first else "No faster finish." + (" The lead is in line-*.npy; use --carry to take it on." if a.stop and not a.carry else "")))
        return 0
    finally:
        CpuEngine.budget = None
        signal.signal(signal.SIGINT, before)
        if race:
            race.eng.close()
        for f in (log, lock):
            if f:
                f.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(f"ERROR: {error}")
