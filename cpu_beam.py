#!/usr/bin/env python3
"""Find a faster Mario Kart Wii time trial run from a few ghosts of one course and combo.

    %(prog)s my_ghosts

my_ghosts is a folder of .rkg files (or name the files themselves). The fastest few are used, and the result is
saved in the runs folder. A result is a Kinoko result: play it back in Dolphin before you call it a time.
"""

from __future__ import annotations

from cpu_engine import search_engine
import argparse
import math
import os
import sys
import time
from collections import Counter

import numpy as np

import driving
from cpu_engine import CHECK_CMD, COLS, FROZEN, ROW, SEARCH_CMD, CpuEngine, default_workers
import gamefiles
from names import CHARACTERS, COURSES, VEHICLES, name_of, slug
from rkg import (GO_FRAME, decode_rkg, encode_rkg, find_best_start_boost_frame, load_policy, parse_rkg,
                 real_input_end, snap)

# --effort: how wide the search is. Any of these can still be set on its own.
EFFORT = {"quick": dict(beam=128, top_ghosts=2), "normal": dict(beam=384, top_ghosts=3),
          "deep": dict(beam=768, top_ghosts=5)}
# the options shown by --help; --help-all shows every option
EVERYDAY = {"help", "help_all", "inputs", "out", "effort", "top_ghosts", "no_grafts", "workers", "seed", "start_rkg",
            "start_frame", "verbose"}


def clock(ms):
    """Milliseconds as the game shows a time: 1:08.722"""
    ms = int(ms)
    return f"{ms // 60000}:{ms % 60000 // 1000:02d}.{ms % 1000:03d}"


def find_ghosts(inputs):
    """The .rkg files named by the command line: files as given, folders expanded. Returns (paths, any folder)."""
    paths, folder = [], False
    for p in inputs:
        if os.path.isdir(p):
            folder = True
            paths += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.lower().endswith(".rkg")]
        elif os.path.isfile(p):
            paths.append(p)
        else:
            sys.exit(f"{p}: no such file or folder")
    return paths, folder

FINISH_RATE = 7e-4  # completion gained per frame at racing speed: what each frame of slack at the finish is worth
SPEED_BONUS = 2e-4
NEUTRAL = (0, 0, 0.0, 0.0)  # (buttons, trick, stickX, stickY), the order encode_rkg uses
ACCEL = (1, 0, 0.0, 0.0)    # padding past the end of a ghost's recording in a graft
MT_FULL = 270.0   # mtCharge at which a mini-turbo is fully charged
SMT_FULL = 300.0  # smtCharge at which a super mini-turbo is charged
# scales that turn each component of a state difference into "about 1": used by --match-weight / --state-align
MATCH_POS, MATCH_SPEED, MATCH_HEAD, MATCH_MT = 300.0, 15.0, 0.3, 0.3
MATCH_COMP = 0.03  # a reference point only counts if its race completion is this close
PROBE = 18         # row column of the wall distance (visible walls), written when a job asks for it

ix = COLS.index
STAGE, TIMER = ix("stage"), ix("timerMs")
CI, SI, MI = ix("completion"), ix("speed"), ix("mushrooms")
PXI, PYI, PZI, QXI = ix("px"), ix("py"), ix("pz"), ix("qx")
DSI, MTI, FLI, SMTI = ix("driftState"), ix("mtCharge"), ix("flags"), ix("smtCharge")
HSI = ix("hopStickX")
TRACK_COLS = [PXI, PZI, CI, SI, QXI, QXI + 1, QXI + 2, QXI + 3, DSI, MTI, PYI]


def release_variants(seq, holds=(1, 2, 3), earlies=(1, 2)):
    """Variants of a segment's inputs around its first drift release: held `holds` frames longer, or let go
    `earlies` frames sooner."""
    i = next((k for k in range(1, len(seq)) if (seq[k - 1][0] & 8) and not (seq[k][0] & 8)), None)
    if i is None:
        return []
    out = []
    for h in holds:
        v = list(seq)
        for j in range(h):
            if i + j < len(v):
                v[i + j] = seq[i - 1]
        out.append(v)
    for e in earlies:
        v = list(seq)
        for j in range(e):
            if i - 1 - j >= 0:
                v[i - 1 - j] = seq[i]
        out.append(v)
    return out


def raw_block(lists):
    """Nested lists of (buttons, trick, sx, sy) tuples, shape (..., 4) -> int32 (..., 4) in the engine's input layout
    (buttons, stickX bits, stickY bits, trick)."""
    a = np.asarray(lists, np.float64)
    out = np.empty(a.shape, np.int32)
    out[..., 0] = a[..., 0]
    out[..., 1] = a[..., 2].astype(np.float32).view(np.int32)
    out[..., 2] = a[..., 3].astype(np.float32).view(np.int32)
    out[..., 3] = a[..., 1]
    return out


def tuples(raw):
    sx = raw[:, 1].view(np.float32)
    sy = raw[:, 2].view(np.float32)
    return [(int(raw[i, 0]), int(raw[i, 3]), float(sx[i]), float(sy[i])) for i in range(len(raw))]


def fwd(qx, qy, qz, qw):
    """x/z of the kart's forward axis from its orientation quaternion."""
    return 2 * (qx * qz + qw * qy), 1 - 2 * (qx * qx + qy * qy)


