# Intermediate checkpoint scoring

The worker records forward entries into actual course checkpoints during full-row Recovery simulations. It uses the timer on the entry row and the two kart positions used by RaceManager, before the kart advances. Each timestamp adds the fractional offset calculated with the float32 operation order in the reference game_split.entry_offset_ms. The first crossing of checkpoint 0 starts lap 1. Later crossings of checkpoint 0 begin subsequent laps. The final finish is scored separately.

When a reference checkpoint entry is within six frames of a virtual gate's expected event row, candidate timing uses that same checkpoint and lap within six frames of the reference entry. A missing or ambiguous match disqualifies that candidate at the gate. Without a nearby reference entry, scoring falls back to the virtual crossing. Position, drift, facing, speed and charge penalties remain in effect. Rolling search prefers nearby grounded checkpoints. Beam's native layout and ranking are unchanged.

A local lead cannot replace the incumbent. Only a verified full-race improvement is retained. The optimizer's checkpoints.csv compares cumulative input and best timestamps in milliseconds by lap, checkpoint ID and visit. A positive gain means an earlier crossing. Blank fields indicate unmatched crossings. The gate_checkpoint and proof_checkpoint columns of rolling.csv show lap/ID, virtual or finish.

Run python -B test_checkpoints.py FIXTURES for the three WGM replays, reference calculation, RKG lap splits, snapshot boundary and gate ranking checks. That folder is only a test dependency. Rebuild worker/ksw.exe with worker/build.py when rebuilding from source.
