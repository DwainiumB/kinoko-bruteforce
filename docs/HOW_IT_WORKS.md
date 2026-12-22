# How the Kinoko CPU brute-forcer works

This guide explains how the search works, for someone who has never seen the code.

## What it does

You give it a few finished ghosts (`.rkg` files) of the same course, character and vehicle. It returns a new `.rkg`
that is as fast as, or faster than, the best of them. It does this by simulating a very large number of short
pieces of race in [Kinoko](https://github.com/vabold/Kinoko), a re-implementation of Mario Kart Wii's physics,
and keeping the pieces that get furthest.

It does not invent a route. Every candidate is a ghost's inputs, a small change to a ghost's inputs, or another
ghost's inputs spliced in at the same place on the track. The search finds the best combination of those.

## The three parts

| Part | File | Job |
| --- | --- | --- |
| Worker | `worker/ksw.cc` (built into `ksw.exe`) | Runs one race. Loads a snapshot, plays some frames, reports the state, optionally saves a snapshot. |
| Engine | `cpu_engine.py` | Starts one worker per core, creates the shared memory, and hands out batches of jobs. |
| Search | `cpu_beam.py` | Decides which pieces of race to try, scores them, and keeps the best. |

```mermaid
flowchart LR
    S[cpu_beam.py<br/>search] -->|jobs + inputs| M[(shared memory)]
    M -->|state rows| S
    M <--> W1[ksw.exe]
    M <--> W2[ksw.exe]
    M <--> W3[ksw.exe ...]
    M --- SN[(snapshot slots)]
```

The search never talks to a worker about a single race. It fills in a table of jobs, says "go" to every worker, and
reads a table of results when they all answer.

## The worker

### One race per process

Kinoko keeps its whole game state in global objects, so one process can only hold one race. The tool therefore
runs many processes rather than many threads. Each one creates a race through Kinoko's `KHostSystem`
(`configure`, `init`, then `setInputs` and `calc` once per frame).

### Why a snapshot from one worker works in another

A snapshot contains raw pointers into the game heap. Those pointers are only valid in another process if the heap
sits at the same address there and was built the same way. The worker guarantees both:

- It allocates the 16 MiB game heap itself at a fixed address (`0x300000000000`) before Kinoko starts.
- Every worker is the same executable running the same deterministic start-up for the same course and combo.

After start-up each worker prints the size of the heap in use and a hash of its contents. The engine refuses to run
if the workers do not all print the same line.

### What a snapshot holds

Kinoko's own savestate (`Host::Context`) copies the whole used heap, which is several megabytes. That is
too slow and too large for a search that saves hundreds of states per step.

The worker uses a much smaller snapshot. Most of the heap is course data that never changes during a race. The heap
is allocated with Windows *write watch*, which lets the worker ask which 4 KiB pages have been written since it last
asked. Those pages are added to one shared, append-only list called the **page set**. A snapshot is:

- the contents of the pages in the page set, and
- a copy of the 30 or so global variables Kinoko keeps outside the heap (the `Snap` struct, which mirrors the list
  in Kinoko's `Host::Context`).

A whole Luigi Circuit race writes 13 pages, so a snapshot there is 52 KiB. On SNES Mario Circuit 3 it is 80 KiB.

The page set can grow during a search, when a race writes a page no race has written before. Older snapshots do
not hold that page. This is safe because a page that was not in the set when a snapshot was taken had not been
written by then, so it still had its frame-0 contents. Each worker keeps a private copy of the heap at frame 0 and
fills such pages from it when loading.

### A job

A job is one record in shared memory:

| Field | Meaning |
| --- | --- |
| `parent` | Snapshot slot to start from. `-1` means the race at frame 0. |
| `dest` | Snapshot slot to save the final state in. `-1` means do not save. |
| `frames` | How many frames to play. |
| `inOfs` | Where this job's inputs start in the shared input table. |
| `rowOfs` | Where this job's results go in the shared result table. |
| `rowMode` | `0` writes a result row after every frame, `1` only after the last. |
| `seg`, `segPolicy`, `laPolicy`, `hold`, `temp`, `stick`, `seed` | Only used with a driving policy (see below). |
| `probe` | `1` also measures the distance to the nearest wall at the end. |

An input is four 32-bit integers per frame: buttons, stick X, stick Y, trick. The sticks are the bits of a 32-bit
float.

A result row is 20 doubles: race stage, timer in ms, position, rotation, speed, drift state, mini-turbo charge, hop
direction, a set of flag bits (accelerating, on the ground, drifting, boosting, wall contact, respawning and so on),
race completion, mushrooms held, super mini-turbo charge, race frame, and two wall-distance columns.

### How workers share the work

The engine and the workers talk over each worker's standard input and output, in plain text. There are only five
commands: `go`, `slots`, `policy`, `feat` (debugging) and `quit`.

On `go`, every worker repeatedly takes the next few job numbers from a shared counter using an atomic add, runs
them, and stops when the counter passes the number of jobs. There is no dispatcher and no per-job message, so the
only communication cost per batch is one line each way per worker. Appending to the page set is protected by a small
spin lock.

### The optional driving policy

A small neural network (47 + 84 state features, two hidden layers) can choose the inputs instead of a ghost. It runs
inside the worker so that a policy-driven frame costs no round trip to Python. The engine places the weights in
shared memory and the job fields say which frames the policy drives, whether it picks the most likely input or
samples, and with which random seed. The search works without a policy and that is the default.

## The engine

`CpuEngine` in `cpu_engine.py` is a thin wrapper:

1. Creates named shared memory for the control block and job table, the input table and the result table.
2. Starts the workers and checks that they all start in the same state.
3. `make_slots(n)` creates the snapshot slots. This is called after the ghosts have been replayed once, so the
   engine already knows how many pages a race writes. Each slot gets room for three times that plus 64 pages. If a
   race later outgrows a slot the run stops with a clear error rather than corrupting a snapshot.
4. `run(n)` resets the shared counter, sends `go`, and waits for every worker to answer.

The job, input and result tables are exposed as numpy arrays over the shared memory, so the search fills in thousands
of jobs with a few array assignments.

## The search

The method is a **beam search**. A beam is a fixed number of race states (384 at normal effort), all at the same frame.
Each step moves the whole beam forward by one segment (20 frames by default).

### Setting up

1. Every ghost is replayed from frame 0. Its finish time must match the time in its file header to within 1 ms, or
   the run stops. The per-frame positions recorded here are the reference paths used later.
2. The beam is seeded at frame 411, the frame the countdown ends. There is one seed per ghost plus one scripted
   start that holds accelerate from the best start-boost frame.

### One step

For every state in the beam the search builds a list of **children**. A child is a segment of inputs to try from
that state.

| Child | Inputs |
| --- | --- |
| `ghost` | The ghost this state has followed so far, continued. Only states that have never left their ghost have one. |
| `ghost_mut` | The same with one to three short runs of frames (1 to 5 frames each) where the stick is moved by 1 to 3 notches. |
| `graft` | Another ghost's inputs, taken from the frame where that ghost was nearest to this state. Tried at offsets of -1, 0 and +1 frames. |
| `graft_mut` | A graft with the same kind of stick changes. |
| `graft_hold` | A graft with its first drift release moved 1 to 3 frames later or 1 to 2 frames earlier. |
| `smt_hold` | For a drifting state: keep drifting and steer into the drift for 6, 12, 24 or 40 frames, then graft. |
| `reverse` | For a nearly stopped state: brake backwards for 10 frames, then drive on. |
| `policy`, `policy_T`, `forced` | Only with a policy: it drives greedily, sampled, or after a few frames of forced stick. |

Finding "the frame where that ghost was nearest" works as follows. The search looks up the ghost frame with the same
race completion, then takes the closest position within 40 frames either side. With `--state-align` it also matches
speed, heading, charge and drift state.

Each child is one job of segment plus **lookahead** (30 frames by default). The lookahead keeps playing the source
ghost's inputs past the end of the segment. It exists only for scoring: a segment that ends pointing at a wall looks
fine at its last frame and bad 30 frames later.

A typical step is a few thousand children of 50 frames each.

### Scoring

The value of a child is read from the state at the end of its lookahead:

```
value = race completion + 0.0002 × speed + 0.02 × mushrooms held
```

Then:

- If the lookahead crosses the finish line, each frame it had left over adds 0.0007. This makes an earlier finish
  worth more.
- A child that falls off and respawns during its segment or lookahead loses 1.0, which is a whole lap.
- Optional terms reward mini-turbo charge, penalise distance from the ghosts' paths, drop anything that touches a
  wall, and so on. All are off by default and each has a command-line option.

A child whose own segment (not its lookahead) reaches the finish is a **finisher**. Its time is read from the game's
timer and it is recorded, not kept in the beam.

### Choosing the next beam

Children are sorted by value and taken from the top, with three rules that keep the beam varied:

- Two children that end in nearly the same place (position to 10 units, speed to 2, same drift state) count as the
  same, and only the better one is kept.
- At most 8 children are kept per parent.
- Each ghost's plain continuation is always kept, even if it scores badly. This means the search can never end up
  slower than its best input ghost.

### Saving the survivors

During expansion nothing is saved, because most children are thrown away. Once the survivors are chosen, each one's
segment is replayed from its parent with a destination slot. The result row is compared with the row from the
expansion and the run stops if they differ. This is a constant self-check that snapshots are exact.

The slots are split into two halves. Parents live in one half while the children are written to the other, then
the halves swap.

A state in the beam is a small `Node`: its slot, its frame, a link to its parent, and the inputs of the segment that
led to it. The full input list of any state is rebuilt by walking the links back to the seed.

### Stopping and output

The search stops once the beam has passed the frame of the best finish found, since nothing still in the beam can
beat it. It then writes the best run as an `.rkg`, reads the file back, and replays it from frame 0 in a fresh
worker that has no snapshots, to confirm the time.

### Restricting the search

- `--start-rkg` with `--start-frame` starts from the middle of an existing run.
- `--stop-completion` and the `--gate-*` options end the search at a point on the track instead of the finish line.
  This is how a single section is searched.
- `--search-ref` and `--search-windows` only allow changes inside given frame ranges.

## Why it is fast

- **Small snapshots.** Loading a state copies about 13 to 20 pages instead of megabytes.
- **No per-race communication.** One line of text per worker per batch; everything else is shared memory.
- **Kinoko is fast.** About 500,000 frames per second per core.
- **Array-based Python.** Child inputs are gathered with one array lookup, and scoring is done on all children at
  once.

Measured on an i7-13700F with 16 workers: the engine alone runs 4.3 to 4.6 million frames per second. A full Luigi
Circuit search (three ghosts, beam 384, grafts on) takes about 24 seconds, of which the engine is about 60% and
Python the rest. 16 workers were faster than 24 on that processor.

## How it is checked

| Check | What it proves |
| --- | --- |
| `check.py` | A ghost replayed in a worker finishes with the time in its header. The same replay cut into 37-frame pieces and handed between workers through snapshots gives the identical state on every frame. |
| Start-up hash | All workers begin in the same state. |
| Ghost replay at start | Every input ghost reproduces its recorded time. |
| Survivor replay each step | A state loaded from a snapshot behaves exactly as it did when first simulated. |
| Final replay | The written `.rkg`, replayed uncut from frame 0 in a fresh worker, gives the same time. |

None of these involve the real game. A result is a Kinoko result until it has been played back in Dolphin.

## Keeping it correct after a Kinoko update

The worker is compiled with `-fno-access-control` so that it can copy Kinoko's private global variables. The list
in the `Snap` struct was written against the commit named in `KINOKO_COMMIT`. If a later Kinoko keeps new state in
a global and the list is not updated, snapshots silently go wrong. `check.py` catches this, so run it after every
update, on ghosts of the courses you search.
