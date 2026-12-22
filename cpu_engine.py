"""Many Kinoko races on the CPU: one ksw.exe worker per core, sharing snapshots.

    eng = CpuEngine(course=8, character=22, vehicle=32, workers=16)
    ... run the ghosts once (jobs without a destination slot), so the engine learns which pages a race writes ...
    eng.make_slots(800)                      # snapshot slots, sized from the pages seen so far (with headroom)
    jobs = eng.jobs(n); fill jobs["parent"], ["dest"], ["frames"], ["in_ofs"], ["row_ofs"], ["row_mode"]
    eng.inputs[...] = raw inputs (frames, 4) int32: buttons, stickX bits, stickY bits, trick
    eng.run(n)                               # every worker takes jobs from the shared queue until it is empty
    eng.rows[row_ofs + f]                    # float64 (ROW,) per frame, columns in COLS

A job starts from a snapshot slot (or -1 = the race at frame 0), runs `frames` frames of inputs, writes a row after
every frame (row_mode 0) or only the last (row_mode 1), and can save the final state in a slot. Slots, inputs, jobs
and rows live in named shared memory, so any worker can continue any other worker's race.

A snapshot only holds the heap pages a race has ever written (see worker/ksw.cc): tens of KiB, not megabytes.

The game's files (the Race folder) are found by gamefiles.py. Windows only: see docs/HOW_IT_WORKS.md.
"""

import mmap
import os
import struct
import subprocess
import sys
import time
import uuid

import numpy as np

from gamefiles import FROZEN, GAME_CMD, HERE, game_root

KSW = os.path.join(HERE, "worker", "ksw.exe")
# how the user starts the search and the check, for messages
SEARCH_CMD = "kinoko-search" if FROZEN else "python cpu_beam.py"
CHECK_CMD = "kinoko-search check" if FROZEN else "python check.py"


def default_workers():
    """One worker per processor core. On processors with two threads per core, or with efficiency cores, this is
    fewer than the logical processor count, and measured faster than using all of them."""
    try:
        import ctypes
        size = ctypes.c_ulong(0)
        k32 = ctypes.windll.kernel32
        k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))   # 0 = one record per core
        buf = (ctypes.c_ubyte * size.value)()
        if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
            raise OSError
        cores, ofs = 0, 0
        while ofs < size.value:
            cores += 1
            ofs += struct.unpack_from("<I", buf, ofs + 4)[0]   # each record starts with its kind and its size
        return max(cores, 1)
    except Exception:
        return os.cpu_count() or 1


ROW = 20
COLS = ["stage", "timerMs", "px", "py", "pz", "qx", "qy", "qz", "qw", "speed", "driftState", "mtCharge", "hopStickX",
        "flags", "completion", "mushrooms", "smtCharge", "raceFrame"]
SNAP_BYTES = 1024
PAGE = 4096
JOB_DTYPE = np.dtype([("parent", "<i4"), ("dest", "<i4"), ("frames", "<i4"), ("in_ofs", "<i4"), ("row_ofs", "<i4"),
                      ("row_mode", "<i4"),
                      # the driving policy (see ksw.cc struct Job); all zero = play the given inputs
                      ("seg", "<i4"), ("seg_policy", "<i4"), ("la_policy", "<i4"), ("hold", "<i4"), ("temp", "<f4"),
                      ("stick", "<f4"), ("seed", "<u4"),
                      ("probe", "<i4")])   # 1 = wall distances of the final state in row columns 18, 19
CTL_BYTES = 64 + 2 * 4096   # ksw.cc struct Control


