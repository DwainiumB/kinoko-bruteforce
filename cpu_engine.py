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

from contextlib import contextmanager
from contextvars import ContextVar
import mmap
import os
import struct
import subprocess
import sys
import time
import uuid

import numpy as np

from gamefiles import FROZEN, GAME_CMD, HERE, game_root
from rkg import legal

KSW = os.path.join(HERE, "worker", "ksw.exe")
# how the user starts the search and the check, for messages
SEARCH_CMD = "teresa-search" if FROZEN else "python cpu_beam.py"
CHECK_CMD = "teresa-search check" if FROZEN else "python check.py"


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
        "flags", "completion", "mushrooms", "smtCharge", "raceFrame", "wallDistance", "exactMs"]
SNAP_BYTES = 1024
PAGE = 4096
JOB_DTYPE = np.dtype([("parent", "<i4"), ("dest", "<i4"), ("frames", "<i4"), ("in_ofs", "<i4"), ("row_ofs", "<i4"),
                      ("row_mode", "<i4"),
                      # the driving policy (see ksw.cc struct Job); all zero = play the given inputs
                      ("seg", "<i4"), ("seg_policy", "<i4"), ("la_policy", "<i4"), ("hold", "<i4"), ("temp", "<f4"),
                      ("stick", "<f4"), ("seed", "<u4"),
                      ("probe", "<i4")])   # 1 = wall distances, 2 = checkpoint event and time in columns 18, 19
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
        try:
            for _ in range(self.workers):
                self.procs.append(subprocess.Popen([binary, str(course), str(character), str(vehicle), self.prefix],
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=root, env=env,
                                                   text=True, bufsize=1,
                                                   creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP
                                                       if getattr(self.budget, "isolate_workers", False) else 0)))
            try:
                ready = [self._reply(p, "ready") for p in self.procs]
            except RuntimeError:
                raise RuntimeError("a worker stopped while loading the race (its own message, if any, is above). "
                                   f"Usually a file is missing from {os.path.join(root, 'Race')}.") from None
            if len({tuple(r) for r in ready}) != 1:
                raise RuntimeError(f"workers do not start in the same state (snapshots cannot be shared): {sorted(set(map(tuple, ready)))}")
            f = dict(zip(ready[0][0::2], ready[0][1::2]))
            if f.get('checkpoints') != '1':
                raise RuntimeError('Rebuild worker/ksw.exe for checkpoint scoring')
            if f.get('exact') != '1':
                raise RuntimeError('Rebuild worker/ksw.exe for exact finish scoring')
            from driving import Vehicle
            if 'driftType' not in f:
                raise RuntimeError('Rebuild worker/ksw.exe for vehicle statistics')
            self.vehicle_stats = Vehicle(int(f['driftType']),float(f['baseSpeed']),int(f['mtDuration']))
            self.finish_line = np.array([f[k] for k in ('lx','lz','rx','rz')],np.float32).reshape(2,2)
            self.used = int(f["used"])
            if int(f["row"]) != ROW or int(f["snap"]) > SNAP_BYTES:
                raise RuntimeError("ksw.exe does not match cpu_engine.py (row or snapshot layout): rebuild it")
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _reply(p, word):
        line = p.stdout.readline().split()
        if not line or line[0] != word:
            raise RuntimeError(f"worker said {line!r}, expected {word!r} (exit code {p.poll()})")
        return line[1:]

    def _all(self, cmd, word="ok", count=None):
        targets = self.procs if count is None or count >= self.workers else self.procs[:count]
        for p in targets:
            p.stdin.write(cmd + "\n")
            p.stdin.flush()
        return [self._reply(p, word) for p in targets]

    def checkpoint_lines(self):
        data=self._all('checkpoints','checkpoints',1)[0]
        return np.asarray(data,np.float32).reshape(-1,2,2)

    @property
    def page_count(self):
        """Heap pages (4 KiB) any race has written so far: the size of a snapshot."""
        return struct.unpack_from("<q", self._ctl, 32)[0]

    def make_slots(self, slots, headroom=3.0, extra=64):
        """Create `slots` snapshot slots, each with room for the pages seen so far times `headroom`, plus `extra`."""
        if self.slots:
            if slots > self.slots:
                raise ValueError("Search requested more snapshot slots than reserved")
            return
        slots = max(slots, getattr(self, 'reserved_slots', 0))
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

    budget = None  # Set only during a serial benchmark trial.

    def run(self, n, batch=None, *, balance=False):
        """Run jobs 0..n-1 on all workers."""
        if n == 0:
            return
        if self.budget is not None:
            self.budget.check()
        # Independent variable-length jobs keep explicit input, output and
        # snapshot offsets. Dispatch long ones first without changing result order.
        if balance and self.workers>1 and n>1:
            jobs=self._jobs[:n]
            lengths=jobs['frames']
            if lengths.min()!=lengths.max():
                jobs[:]=jobs[np.argsort(-lengths,kind='stable')]
        if batch is None:
            # Let the shared queue assign long or uneven work one job at a time.
            # Pair only short, uniform jobs when there are many per worker.
            batch=2 if (not balance and n>=4*self.workers and self._jobs['frames'][0]<64) else 1
        # Every search goes through here, so no illegal input is ever raced. encode_rkg applies the same rule, so a
        # saved ghost is what was raced.
        used = self._jobs[:n]
        legal(self.inputs[:int((used['in_ofs'] + used['frames']).max())])
        before = self.frames_run
        struct.pack_into("<qqq", self._ctl, 0, 0, n, batch)
        t = time.perf_counter()
        replies = self._all("go", count=(n+batch-1)//batch)
        self.engine_seconds += time.perf_counter() - t
        overflow = False
        for r in replies:
            self.frames_run += int(r[0])
            self.loads += int(r[1])
            self.pages_copied += int(r[2])
            overflow |= r[3] != "0"
        if self.budget is not None:
            self.budget.frames += self.frames_run - before
            self.budget.check()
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
                p.wait()
            for pipe in (p.stdin,p.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass  # Broken pipe after a worker exit.
        self.procs = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# One search pool and one independent, snapshot-free replay process per session.
_pool = ContextVar('search_pool',default=None)


_replays = ContextVar('verified_replays',default=None)


def replay_cache():
    return _replays.get()


@contextmanager
def search_session():
    if _pool.get() is not None:
        yield
        return
    state = {}
    token = _pool.set(state)
    cache_token = _replays.set({})
    try:
        yield
    finally:
        _replays.reset(cache_token)
        _pool.reset(token)
        for _, engine in state.values():
            engine.close()


@contextmanager
def _lease(state, role, engine):
    engine._leased = True
    try:
        yield engine
    except BaseException:
        # An interrupted command can leave unread replies in the worker pipes.
        state.pop(role, None)
        engine.close()
        raise
    finally:
        engine._leased = False


def _engine(role, combo, workers, slots, frames_cap, jobs_cap, reusable):
    state = _pool.get()
    workers = workers or default_workers()
    # Only the search pool may use experimental rail interpolation.
    binary=KSW
    if role=='search' and combo[0] in (7,11) and os.getenv('KINOKO_RAIL_CACHE')=='1':
        binary=os.path.join(HERE,'worker','ksw-rail.exe')
        if not os.path.isfile(binary):
            raise RuntimeError('Build worker/build_rail.py with a Kinoko checkout first')
    def fresh():
        return CpuEngine(*combo,workers=workers,frames_cap=frames_cap,jobs_cap=jobs_cap,binary=binary)
    if state is None or not reusable:
        return fresh()
    key = (*combo, workers, binary, game_root() or HERE, bool(getattr(CpuEngine.budget,'isolate_workers',False)))
    if role in state:
        previous, eng = state[role]
        if eng._leased:
            return fresh()
        capacity = eng.slots or eng.reserved_slots
        if (previous == key and eng.frames_cap >= frames_cap and eng.jobs_cap >= jobs_cap
                and capacity >= slots and len(eng.procs) == workers
                and all(p.poll() is None for p in eng.procs)):
            return _lease(state,role,eng)
        del state[role]
        eng.close()
    if role == 'search':
        frames_cap = max(600000,frames_cap)
        jobs_cap = max(40000,jobs_cap)
    else:
        frames_cap = max(16384,frames_cap)
    eng = fresh()
    eng.reserved_slots = max(64,slots) if role == 'search' else 0
    eng._leased = False
    state[role] = key,eng
    return _lease(state,role,eng)


def search_engine(course, character, vehicle, *, workers, slots, frames_cap=600000,
                  jobs_cap=40000, reusable=True):
    return _engine('search',(course,character,vehicle),workers,slots,frames_cap,jobs_cap,reusable)


def replay_engine(course, character, vehicle, frames_cap, *, reusable):
    # Only intermediate replays may share this worker. Every job uses parent -1.
    return _engine('replay',(course,character,vehicle),1,0,frames_cap,4,reusable)