def variant_key(row):
    """Only compare variants within the same position/speed/drift bucket."""
    x, z = fwd(*row[QXI:QXI + 4])
    # 72 circular bins, centred on 0, 5, ... degrees. Ignore accelerator chatter.
    heading = round(math.atan2(x, z) * (36 / math.pi)) % 72
    return (heading, int(row[PYI] // 20), int(row[FLI]) & 0x3fffc,
            int(row[MTI] // 90), int(row[SMTI] // 100), int(row[MI]), np.sign(row[HSI]))


class FastRng:
    """The draws of numpy's default_rng(seed).integers(0, n) -- the same numbers in the same order -- without numpy's
    per-call overhead (0.4 us instead of 2.5 us, and 15 us for Generator.choice). numpy turns each 64-bit PCG64 output
    into two 32-bit values (low half first) and maps one to 0..n-1 with Lemire's method; this does the same on raw
    outputs fetched in blocks, so a search gives the same result as one that draws with numpy itself."""

    def __init__(self, seed):
        self.bg = np.random.default_rng(seed).bit_generator
        self.buf, self.pos, self.half = [], 0, None

    def below(self, n):
        if n == 1:
            return 0
        while True:
            if self.half is not None:
                v, self.half = self.half, None
            else:
                if self.pos >= len(self.buf):
                    self.buf, self.pos = self.bg.random_raw(8192).tolist(), 0
                x = self.buf[self.pos]
                self.pos += 1
                self.half = x >> 32
                v = x & 0xFFFFFFFF
            m = v * n
            left = m & 0xFFFFFFFF
            if left >= n or left >= (0x100000000 - n) % n:
                return m >> 32


STICK_STEPS = (-3, -2, -1, 1, 2, 3)
# Raw ghost stick values are integer sevenths. Include the spare RKG nibble.
STICK_SHIFT = tuple({i/7: snap(max(-1., min(1., i/7+d/7))) for i in range(-7,9)}
                    for d in STICK_STEPS)


class Node:
    """A beam entry: a snapshot slot plus how it was reached (its parent and the segment that led here)."""
    __slots__ = ("slot", "frame", "prev", "raw", "base", "lineage", "kind", "value", "info")

    def __init__(self, slot, frame, prev, raw, base, lineage, kind, value=0.0, info=None):
        self.slot, self.frame, self.prev, self.raw, self.base = slot, frame, prev, raw, base
        self.lineage, self.kind, self.value, self.info = lineage, kind, value, info

    def chain(self):
        out, n = [], self
        while n is not None:
            out.append(n)
            n = n.prev
        return out[::-1]

    def inputs(self):
        """Every input from frame 0 to this node, as (buttons, trick, stickX, stickY) tuples."""
        out = []
        for n in self.chain():
            out += list(n.base) if n.raw is None else tuples(n.raw)
        return out

    def kinds(self):
        return [n.kind for n in self.chain() if n.kind is not None]


class Search:
    def __init__(self, args, eng):
        self.a = args
        self.eng = eng
        self.pcap = args.beam + args.top_ghosts + 4
        self.areas = [0, self.pcap]  # parent areas (double buffered)
        self.tracks = None
        self.ref_gi = None    # index of the --search-ref ghost
        self.ref = None      # (points, 8) float32: every ghost's state per frame, for --match-weight
        self.line = None     # (points, 2) float32: every reference ghost's (px, pz) path, for --line-weight
        self.line_y = None   # (points,) height of each line point, for --max-line-dy
        self.policy_on = bool(args.policy)
        self.step_no = 0
        self.windows = None   # bool per frame: where the search may deviate from the reference (None = everywhere)
        self.native = None
        self.rng = FastRng(args.seed)
        self.t_build = self.t_score = 0.0

    def value_of(self, r):
        """Value of state rows (n, ROW): higher is better."""
        a = self.a
        v = r[:, CI] + SPEED_BONUS * r[:, SI] + a.mushroom_bonus * r[:, MI]
        if self.line is not None and (a.line_weight > 0 or a.max_line_dist > 0):
            dist, dy = self.line_check(r)
            if a.line_weight > 0:
                v = v - a.line_weight * np.maximum(dist - a.line_tolerance, 0.0)
            if a.max_line_dist > 0:   # out of bounds is not a route: such a child can never be kept
                v = np.where((dist > a.max_line_dist) | (np.abs(dy) > a.max_line_dy), -1e9, v)
        if a.mt_weight > 0:   # a charging mini-turbo is worth its eventual boost, which a short lookahead cannot see
            drifting = (r[:, FLI].astype(np.int64) & 16) != 0
            v = v + a.mt_weight * np.minimum(r[:, MTI], MT_FULL) / MT_FULL * drifting
        if a.mushrooms_total > 0:   # at most one mushroom per lap
            v = np.where(r[:, MI] < (a.mushrooms_total - np.floor(r[:, CI])), -1e9, v)
        if a.smt_weight > 0:   # charge progress through the mini-turbo and then the super mini-turbo
            drifting = (r[:, FLI].astype(np.int64) & 16) != 0
            v = v + a.smt_weight * (np.minimum(r[:, MTI], MT_FULL) + r[:, SMTI]) / (MT_FULL + SMT_FULL) * drifting
        if self.ref is not None and a.match_weight > 0:
            v = v - a.match_weight * self.match_dist(r)
        return v

    def match_dist(self, r):
        """Normalised distance (position, speed, heading, mini-turbo charge, drift state) from each race to the nearest
        reference-ghost frame at about the same race completion; capped at 10."""
        fx, fz = fwd(*(r[:, QXI + k] for k in range(4)))
        c = np.stack([r[:, PXI], r[:, PZI], r[:, CI], r[:, SI], fx, fz, r[:, MTI] / MT_FULL, r[:, DSI]],
                     axis=1).astype(np.float32)
        # Only reference points within MATCH_COMP of the race's completion count, and the reference is sorted by
        # completion, so each race needs a short run of it instead of all of it (same numbers, a fraction of the work).
        R = self.ref
        rc = R[:, 2].astype(np.float64)
        lo = np.searchsorted(rc, c[:, 2].astype(np.float64) - (MATCH_COMP + 1e-3))
        hi = np.searchsorted(rc, c[:, 2].astype(np.float64) + (MATCH_COMP + 1e-3))
        out = np.empty(len(c), np.float32)
        for k in range(0, len(c), 2048):
            q = c[k:k + 2048, None, :]
            W = max(int((hi[k:k + 2048] - lo[k:k + 2048]).max()), 1)
            j = lo[k:k + 2048, None] + np.arange(W)[None, :]
            inside = j < hi[k:k + 2048, None]
            P = R[np.minimum(j, len(R) - 1)]            # (n, W, 8)
            d2 = (((q[..., 0] - P[..., 0]) ** 2 + (q[..., 1] - P[..., 1]) ** 2) / MATCH_POS ** 2
                  + ((q[..., 3] - P[..., 3]) / MATCH_SPEED) ** 2
                  + ((q[..., 4] - P[..., 4]) ** 2 + (q[..., 5] - P[..., 5]) ** 2) / MATCH_HEAD ** 2
                  + ((q[..., 6] - P[..., 6]) / MATCH_MT) ** 2
                  + (q[..., 7] != P[..., 7]))
            d2 = np.where(~inside | (np.abs(q[..., 2] - P[..., 2]) > MATCH_COMP), 1e6, d2)
            out[k:k + 2048] = np.sqrt(d2.min(axis=1))
        return np.minimum(out, 10.0).astype(np.float64)

    def line_check(self, r):
        """(distance in x/z to the nearest point of any reference path, height difference to that point)."""
        pos = np.stack([r[:, PXI], r[:, PZI]], axis=1).astype(np.float32)
        py = r[:, PYI].astype(np.float32)
        # A k-d tree proposes the few nearest line points; the distance itself is then computed for those in float32,
        # taking the lowest index on a tie, so the result does not depend on the tree.
        K = min(8, len(self.line))
        _, cand = self.line_tree.query(pos.astype(np.float64), k=K)
        cand = np.sort(cand.reshape(len(pos), K), axis=1)
        d = ((pos[:, None, :] - self.line[cand]) ** 2).sum(axis=2)
        j = cand[np.arange(len(pos)), d.argmin(axis=1)]
        dist = np.sqrt(d.min(axis=1))
        dy = py - self.line_y[j]
        return dist.astype(np.float64), dy.astype(np.float64)

    def reached(self, r):
        """Races (any leading shape, last axis = row) that have finished -- or, with a gate or --stop-completion,
        arrived there."""
        a = self.a
        done = r[..., STAGE] >= 4
        if a.gate_pos:
            gx, gz = a.gate_pos
            tx, tz = a.gate_dir
            dx, dz = r[..., PXI] - gx, r[..., PZI] - gz
            ahead = dx * tx + dz * tz >= 0                         # past the gate plane...
            lat = dx * tz - dz * tx    # signed: positive = to the left of the gate direction
            lo = -a.gate_lateral if a.gate_lateral_min is None else a.gate_lateral_min
            hi = a.gate_lateral if a.gate_lateral_max is None else a.gate_lateral_max
            ok = (lat >= lo) & (lat <= hi)
            if a.gate_heading_cos > -1.0:   # the kart must also be pointing along the gate direction
                fx, fz = fwd(*(r[..., QXI + k] for k in range(4)))
                ok = ok & (fx * tx + fz * tz >= a.gate_heading_cos)
            if a.gate_mushrooms_min >= 0:
                ok = ok & (r[..., MI] >= a.gate_mushrooms_min)
            if a.gate_smt_min > 0:
                ok = ok & (r[..., SMTI] >= a.gate_smt_min)
            if a.gate_drift_state >= 0:
                ok = ok & (r[..., DSI].astype(np.int64) >= a.gate_drift_state)
            done = done | (ahead & ok & (r[..., CI] >= a.stop_completion - 0.02))
        elif a.stop_completion:
            done = done | (r[..., CI] >= a.stop_completion)
        return done

    @staticmethod
    def respawning(r):
        return (r[..., FLI].astype(np.int64) & (1 << 14)) != 0

    def run_fixed(self, parents, raw, dests=None, every_frame=True, policy=None):
        """Run raw (n, F, 4) from snapshot slots `parents` (-1 = frame 0). Returns rows (n, F, ROW) -- a view of the
        shared result buffer, valid until the next run -- or a copy (n, ROW) of the final rows."""
        n, F = raw.shape[:2]
        eng = self.eng
        if not (raw.base is not None and raw.flags.c_contiguous and raw.ctypes.data == eng.inputs.ctypes.data):
            eng.inputs[:n * F] = raw.reshape(n * F, 4)
        j = eng.jobs(n)
        j["parent"] = parents
        j["dest"] = -1 if dests is None else dests
        j["frames"] = F
        j["in_ofs"] = np.arange(n) * F
        if policy:   # extra job fields: the workers' policy chooses some of the inputs, or the wall distance is wanted
            for k, v in policy.items():
                j[k] = v
        if every_frame:
            j["row_ofs"] = np.arange(n) * F
            j["row_mode"] = 0
            eng.run(n)
            return eng.rows[:n * F].reshape(n, F, ROW)   # a view: valid until the next run
        j["row_ofs"] = np.arange(n)
        j["row_mode"] = 1
        eng.run(n)
        return eng.rows[:n].copy()

    # ------------------------------------------------------------------ grafts
    def align(self, gi, x, z, completion, info=None):
        tr = self.tracks[gi]
        reached = self.reached_max[gi]   # running maximum of the ghost's completion
        k0 = int(np.searchsorted(reached, completion))
        k0 = min(k0, len(tr) - 1)
        lo, hi = max(0, k0 - self.a.graft_window), min(len(tr), k0 + self.a.graft_window + 1)
        d = (tr[lo:hi, 0] - x) ** 2 + (tr[lo:hi, 1] - z) ** 2
        if self.a.state_align and info is not None:  # also match speed, heading, mini-turbo charge and drift state
            t = tr[lo:hi]
            fxn, fzn = fwd(*(float(info[QXI + k]) for k in range(4)))
            tfx, tfz = fwd(t[:, 4], t[:, 5], t[:, 6], t[:, 7])
            d = (d / MATCH_POS ** 2 + ((t[:, 3] - float(info[SI])) / MATCH_SPEED) ** 2
                 + ((tfx - fxn) ** 2 + (tfz - fzn) ** 2) / MATCH_HEAD ** 2
                 + ((t[:, 9] - float(info[MTI])) / MT_FULL / MATCH_MT) ** 2 + (t[:, 8] != float(info[DSI])))
        return lo + int(np.argmin(d))

    @staticmethod
    def ghost_slice(gf, start, n):
        if start >= 0 and start + n <= len(gf):
            return gf[start:start + n]
        return [gf[i] if 0 <= i < len(gf) else ACCEL for i in range(start, start + n)]

    def mutated(self, c, gi, start, seg, ch_c, ch_i, ch_v):
        """Ghost gi's segment at `start` with a few short runs of frames whose stick is moved by a few sevenths, as a
        list of stick changes for child c."""
        o = start + self.gpad
        sx = self.gsx[gi][o:o + seg]
        below = self.rng.below
        for _ in range(1 + below(3)):
            first = below(seg)
            run = 1 + below(5)
            shift = STICK_SHIFT[below(6)]
            for i in range(first, min(first + run, seg)):
                v = shift[sx[i]]
                sx[i] = v
                ch_c.append(c)
                ch_i.append(i)
                ch_v.append(v)

    # ------------------------------------------------------------------ one search step
    def _python_children(self, nodes, ghosts, frame, seg):
        a = self.a
        L = a.lookahead
        # Children are described by where their inputs come from, and the inputs are gathered in one go afterwards:
        # the segment is a ghost's frames from seg_o (padded with NEUTRAL past its end if seg_n, else with ACCEL), with
        # the stick changes in ch_* applied; the lookahead is ghost la_g's frames from la_o.
        specs = []                                   # (parent index, label)
        seg_g, seg_o, seg_n, la_g, la_o = [], [], [], [], []
        ch_c, ch_i, ch_v = [], [], []
        listed, lists = [], []                       # children whose segment is given as a tuple list instead

        pol = self.policy_on
        kind, temp, stick, hold = [], [], [], []     # policy children: 0 = given inputs, 1 = policy, 2 = forced stick

        def child(pi, label, g_seg, o_seg, neutral, g_la, o_la, k=0, t=0.0, st=0.0, h=0):
            if pol:
                kind.append(k)
                temp.append(t)
                stick.append(st)
                hold.append(h)
            specs.append((pi, label))
            seg_g.append(g_seg)
            seg_o.append(o_seg)
            seg_n.append(neutral)
            la_g.append(g_la)
            la_o.append(o_la)

        for pi, n in enumerate(nodes):
            if n.lineage is not None:
                gi = n.lineage
                child(pi, "ghost", gi, frame, True, gi, frame + seg)
                for _ in range(a.mutations):
                    self.mutated(len(specs), gi, frame, seg, ch_c, ch_i, ch_v)
                    child(pi, "ghost_mut", gi, frame, True, gi, frame + seg)
            if a.grafts:
                x, z, comp = float(n.info[PXI]), float(n.info[PZI]), float(n.info[CI])
                for gi, g in enumerate(ghosts):
                    if gi == n.lineage:
                        continue
                    k = self.align(gi, x, z, comp, n.info)
                    if g.get("partial") and k + seg + max(a.graft_shifts) > g["real_end"]:
                        continue  # past the end of a partial ghost's real inputs there is nothing to copy
                    for sh in a.graft_shifts:
                        child(pi, "graft_ref" if (sh == 0 and gi == self.ref_gi) else "graft", gi, k + sh, False, gi,
                              k + sh + seg)
                    if a.hold_children:
                        for v in release_variants(self.ghost_slice(g["frames"], k, seg)):
                            listed.append(len(specs))
                            lists.append(v)
                            child(pi, "graft_hold", gi, k, False, gi, k + seg)
                    if a.smt_children and gi == self.smt_src and int(n.info[DSI]) in (1, 2):
                        # a drifting node: keep drifting while steering into the drift for h frames (that charges the
                        # super mini-turbo), then carry on with this graft source's inputs
                        inward = 1.0 if float(n.info[HSI]) == -1.0 else -1.0
                        for h in (6, 12, 24, 40):
                            hh = min(h, seg)
                            for st in (inward, inward * 3 / 7):
                                listed.append(len(specs))
                                lists.append([(11, 0, st, 0.0)] * hh + list(self.ghost_slice(g["frames"], k + hh, seg - hh)))
                                child(pi, "smt_hold", gi, k, False, gi, k + seg)
                    for _ in range(a.graft_mutations):
                        self.mutated(len(specs), gi, k, seg, ch_c, ch_i, ch_v)
                        child(pi, "graft_mut", gi, k, False, gi, k + seg)
            if a.reverse_children and float(n.info[SI]) < a.stuck_speed:
                back = min(10, seg)
                for st in (-1.0, 0.0, 1.0):  # reverse with the stick one way, then drive out the other way
                    listed.append(len(specs))
                    lists.append([(2, 0, st, 0.0)] * back + [(1, 0, -st, 0.0)] * (seg - back))
                    child(pi, "reverse", 0, frame, False, 0, -self.gpad)   # lookahead: accelerate straight
            if pol:   # the policy drives: greedily, sampled at a temperature, or after a forced stick for a few frames
                child(pi, "policy", 0, frame, True, 0, frame + seg, 1)
                for k in range(a.sampled):
                    child(pi, "policy_T", 0, frame, True, 0, frame + seg, 1, a.temps[k % len(a.temps)])
                for st in a.forced:
                    child(pi, "forced", 0, frame, True, 0, frame + seg, 2, 0.0, st, 4 + self.rng.below(7))
        if self.windows is not None:   # --search-ref / --search-windows: outside the windows only follow the reference
            w = self.windows
            if not (w[frame:frame + seg].any() if frame < len(w) else False):
                # keep playing its own ghost, or the reference aligned to it. (The mutations above were still drawn,
                # so the random stream does not depend on the windows.) Neither kind has stick changes or a list.
                keep = [c for c, sp in enumerate(specs) if sp[1] in ("ghost", "graft_ref")]
                specs = [specs[c] for c in keep]
                seg_g, seg_o, seg_n = ([v[c] for c in keep] for v in (seg_g, seg_o, seg_n))
                la_g, la_o = ([v[c] for c in keep] for v in (la_g, la_o))
                ch_c, ch_i, ch_v, listed, lists = [], [], [], [], []
                kind, temp, stick, hold = ([0] * len(keep) for _ in range(4))
        if len(specs) > a.work:
            sys.exit(f"{len(specs)} children do not fit in --work {a.work}; lower --beam or raise --work")
        C = len(specs)
        F = seg + L
        raw = np.empty((C, F, 4), np.int32)
        seg_g, seg_o = np.array(seg_g)[:, None], np.array(seg_o)[:, None] + self.gpad
        raw[:, :seg] = self.GA[seg_g, seg_o + np.arange(seg)]
        nz = np.nonzero(seg_n)[0]
        if len(nz):
            raw[nz, :seg] = self.GN[seg_g[nz], seg_o[nz] + np.arange(seg)]
        if listed:
            raw[listed, :seg] = raw_block(lists)
        if ch_c:
            raw[ch_c, ch_i, 1] = np.array(ch_v, np.float32).view(np.int32)
        raw[:, seg:] = self.GA[np.array(la_g)[:, None], np.array(la_o)[:, None] + self.gpad + np.arange(L)]
        parents = np.array([nodes[s[0]].slot for s in specs], np.int32)
        return specs, raw, parents, (kind, temp, stick, hold)

    def fixed_children(self,parents,raw,probe):
        # Identical inputs are reusable only from the same parent slot.
        # Policy-driven children have independent RNG seeds and bypass this.
        first={}
        copies=[]
        for j,(parent,child) in enumerate(zip(parents,raw)):
            source=first.setdefault((int(parent),child.tobytes()),j)
            if source!=j:
                copies.append((j,source))
        if not copies:
            return self.run_fixed(parents,raw,policy=dict(probe=probe))
        selected=list(first.values())
        n,frames=raw.shape[:2]
        self.eng.inputs[:n*frames]=raw.reshape(-1,4)
        jobs=self.eng.jobs(len(selected))
        jobs['parent']=parents[selected]
        jobs['dest']=-1
        jobs['frames']=frames
        jobs['in_ofs']=jobs['row_ofs']=np.asarray(selected)*frames
        jobs['probe']=probe
        self.eng.run(len(selected))
        rows=self.eng.rows[:n*frames].reshape(n,frames,ROW)
        dst,src=np.asarray(copies).T
        rows[dst]=rows[src]
        return rows

    def expand(self, nodes, ghosts, frame, seg):
        a = self.a
        L = a.lookahead
        t0 = time.perf_counter()
        pol = self.policy_on
        native_meta = None
        if self.native is not None:
            specs, raw, parents, native_meta = self.native.generate(a,nodes,frame,seg)
        else:
            specs, raw, parents, (kind,temp,stick,hold) = self._python_children(nodes,ghosts,frame,seg)
        if getattr(a,'physics',False) and not pol and self.windows is None:
            # Append children to both builders without altering protected ghosts or RNG order.
            extra=[]
            seen=set()
            for j,(pi,label) in enumerate(specs):
                if len(extra)>=8 or len(specs)+len(extra)>=a.work:
                    break
                if pi in seen or label not in ('ghost','graft','graft_ref'):
                    continue
                seen.add(pi)
                child=driving.beam_child(self.eng.vehicle_stats,nodes[pi].info,raw[j],seg)
                if child is not None:
                    extra.append((pi,child))
            if extra:
                raw=np.concatenate((raw,np.stack([x for _,x in extra])))
                parents=np.concatenate((parents,np.array([nodes[i].slot for i,_ in extra],np.int32)))
                specs.extend((i,'physics') for i,_ in extra)
                if native_meta is not None:
                    meta=np.array([(i,3,-1) for i,_ in extra],np.int32)
                    native_meta=np.concatenate((native_meta,meta))
        C, F = raw.shape[:2]
        self.t_build += time.perf_counter() - t0

        if pol:
            # the segment is the policy's for the policy children; the lookahead is the greedy policy for every child.
            # Sampling is seeded per child, so a run does not depend on which worker took what.
            self.step_no += 1
            seeds = (self.a.seed * 1000003 + self.step_no * 65537 + np.arange(C)) & 0xFFFFFFFF
            policy = dict(seg=seg, seg_policy=(np.array(kind) != 0).astype(np.int32), la_policy=1,
                          hold=np.array(hold, np.int32), temp=np.array(temp, np.float32),
                          stick=np.array(stick, np.float32), seed=seeds.astype(np.uint32))
            policy["probe"] = int(a.wall_probe_weight > 0)
            rows = self.run_fixed(parents, raw, policy=policy)
            raw = self.eng.inputs[:C * F].reshape(C, F, 4).copy()   # with the inputs the policy chose
        else:
            rows = self.fixed_children(parents,raw,int(a.wall_probe_weight>0))     # (C, F, ROW)

        t0 = time.perf_counter()
        segr = rows[:, :seg]
        reach = self.reached(segr)
        any_s = reach.any(axis=1)
        first_s = reach.argmax(axis=1)
        done = np.where(any_s, first_s + 1, -1).astype(np.int32)
        at = segr[np.arange(C), first_s]
        arr_ch = np.where(any_s, np.minimum(at[:, MTI], MT_FULL) + at[:, SMTI], 0.0)
        if a.stop_completion:   # an arrival is timed by its frame, less a credit for the charge it arrives with
            ms = np.where(any_s, (frame + first_s + 1) * 1000.0
                          - a.gate_mt_bonus * (np.minimum(at[:, MTI], MT_FULL) + at[:, SMTI]), 0.0)
        else:
            ms = np.where(any_s, at[:, TIMER], 0.0)
        arr_mu = np.where(any_s, at[:, MI], 0).astype(np.int32)
        fell = self.respawning(segr).any(axis=1)
        seg_rows = rows[:, seg - 1].copy()
        hitwall = None
        if a.wall_invalid:   # a child that touches a wall is dropped, and its finish is not a finish
            wall = (rows[:, :, FLI].astype(np.int64) & (1 << 10)) != 0
            hitwall = wall[:, :seg].any(axis=1)
            done = np.where(hitwall & (done >= 0), -1, done).astype(np.int32)
        if a.max_line_dist > 0 and self.line is not None:
            dist_s, dy_s = self.line_check(seg_rows)
            oob_s = (dist_s > a.max_line_dist) | (np.abs(dy_s) > a.max_line_dy)
            done = np.where(oob_s & (done >= 0), -1, done).astype(np.int32)   # a finish out of bounds is not a finish
        airfall = None
        if a.air_fall_frames > 0:
            # frames in a row spent airborne and descending: a kart that keeps doing that is falling off the course
            py = rows[:, :, PYI]
            prev = np.concatenate([np.array([nodes[sp[0]].info[PYI] for sp in specs])[:, None], py[:, :-1]], axis=1)
            cond = ((rows[:, :, FLI].astype(np.int64) & 4) == 0) & (py < prev - 0.5)
            idx = np.arange(F)[None, :]
            air = idx - np.maximum.accumulate(np.where(cond, -1, idx), axis=1)   # length of the run ending here
            airfall = air >= a.air_fall_frames
            fell = fell | airfall[:, :seg].any(axis=1)
        slow = None
        if a.stuck_penalty > 0:
            low = np.abs(rows[:, :, SI]) < a.stuck_speed
            slow = low[:, :seg].sum(axis=1)
        if L > 0:
            lar = rows[:, seg:]
            reach_l = self.reached(lar)
            has = reach_l.any(axis=1) & (done < 0)
            first_l = np.where(has, reach_l.argmax(axis=1), L - 1)
            counted = np.arange(L)[None, :] <= first_l[:, None]   # frames up to the lookahead's own finish
            fell = fell | (self.respawning(lar) & counted).any(axis=1)
            if hitwall is not None:
                hitwall = hitwall | (wall[:, seg:] & counted).any(axis=1)
            if airfall is not None:
                fell = fell | (airfall[:, seg:] & counted).any(axis=1)
            if slow is not None:
                slow = slow + (low[:, seg:] & counted).sum(axis=1)
            # the state at the lookahead's finish, or its last one (first_l = L - 1, bonus 0) if it has none
            value = self.value_of(lar[np.arange(C), first_l]) + FINISH_RATE * (L - first_l - 1)
        else:
            value = self.value_of(seg_rows)
        if a.wall_probe_weight > 0:
            # the game's own sphere-vs-wall test at the end of the child's rollout: reward driving close to a wall
            pv = np.minimum(rows[:, -1, PROBE].astype(np.float32), a.wall_probe_cap)
            value = value + a.wall_probe_weight * (a.wall_probe_cap - pv) / a.wall_probe_cap
        if hitwall is not None:
            value = np.where(hitwall, -1e9, value)
        if slow is not None:
            value = value - a.stuck_penalty * slow
        value = value - a.fall_penalty * fell
        charge = np.minimum(seg_rows[:, MTI], MT_FULL) + seg_rows[:, SMTI]
        self.t_score += time.perf_counter() - t0
        return dict(specs=specs, native_meta=native_meta, chosen=raw[:, :seg], done=done, ms=ms, exact=at[:,19].copy(), value=value, seg_rows=seg_rows, charge=charge,
                    arr_charge=arr_ch, arr_mush=arr_mu)

    def select(self, nodes, ex):
        a = self.a
        if ex.get("native_meta") is not None:
            selected = self.native.select(a,nodes,ex)
            if selected is not None:
                return selected
        alive = [c for c in range(len(ex["specs"])) if ex["done"][c] < 0]
        if a.pareto and len(alive) > 1:
            # several objectives instead of one number: value, total drift charge, mushrooms held. A child beaten on
            # every objective by another is worse; ones that trade one for another are kept side by side
            idx = np.array(alive)
            obj = np.stack([np.floor(ex["value"][idx] / a.pareto_value_quant),
                            np.floor(ex["charge"][idx] / a.pareto_charge_quant),
                            ex["seg_rows"][idx, MI]], axis=1)
            dom = np.zeros(len(idx), np.int32)    # how many children dominate this one
            for k in range(0, len(idx), 512):
                o = obj[k:k + 512]
                ge = (obj[None, :, :] >= o[:, None, :]).all(axis=2)
                gt = (obj[None, :, :] > o[:, None, :]).any(axis=2)
                dom[k:k + 512] = (ge & gt).sum(axis=1)
            order = np.lexsort((-ex["value"][idx], dom))
            alive = [alive[i] for i in order]
        else:
            alive.sort(key=lambda c: -ex["value"][c])
        chosen, seen, per_parent, protected = [], set(), Counter(), {}
        for c in alive:
            pi, label = ex["specs"][c][0], ex["specs"][c][1]
            if label == "ghost" and nodes[pi].lineage is not None:
                protected[nodes[pi].lineage] = c
        # Spend at most 1/8 of the beam on second states. Keep the original
        # rank order, parent cap and unconditional reference-ghost protection.
        first_in_bucket = {}
        extra = a.beam // 8 if a.dedup == "diverse" else 0
        for c in alive:
            if len(chosen) >= a.beam:
                break
            row = ex["seg_rows"][c]
            pi = ex["specs"][c][0]
            key = (int(row[PXI] // 10), int(row[PZI] // 10), int(row[SI] // 2), int(row[DSI]))
            if a.mt_weight > 0:  # keep one node per mini-turbo stage so a charging drift is not crowded out
                key += (int(row[MTI] // 90),)
            if per_parent[pi] >= a.max_per_parent:
                continue
            if key in seen:
                if not extra or key not in first_in_bucket:
                    continue
                if variant_key(row) == variant_key(first_in_bucket[key]):
                    continue
                del first_in_bucket[key]
                extra -= 1
            elif extra:
                first_in_bucket[key] = row
            seen.add(key)
            per_parent[pi] += 1
            chosen.append(c)
        for c in protected.values():
            if c not in chosen:
                chosen.append(c)
        return chosen

    def materialize(self, nodes, ex, chosen, frame, seg, area):
        """Rebuild the chosen children as snapshots in parent area `area`: replay each one's segment from its parent."""
        first = self.areas[area]
        slots = np.arange(first, first + len(chosen), dtype=np.int32)
        parents = np.array([nodes[ex["specs"][c][0]].slot for c in chosen], np.int32)
        got = self.run_fixed(parents, ex["chosen"][chosen], dests=slots, every_frame=False)
        if not np.array_equal(got, ex["seg_rows"][chosen]):
            bad = int(np.nonzero((got != ex["seg_rows"][chosen]).any(1))[0][0])
            sys.exit(f"replay of a survivor differs from its expansion (survivor {bad}): snapshot bug")
        new = []
        for j, c in enumerate(chosen):
            pi, label = ex["specs"][c]
            p = nodes[pi]
            new.append(Node(int(slots[j]), frame + seg, p, ex["chosen"][c].copy(), None,
                            p.lineage if label == "ghost" else None, label, float(ex["value"][c]), ex["seg_rows"][c]))
        return new


def main(argv=None):
    ap = argparse.ArgumentParser(prog=SEARCH_CMD, description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter, add_help=False, epilog="--help-all lists every option.")
    ap.add_argument("-h", "--help", action="help", help="show the everyday options")
    ap.add_argument("--help-all", action="help", help="show every option")
    ap.add_argument("inputs", nargs="*", metavar="ghosts", help="a folder of .rkg ghosts, or the ghost files themselves")
    ap.add_argument("--effort", choices=list(EFFORT), default="normal",
                    help="how wide to search: quick (a fast first look), normal, or deep (several times longer)")
    ap.add_argument("--no-grafts", action="store_true",
                    help="do not splice one ghost's inputs into another's run; only vary each ghost on its own")
    ap.add_argument("--verbose", action="store_true", help="also print the search's own numbers for every step")
    ap.add_argument("--ghosts", help="a folder of .rkg ghosts (the same as naming it without --ghosts)")
    ap.add_argument("--ghost-files", nargs="+", help="use exactly these ghost files, in this order")
    ap.add_argument("--graft-ghost-files", nargs="+", default=[],
                    help="ghosts used ONLY as graft sources (they need not finish, e.g. a community WIP): never seeded "
                         "as protected lines and not checked against a recorded time")
    ap.add_argument("--foreign-ghosts", action="store_true",
                    help="the ghosts were recorded with ANOTHER character/vehicle: graft sources only, aligned by "
                         "their own paths; needs --character and --vehicle for the combo to search with")
    ap.add_argument("--protect-partial", action="store_true",
                    help="also seed the --graft-ghost-files ghosts as protected lines")
    ap.add_argument("--out", metavar="FILE", help="where to save the result (default: runs/<course>_<time>.rkg)")
    ap.add_argument("--top-ghosts", type=int, metavar="N", help="how many of a folder's fastest ghosts to use (default: set by --effort)")
    ap.add_argument("--ghost-offset", type=int, default=0, help="skip this many of the folder's fastest ghosts")
    ap.add_argument("--beam", type=int, help="states kept per step (default: set by --effort)")
    ap.add_argument("--beam-backend",choices=("auto","python","native"),
                    default=os.environ.get("KINOKO_BEAM_BACKEND","auto"),
                    help="candidate generation and selection implementation")
    ap.add_argument("--dedup", choices=("legacy", "diverse"), default="diverse",
                    help="allow a second physically distinct state in up to 1/8 of beam slots")
    ap.add_argument("--seg", type=int, default=20)
    ap.add_argument("--max-per-parent", type=int, default=8)
    ap.add_argument("--mutations", type=int, default=4, help="mutated ghost children per ghost-lineage node")
    ap.add_argument("--lookahead", type=int, default=30)
    ap.add_argument("--mushroom-bonus", type=float, default=0.02)
    ap.add_argument("--grafts", action="store_true", help="accepted for old command lines: grafts are on by default")
    ap.add_argument("--hold-children", action="store_true")
    ap.add_argument("--graft-window", type=int, default=40)
    ap.add_argument("--graft-shifts", type=int, nargs="+", default=[-1, 0, 1])
    ap.add_argument("--graft-mutations", type=int, default=2)
    ap.add_argument("--fall-penalty", type=float, default=1.0)
    ap.add_argument("--smt-children", action="store_true",
                    help="a drifting node also tries holding the drift while steering into it for 6/12/24/40 frames")
    ap.add_argument("--reverse-children", action="store_true",
                    help="nodes slower than --stuck-speed also try reversing out (brake 10 frames, then drive)")
    ap.add_argument("--stuck-speed", type=float, default=20.0)
    ap.add_argument("--stuck-penalty", type=float, default=0.0,
                    help="completion subtracted per frame a child spends below --stuck-speed (segment + lookahead)")
    ap.add_argument("--state-align", action="store_true",
                    help="graft alignment also matches speed, heading, mini-turbo charge and drift state")
    ap.add_argument("--line-weight", type=float, default=0.0,
                    help="completion subtracted per unit of distance from the nearest point of any ghost's path "
                         "(beyond --line-tolerance)")
    ap.add_argument("--line-tolerance", type=float, default=300.0)
    ap.add_argument("--max-line-dist", type=float, default=0.0,
                    help="HARD limit: a child farther than this (x/z units) from every reference path is dropped; 0 = off")
    ap.add_argument("--max-line-dy", type=float, default=400.0,
                    help="with --max-line-dist: also drop a child whose height differs from the nearest reference point by more")
    ap.add_argument("--line-ref-files", nargs="*", default=None,
                    help="which --graft-ghost-files paths count as the reference line (by file name; default all)")
    ap.add_argument("--match-weight", type=float, default=0.0,
                    help="completion subtracted per unit of normalised state distance from the nearest reference-ghost "
                         "frame at the same completion")
    ap.add_argument("--mt-weight", type=float, default=0.0,
                    help="completion added for a fully charged mini-turbo while drifting (scaled by mtCharge/270)")
    ap.add_argument("--smt-weight", type=float, default=0.0,
                    help="completion added for total drift charge (mini-turbo then super mini-turbo) while drifting")
    ap.add_argument("--mushrooms-total", type=int, default=0,
                    help="mushrooms the run starts with; with it only one mushroom may be used per lap")
    ap.add_argument("--wall-invalid", action="store_true",
                    help="a child that touches a wall at any frame of its segment or lookahead is dropped")
    ap.add_argument("--wall-probe-weight", type=float, default=0.0,
                    help="value added (0..weight) for being close to a visible driver wall at the end of a child's rollout")
    ap.add_argument("--wall-probe-cap", type=float, default=120.0, help="extra hitbox radius (units) at which the reward is 0")
    ap.add_argument("--air-fall-frames", type=int, default=0,
                    help="treat a child as fallen after this many consecutive airborne, descending frames (0 = off)")
    ap.add_argument("--pareto", action="store_true",
                    help="beam selection by Pareto dominance over (value, drift charge, mushrooms held)")
    ap.add_argument("--pareto-value-quant", type=float, default=2e-4)
    ap.add_argument("--pareto-charge-quant", type=float, default=15.0)
    ap.add_argument("--dump-step", type=int, nargs="*", default=[],
                    help="at these steps, write the best node's inputs to <out>.step<N>.rkg")
    ap.add_argument("--save-top", type=int, default=0, help="also write this many distinct finished runs to --top-dir")
    ap.add_argument("--top-dir")
    ap.add_argument("--policy", help="EXPERIMENTAL driving policy (.npz): adds policy children, and the lookahead becomes a greedy "
                                     "policy rollout instead of following the ghost")
    ap.add_argument("--sampled", type=int, default=8, help="sampled-policy children per node")
    ap.add_argument("--temps", type=float, nargs="+", default=[0.8, 1.3])
    ap.add_argument("--forced", type=float, nargs="*", default=[-1.0, 1.0, 0.0, -3 / 7, 3 / 7])
    ap.add_argument("--stop-completion", type=float, default=0.0,
                    help="treat reaching this race completion as the finish (the arrival frame is the time)")
    ap.add_argument("--gate-pos", type=float, nargs=2, metavar=("X", "Z"),
                    help="with --stop-completion: the arrival is crossing the plane through this point")
    ap.add_argument("--gate-dir", type=float, nargs=2, metavar=("TX", "TZ"), default=(0.0, 1.0))
    ap.add_argument("--gate-lateral", type=float, default=80.0)
    ap.add_argument("--gate-lateral-min", type=float, default=None, help="signed lower bound (left positive); default -gate-lateral")
    ap.add_argument("--gate-lateral-max", type=float, default=None, help="signed upper bound (left positive); default gate-lateral")
    ap.add_argument("--gate-heading-cos", type=float, default=-2.0,
                    help="the kart's forward axis must be within this cosine of --gate-dir at the arrival")
    ap.add_argument("--gate-drift-state", type=int, default=-1, help="drift state must be at least this at the arrival")
    ap.add_argument("--gate-mushrooms-min", type=int, default=-1, help="mushrooms held must be at least this at the arrival")
    ap.add_argument("--gate-smt-min", type=float, default=0.0, help="super mini-turbo charge at least this at the arrival")
    ap.add_argument("--gate-mt-bonus", type=float, default=0.0,
                    help="ms credited per unit of charge (mini-turbo + super mini-turbo) held at the arrival")
    ap.add_argument("--save-front", help="folder: write every non-dominated finisher (frame, charge, mushrooms) as an .rkg")
    ap.add_argument("--search-ref", help="only search where this ghost (its .rkg name) was drifting; everywhere else the "
                                         "beam follows its ghosts or the reference")
    ap.add_argument("--search-windows", type=int, nargs="*", default=[], help="explicit extra windows: START END START END ... (frames)")
    ap.add_argument("--window-pad-before", type=int, default=14)
    ap.add_argument("--window-pad-after", type=int, default=3)
    ap.add_argument("--start-rkg", metavar="FILE", help="start from an existing run instead of the start line (with --start-frame)")
    ap.add_argument("--start-frame", type=int, metavar="N", help="the frame of --start-rkg to start from")
    ap.add_argument("--protect-ghosts", action="store_true")
    ap.add_argument("--work", type=int, help="most children per step (default: as many as the options can make)")
    ap.add_argument("--workers", type=int, metavar="N", help="worker processes (default: one per processor core)")
    ap.add_argument("--max-steps", type=int, default=100000)
    ap.add_argument("--max-frames", type=int, default=None)
    ap.add_argument("--seed", type=int, default=0, metavar="N", help="the same options and seed always give the same result")
    ap.add_argument("--log-every", type=int, default=10)
    ap.add_argument("--no-check", action="store_true", help="skip the replay of the result from frame 0 in a fresh worker")
    ap.add_argument("--course", type=int, help="Kinoko's course number (default: the first ghost's)")
    ap.add_argument("--character", type=int, help="Kinoko's character number (default: the first ghost's)")
    ap.add_argument("--vehicle", type=int, help="Kinoko's vehicle number (default: the first ghost's)")
    if "--help-all" not in (sys.argv if argv is None else argv):
        for act in ap._actions:
            if act.dest not in EVERYDAY:
                act.help = argparse.SUPPRESS
    driving.arguments(ap)
    args = ap.parse_args(argv)
    for key, value in EFFORT[args.effort].items():
        if getattr(args, key) is None:
            setattr(args, key, value)
    args.grafts = not args.no_grafts
    args.workers = args.workers or default_workers()
    if args.start_rkg and args.start_frame is None:
        sys.exit("--start-rkg needs --start-frame")
    if args.ghosts:
        args.inputs.append(args.ghosts)
    if not (args.inputs or args.ghost_files):
        sys.exit(f"Give a folder of ghosts to start from, for example:  {SEARCH_CMD} my_ghosts\n"
                 f"({SEARCH_CMD} --help shows the options)")
    if args.save_top and not args.top_dir:
        sys.exit("--save-top needs --top-dir")

    def partial(f):
        fr = decode_rkg(f)[3]
        end = real_input_end(fr)
        return dict(name=os.path.basename(f), frames=list(fr[:end]), time_ms=0, partial=True, real_end=end, path=f)

    def finished(f):
        return dict(name=os.path.basename(f), frames=decode_rkg(f)[3], time_ms=parse_rkg(open(f, "rb").read())["timeMs"],
                    path=f)

    if args.ghost_files and args.foreign_ghosts:
        ghosts = [partial(f) for f in args.ghost_files]
    elif args.ghost_files:
        ghosts = [finished(f) for f in args.ghost_files]
    else:
        paths, folder = find_ghosts(args.inputs)
        if not paths:
            sys.exit(f"no .rkg files in {', '.join(args.inputs)}")
        heads = {f: parse_rkg(open(f, "rb").read()) for f in paths}
        sets = Counter((h["course"], h["character"], h["vehicle"]) for h in heads.values())
        want = tuple(getattr(args, k) for k in ("course", "character", "vehicle"))
        if all(v is not None for v in want):
            paths = [f for f in paths if (heads[f]["course"], heads[f]["character"], heads[f]["vehicle"]) == want]
        elif len(sets) > 1:
            sys.exit("These ghosts are not all of one course, character and vehicle:\n" + "\n".join(
                f"  {n} x {name_of(COURSES, c)}, {name_of(CHARACTERS, ch)}, {name_of(VEHICLES, v)}"
                for (c, ch, v), n in sets.most_common()) + "\nPut the ghosts of one set in a folder of their own.")
        paths.sort(key=lambda f: heads[f]["timeMs"])   # fastest first (a stable sort: ties stay in name order)
        if folder:
            paths = paths[args.ghost_offset:args.ghost_offset + args.top_ghosts]
        ghosts = [finished(f) for f in paths]
    for f in args.graft_ghost_files:
        ghosts.append(partial(f))
    if args.start_rkg or args.foreign_ghosts or args.graft_ghost_files:
        args.grafts = True   # these only work through grafts
    if not ghosts:
        sys.exit("no ghosts of that course, character and vehicle were found")
    args.top_ghosts = len(ghosts)
    G = len(ghosts)
    longest = max(len(g["frames"]) for g in ghosts)

    # the race to search: the first ghost's course and combo unless given
    heads = [parse_rkg(open(g["path"], "rb").read()) for g in ghosts]
    if args.foreign_ghosts and (args.character is None or args.vehicle is None):
        sys.exit("--foreign-ghosts needs --character and --vehicle (the combo to search with)")
    for key in ("course", "character", "vehicle"):
        if getattr(args, key) is None:
            setattr(args, key, heads[0][key])
    for g, h in zip(ghosts, heads):
        own = (h["course"], h["character"], h["vehicle"])
        if not g.get("partial") and own != (args.course, args.character, args.vehicle):
            sys.exit(f"{g['name']} is course/character/vehicle {own}, but the search is "
                     f"{(args.course, args.character, args.vehicle)}: use ghosts of one course and combo")

    args.laps = heads[0]["laps"] or 3
    if args.work is None:   # the most children a step can have with these options
        graft = (len(args.graft_shifts) + args.graft_mutations + 5 * args.hold_children + 8 * args.smt_children) * args.grafts
        extra = 3 * args.reverse_children + ((1 + args.sampled + len(args.forced)) if args.policy else 0)
        per_node = max(1 + args.mutations + (G - 1) * graft, G * graft) + extra
        args.work = per_node * (args.beam + G + 4) + (8 if args.physics else 0)

    gamefiles.ensure()   # asks where the game is, the first time
    print(f"{name_of(COURSES, args.course)}, {name_of(CHARACTERS, args.character)} on the "
          f"{name_of(VEHICLES, args.vehicle)}: {G} ghost{'s' if G != 1 else ''}, effort {args.effort}, "
          f"{args.workers} workers", flush=True)
    t0 = time.time()
    F = args.seg + args.lookahead
    try:
        lease = search_engine(args.course, args.character, args.vehicle, workers=args.workers,
                        slots=2*(args.beam+args.top_ghosts+4),reusable=not args.policy,
                        frames_cap=max(args.work * F, G * (longest + 1), (G + 1) * (args.start_frame or GO_FRAME)) + 1024,
                        jobs_cap=max(args.work, 64))
    except RuntimeError as e:
        sys.exit(f"Cannot start: {e}\n({CHECK_CMD} tells you what is missing)")
    with lease as eng:
        if args.policy:
            eng.load_policy(load_policy(args.policy))
        S = Search(args, eng)
        return run(args, S, eng, ghosts, t0)


def run(args, S, eng, ghosts, t0):
    G = len(ghosts)
    longest = max(len(g["frames"]) for g in ghosts)

    def vprint(*a):   # the search's own numbers: only with --verbose
        if args.verbose:
            print(*a, flush=True)

    vprint(f"CPU engine ready: {eng.workers} workers ({time.time() - t0:.1f}s)")

    # --- every ghost must replay to its recorded time; their paths are the graft references ----------------------
    start_row = S.run_fixed(np.full(1, -1, np.int32), np.zeros((1, 0, 4), np.int32), every_frame=False)[0]
    S.smt_src = next((i for i, g_ in enumerate(ghosts) if not g_.get("partial")), 0)  # first finished ghost
    if args.foreign_ghosts:
        S.tracks = []
        for g in ghosts:   # each replayed from frame 0 by a worker of its own, set up with the ghost's own combo
            h = parse_rkg(open(g["path"], "rb").read())
            graw = raw_block(g["frames"])
            with CpuEngine(h["course"], h["character"], h["vehicle"], workers=1, frames_cap=len(graw) + 16,
                           jobs_cap=4) as own:
                own.inputs[:len(graw)] = graw
                j = own.jobs(1)
                j["parent"], j["dest"], j["frames"] = -1, -1, len(graw)
                own.run(1)
                arr = own.rows[:len(graw)][:, TRACK_COLS].copy()
            S.tracks.append(np.vstack([arr[:1], arr]))
        rows = None
        print(f"foreign ghosts: {len(ghosts)} replayed with their own combos for alignment; "
              f"inputs are applied to course/character/vehicle {args.course}/{args.character}/{args.vehicle}", flush=True)
    else:
        gr = np.stack([raw_block(g["frames"] + [NEUTRAL] * (longest - len(g["frames"]))) for g in ghosts])
        rows = S.run_fixed(np.full(G, -1, np.int32), gr)
        S.tracks = [np.vstack([start_row[TRACK_COLS][None], rows[i, :len(g["frames"]), :][:, TRACK_COLS]])
                    for i, g in enumerate(ghosts)]
    for i, g in enumerate(ghosts):
        if g.get("partial"):
            print(f"  ghost {i}: {g['name']} used for grafts only (real inputs to frame {g['real_end']})", flush=True)
            continue
        fin = rows[i, :, STAGE] >= 4
        got = int(rows[i, fin.argmax(), TIMER]) if fin.any() else None
        ok = got is not None and abs(got - g["time_ms"]) <= 1
        print(f"  {clock(g['time_ms'])}  {g['name']}" + ("" if ok else "  DOES NOT REPLAY CORRECTLY"), flush=True)
        vprint(f"  ghost {i}: header {g['time_ms'] / 1000:.3f}s, CPU replay {got / 1000 if got else float('nan'):.3f}s")
        if not ok:
            sys.exit(f"{g['name']} should finish in {clock(g['time_ms'])} but "
                     + (f"finished in {clock(got)}" if got else "did not finish") + " here.\n"
                     "Kinoko does not reproduce this ghost, so it cannot be searched from. Leave it out and try again.")
    # padded copies of the ghosts' inputs, so that a child's frames are one array lookup: ACCEL before the start and
    # past the end (what ghost_slice gives), NEUTRAL past the end for a ghost-lineage child following its own ghost
    S.gpad = args.seg + args.lookahead + args.graft_window + 8
    T = S.gpad + args.seg + args.lookahead + longest + 1200
    S.GA = np.repeat(raw_block([ACCEL])[None], G, axis=0).repeat(T, axis=1)
    S.GN = np.repeat(raw_block([NEUTRAL])[None], G, axis=0).repeat(T, axis=1)
    S.gsx = []
    for i, g in enumerate(ghosts):
        n = len(g["frames"])
        S.GA[i, S.gpad:S.gpad + n] = S.GN[i, S.gpad:S.gpad + n] = raw_block(g["frames"])
        S.GN[i, :S.gpad] = S.GA[i, :S.gpad]
        S.gsx.append([0.0] * S.gpad + [float(f[2]) for f in g["frames"]] + [0.0] * (T - S.gpad - n))
    S.reached_max = [np.maximum.accumulate(t[:, 2]) for t in S.tracks]
    if args.search_ref or args.search_windows:
        n_fr = longest + 2
        win = np.zeros(n_fr + 400, bool)
        if args.search_ref:
            hit = [i for i, g in enumerate(ghosts) if g["name"] == os.path.basename(args.search_ref)]
            if not hit:
                sys.exit(f"--search-ref {args.search_ref}: not among the ghosts ({[g['name'] for g in ghosts]})")
            S.ref_gi = hit[0]
            for i in np.nonzero(S.tracks[hit[0]][:, 8] != 0)[0]:   # the reference's drift frames, padded
                win[max(0, i - args.window_pad_before):i + args.window_pad_after + 1] = True
        for lo, hi in zip(args.search_windows[0::2], args.search_windows[1::2]):
            win[lo:hi + 1] = True
        S.windows = win
        runs = np.nonzero(np.diff(np.concatenate([[0], win.astype(int), [0]])))[0].reshape(-1, 2)
        print("search windows (frames): " + ", ".join(f"{a_}-{b_ - 1}" for a_, b_ in runs) +
              f"  ({int(win.sum())} frames of {n_fr})", flush=True)
    if args.match_weight > 0:  # every frame of every ghost from GO on: (x, z, completion, speed, fwd x, fwd z, mt, drift)
        refs = []
        for t in S.tracks:
            t = t[GO_FRAME:]
            fx, fz = fwd(t[:, 4], t[:, 5], t[:, 6], t[:, 7])
            refs.append(np.stack([t[:, 0], t[:, 1], t[:, 2], t[:, 3], fx, fz, t[:, 9] / MT_FULL, t[:, 8]], axis=1))
        S.ref = np.concatenate(refs).astype(np.float32)
        S.ref = S.ref[np.argsort(S.ref[:, 2], kind="stable")]   # by completion (see match_dist)
        print(f"state reference: {len(S.ref):,} ghost frames; penalty {args.match_weight:g} per unit", flush=True)
    if args.line_weight > 0 or args.max_line_dist > 0:  # every 2nd frame of every ghost from GO on
        ref_names = None if args.line_ref_files is None else {os.path.basename(x) for x in args.line_ref_files}
        ref_idx = [i for i, g_ in enumerate(ghosts) if ref_names is None or not g_.get("partial") or g_["name"] in ref_names]
        S.line = np.concatenate([S.tracks[i][GO_FRAME::2, :2] for i in ref_idx]).astype(np.float32)
        S.line_y = np.concatenate([S.tracks[i][GO_FRAME::2, 10] for i in ref_idx]).astype(np.float32)
        try:
            from scipy.spatial import cKDTree
        except ImportError:
            sys.exit("the racing-line options need scipy, which " + ("is not in the packed download: run the search "
                     "from the source code instead" if FROZEN else "is not installed: python -m pip install scipy"))
        S.line_tree = cKDTree(S.line.astype(np.float64))
        print(f"racing line: {len(S.line):,} points from {len(S.tracks)} ghosts; penalty {args.line_weight:g} per unit "
              f"beyond {args.line_tolerance:g}", flush=True)
    if args.beam_backend != "python":
        import native_beam
        S.native = native_beam.prepare(S, ghosts)
    vprint("  Beam backend " + ("native" if S.native else "python"))
    eng.make_slots(2 * S.pcap)
    vprint(f"a race writes {eng.page_count * 4} KiB of the {eng.used / 1024:.0f} KiB heap; "
           f"{eng.slots} snapshot slots of {eng.slot_pages * 4} KiB")

    # --- seeds ---------------------------------------------------------------------------------------------------
    if args.start_rkg:
        f0 = args.start_frame
        if decode_rkg(args.start_rkg)[:3] != (args.course, args.character, args.vehicle):
            sys.exit(f"--start-rkg is {decode_rkg(args.start_rkg)[:3]}, not --course/--character/--vehicle")
        start = list(decode_rkg(args.start_rkg)[3][:f0])
        start += [NEUTRAL] * (f0 - len(start))
        seeds = [(None, start)] + ([(g, ghosts[g]["frames"][:f0]) for g in range(G)
                                    if not ghosts[g].get("partial") or args.protect_partial]
                                   if (args.protect_ghosts or args.protect_partial) else [])
    else:
        f0 = GO_FRAME
        start_frame = find_best_start_boost_frame()[0]
        scripted = [(1 if f >= start_frame else 0, 0, 0.0, 0.0) for f in range(GO_FRAME)]
        seeds = [(None, scripted)] + [(g, ghosts[g]["frames"][:GO_FRAME]) for g in range(G)
                                      if not ghosts[g].get("partial") or args.protect_partial]
    area = 0
    slots = np.arange(S.areas[area], S.areas[area] + len(seeds), dtype=np.int32)
    seed_info = S.run_fixed(np.full(len(seeds), -1, np.int32), raw_block([list(s[1]) for s in seeds]), dests=slots,
                            every_frame=False)
    nodes = [Node(int(slots[k]), f0, None, None, list(inp), lin, None, info=seed_info[k])
             for k, (lin, inp) in enumerate(seeds)]
    vprint(f"seeded {len(nodes)} nodes at frame {f0}; ghosts: " + ", ".join(f"{g['time_ms'] / 1000:.3f}s" for g in ghosts))
    print("Searching...", flush=True)
    goal = args.stop_completion or 1.0 + args.laps   # race completion at the end of the search
    out_stem = os.path.splitext(args.out)[0] if args.out else os.path.join("runs", slug(name_of(COURSES, args.course)))

    max_frames = args.max_frames or longest + 1200
    best = None
    finishes = []
    step = 0
    t_search = time.time()
    eng.frames_run = 0
    eng.engine_seconds = 0.0
    children_total = 0
    while nodes and step < args.max_steps:
        step += 1
        frame = nodes[0].frame
        ex = S.expand(nodes, ghosts, frame, args.seg)
        children_total += len(ex["specs"])
        for c in np.nonzero(ex["done"] > 0)[0]:
            pi, label = ex["specs"][c]
            d = int(ex["done"][c])
            t_ms = int(ex["ms"][c])
            exact = t_ms if args.stop_completion else float(ex["exact"][c])
            p = nodes[pi]
            finishes.append((t_ms, label, p.lineage if label == "ghost" else None, p, ex["chosen"][c][:d].copy(),
                             frame + d, float(ex["arr_charge"][c]), int(ex["arr_mush"][c]), exact))
            if best is None or (t_ms,exact) < (best[0],best_exact):
                best_exact = exact
                # (time, parent node, the frames of the last segment up to the finish, label, input count)
                best = (t_ms, p, ex["chosen"][c][:d].copy(), label, frame + d)
                if not args.stop_completion:
                    print(f"  found a finish: {clock(t_ms)}", flush=True)
                vprint(f"  step {step} frame {frame + d}: FINISH {t_ms / 1000:.3f}s via {label}")
        chosen = S.select(nodes, ex)
        if not chosen:
            break
        area ^= 1
        nodes = S.materialize(nodes, ex, chosen, frame, args.seg, area)
        top = max(nodes, key=lambda n: n.value)
        if step in args.dump_step:
            path = f"{out_stem}.step{step}.rkg"
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            open(path, "wb").write(encode_rkg(args.course, args.character, args.vehicle, top.inputs(), 0))
            print(f"  dumped the best node at frame {top.frame} ({' '.join(top.kinds()[-5:])}) to {path}", flush=True)
        if nodes and nodes[0].frame >= max_frames:
            print(f"stopping: frame {nodes[0].frame} reached --max-frames {max_frames} without a finish", flush=True)
            break
        if step % args.log_every == 0 or step == 1:
            lead = ", ".join(f"{k}:{v}" for k, v in Counter(n.kind for n in nodes).items())
            el = time.time() - t_search
            done = min(max((float(top.info[CI]) - 1.0) / max(goal - 1.0, 1e-9), 0.0), 1.0)
            print(f"  {done:4.0%}  lap {min(int(top.info[CI]), args.laps)} of {args.laps}  {el:.0f}s", flush=True)
            vprint(f"step {step:3d} frame {top.frame}  best completion {top.info[CI]:.4f} speed {top.info[SI]:.1f} "
                  f"mush {int(top.info[MI])}  beam {len(nodes)} [{lead}]  {len(ex['specs'])} children/step  "
                  f"{el:.0f}s ({children_total * (args.seg + args.lookahead) / max(el, 1e-9):,.0f} race-frames/s)")
        if best is not None and nodes[0].frame >= best[4]:
            break

    el = time.time() - t_search
    vprint(f"\nsearch: {step} steps, {children_total:,} children, {el:.1f}s = "
           f"{children_total * (args.seg + args.lookahead) / max(el, 1e-9):,.0f} race-frames/s overall")
    vprint(f"  engine: {eng.frames_run:,} frames in {eng.engine_seconds:.1f}s = "
           f"{eng.frames_run / max(eng.engine_seconds, 1e-9):,.0f} frames/s on {eng.workers} workers; "
           f"{eng.loads:,} snapshot loads of {eng.pages_copied / max(eng.loads, 1):.0f} pages")
    vprint(f"  Python: building children {S.t_build:.1f}s, scoring {S.t_score:.1f}s, "
           f"rest {el - eng.engine_seconds - S.t_build - S.t_score:.1f}s")
    if finishes:
        finishes.sort(key=lambda f: (f[0],f[8]))
        vprint("fastest finishes (ms, last segment origin, protected-ghost id):")
        for f in finishes[:8]:
            vprint(f"   {f[0]}  {f[1]}  ghost={f[2]}")
        vprint(f"   ... {len(finishes)} finishes total")
        # the trade-off front of the finishers: earliest frame, most charge, most mushrooms
        seen_f, front = set(), []
        for f in sorted(finishes, key=lambda f: (f[5], -f[6], -f[7])):
            key = (f[5], int(f[6]), f[7])
            if key in seen_f:
                continue
            if any(g[5] <= f[5] and g[6] >= f[6] and g[7] >= f[7] and (g[5], g[6], g[7]) != (f[5], f[6], f[7]) for g in front):
                continue
            seen_f.add(key)
            front.append(f)
        vprint("finisher front (arrival frame, charge, mushrooms held):")
        for i, f in enumerate(front[:12]):
            vprint(f"   frame {f[5]}  charge {f[6]:.0f}  mushrooms {f[7]}  via {f[1]}")
            if args.save_front:
                os.makedirs(args.save_front, exist_ok=True)
                open(os.path.join(args.save_front, f"front_{i:02d}_f{f[5]}_c{int(f[6])}_m{f[7]}.rkg"), "wb").write(
                    encode_rkg(args.course, args.character, args.vehicle, f[3].inputs() + tuples(f[4]), 0))
    if best is None:
        print("\nNo run reached the " + ("target" if args.stop_completion else "finish line") + ". Nothing was saved.")
        return 1
    t_ms, parent, last, label, end_frame = best
    inputs = parent.inputs() + tuples(last)
    kinds = parent.kinds() + [label]
    vprint("segments of the winning run by origin: " + ", ".join(f"{k}:{v}" for k, v in Counter(kinds).items()))
    out = args.out or (f"{out_stem}_section_f{end_frame}.rkg" if args.stop_completion else
                       f"{out_stem}_{clock(t_ms).replace(':', '-').replace('.', '-')}.rkg")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "wb").write(encode_rkg(args.course, args.character, args.vehicle, inputs, 0 if args.stop_completion else t_ms))
    took = f"(search {el:.0f}s, {time.time() - t0:.0f}s in all)"
    if args.stop_completion:
        print(f"\nReached the target at frame {end_frame}. {took}")
    else:
        times = [g["time_ms"] for g in ghosts if not g.get("partial")]
        gain = (min(times) - t_ms) if times else None
        if gain is None:
            print(f"\nFound {clock(t_ms)}. {took}")
        elif gain > 0:
            print(f"\nFound {clock(t_ms)}: {gain / 1000:.3f}s faster than your best ghost ({clock(min(times))}). {took}")
        elif gain == 0:
            print(f"\nFound {clock(t_ms)}: same displayed time as your best ghost. Crossing {best_exact:.9f} ms. {took}\n"
                  f"Try --effort deep, or add more ghosts that take different lines.")
        else:
            print(f"\nFound {clock(t_ms)}: {-gain / 1000:.3f}s slower than your best ghost ({clock(min(times))}). {took}")
    print(f"Saved to {out}")
    if args.save_top:
        os.makedirs(args.top_dir, exist_ok=True)
        seen, written = set(), 0
        for f in finishes:
            inp = f[3].inputs() + tuples(f[4])
            key = hash(tuple(inp))
            if key in seen:
                continue
            seen.add(key)
            open(os.path.join(args.top_dir, f"run-{f[0]:06d}-{written:02d}.rkg"), "wb").write(
                encode_rkg(args.course, args.character, args.vehicle, inp, f[0]))
            written += 1
            if written >= args.save_top:
                break
        print(f"saved {written} distinct finished runs to {args.top_dir}")
    if args.stop_completion:
        return 0
    if args.no_check:
        return 0

    # check: the written file read back and replayed from frame 0, uncut, by a fresh worker that has no snapshots
    raw = raw_block(decode_rkg(out)[3])
    with CpuEngine(args.course, args.character, args.vehicle, workers=1, frames_cap=len(raw) + 16, jobs_cap=4) as fresh:
        fresh.inputs[:len(raw)] = raw
        j = fresh.jobs(1)
        j["parent"], j["dest"], j["frames"] = -1, -1, len(raw)
        fresh.run(1)
        rows = fresh.rows[:len(raw)]
        fin = rows[:, STAGE] >= 4
        got = int(rows[fin.argmax(), TIMER]) if fin.any() else None
        ok = got == t_ms and float(rows[fin.argmax(),19]) == best_exact
    if ok:
        print(f"Checked: the saved ghost replays to {clock(t_ms)} from the start line.\n"
              f"Verified on kinoko.")
    else:
        print(f"PROBLEM: replayed from the start line, the saved ghost "
              + (f"finishes in {clock(got)}" if got is not None else "does not finish") + f", not {clock(t_ms)}.\n"
              f"Do not trust this result. Run  {CHECK_CMD}  on your ghosts and please report it.")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