class CpuEngine:
    def __init__(self, course=8, character=22, vehicle=32, workers=None, frames_cap=600_000, jobs_cap=40_000,
                 binary=KSW, root=None):
        if sys.platform != "win32":
            raise RuntimeError("the worker uses Windows shared memory and write watch: Windows only for now")
        root = root or game_root() or HERE
        if not os.path.exists(binary):
            raise RuntimeError(f"{binary} is missing: download ksw.exe into the worker folder, or build it with  "
                               f"python worker/build.py")
        if not os.path.isdir(os.path.join(root, "Race")):
            raise RuntimeError(f"the game's files are not set up (no Race folder in {root}). Run:  {GAME_CMD} "
                               f"<your disc image or extracted game folder>")
        env = dict(os.environ, KINOKO_FILESYSTEM_ROOT=root)
        self.workers = workers or default_workers()
        self.frames_cap, self.jobs_cap = frames_cap, jobs_cap
        self.prefix = "ksw_" + uuid.uuid4().hex[:12]
        self._ctl = mmap.mmap(-1, CTL_BYTES + jobs_cap * JOB_DTYPE.itemsize, tagname=self.prefix + "_ctl")
        self._in = mmap.mmap(-1, frames_cap * 16, tagname=self.prefix + "_in")
        self._rows = mmap.mmap(-1, frames_cap * ROW * 8, tagname=self.prefix + "_rows")
        self._st = None
        self._jobs = np.frombuffer(self._ctl, JOB_DTYPE, jobs_cap, CTL_BYTES)
        self.inputs = np.frombuffer(self._in, np.int32).reshape(frames_cap, 4)   # also written by the policy
        self.rows = np.frombuffer(self._rows, np.float64).reshape(frames_cap, ROW)
        self.slots = 0
        self.slot_pages = 0
        self.frames_run = 0       # race frames simulated by run()
        self.engine_seconds = 0.0  # wall time spent inside run()
        self.loads = self.pages_copied = 0
        self.procs = []
        for _ in range(self.workers):
            self.procs.append(subprocess.Popen([binary, str(course), str(character), str(vehicle), self.prefix],
                                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=root, env=env,
                                               text=True, bufsize=1))
        try:
            ready = [self._reply(p, "ready") for p in self.procs]
        except RuntimeError:
            self.close()
            raise RuntimeError("a worker stopped while loading the race (its own message, if any, is above). "
                               f"Usually a file is missing from {os.path.join(root, 'Race')}.") from None
        if len({tuple(r) for r in ready}) != 1:
            self.close()
            raise RuntimeError(f"workers do not start in the same state (snapshots cannot be shared): {sorted(set(map(tuple, ready)))}")
        f = dict(zip(ready[0][0::2], ready[0][1::2]))
        self.used = int(f["used"])
        if int(f["row"]) != ROW or int(f["snap"]) > SNAP_BYTES:
            self.close()
            raise RuntimeError("ksw.exe does not match cpu_engine.py (row or snapshot layout): rebuild it")

    @staticmethod
    def _reply(p, word):
        line = p.stdout.readline().split()
        if not line or line[0] != word:
            raise RuntimeError(f"worker said {line!r}, expected {word!r} (exit code {p.poll()})")
        return line[1:]

    def _all(self, cmd, word="ok"):
        for p in self.procs:
            p.stdin.write(cmd + "\n")
            p.stdin.flush()
        return [self._reply(p, word) for p in self.procs]

    @property
    def page_count(self):
        """Heap pages (4 KiB) any race has written so far: the size of a snapshot."""
        return struct.unpack_from("<q", self._ctl, 32)[0]

    def make_slots(self, slots, headroom=3.0, extra=64):
        """Create `slots` snapshot slots, each with room for the pages seen so far times `headroom`, plus `extra`."""
        self.slot_pages = int(self.page_count * headroom) + extra
        self.slots = slots
        self.stride = SNAP_BYTES + self.slot_pages * PAGE
        self._st = mmap.mmap(-1, slots * self.stride, tagname=self.prefix + "_st")
        self._all(f"slots {self.slot_pages}")

    def jobs(self, n):
        """Job records 0..n-1, cleared (so the policy fields are off unless set)."""
        if n > self.jobs_cap:
            raise ValueError(f"{n} jobs do not fit (jobs_cap {self.jobs_cap})")
        j = self._jobs[:n]
        j[:] = 0
        return j

    def load_policy(self, pol):
        """Give every worker a driving policy (the arrays of rkg.load_policy): jobs can then let it choose inputs."""
        kx, ky, kt, kb = len(pol["stick_x_vals"]), len(pol["stick_y_vals"]), len(pol["trick_vals"]), len(pol["bit_ids"])
        head = np.zeros(24, np.int32)
        head[:7] = (len(pol["mean"]), pol["W0"].shape[1], pol["W2"].shape[1], kx, ky, kt, kb)
        head[8:8 + kb] = pol["bit_ids"]
        body = np.concatenate([np.asarray(pol[k], np.float32).ravel() for k in (
            "mean", "std", "stick_x_vals", "stick_y_vals", "trick_vals", "W0", "b0", "W1", "b1", "W2", "b2")])
        blob = head.tobytes() + body.tobytes()
        self._pol = mmap.mmap(-1, len(blob), tagname=self.prefix + "_pol")
        self._pol[:] = blob
        self._all("policy")

    def features(self, raw):
        """Debug: the policy's feature vector after running raw inputs (n, 4) from frame 0, from worker 0."""
        n = len(raw)
        self.inputs[:n] = raw
        p = self.procs[0]
        p.stdin.write(f"feat 0 {n}\n")
        p.stdin.flush()
        return np.array(self._reply(p, "feat"), np.float64)

    def run(self, n, batch=2):
        """Run jobs 0..n-1 on all workers."""
        if n == 0:
            return
        struct.pack_into("<qqq", self._ctl, 0, 0, n, batch)
        t = time.perf_counter()
        replies = self._all("go")
        self.engine_seconds += time.perf_counter() - t
        overflow = False
        for r in replies:
            self.frames_run += int(r[0])
            self.loads += int(r[1])
            self.pages_copied += int(r[2])
            overflow |= r[3] != "0"
        if overflow:
            raise RuntimeError(f"races now write {self.page_count} heap pages but a snapshot slot holds {self.slot_pages}: "
                               f"create the slots with more headroom")

    def close(self):
        for p in self.procs:
            try:
                p.stdin.write("quit\n")
                p.stdin.flush()
            except OSError:
                pass
        for p in self.procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
