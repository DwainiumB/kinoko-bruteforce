# Adaptive optimization

Run from the project folder with a completed manual three-lap ghost. This mode accepts one starting RKG. For multiple independent inputs use the suite.

    python optimizer.py suite-inputs/ryf-rta-0-58-648.rkg --mode adaptive --seconds 60 --workers 16 --seed 0
    python suite.py --seconds 60 --workers 16 --seeds 0 1 --modes auto beam adaptive

The default adaptive search uses beam width 16, diverse selection, 12 local proposals per window, one pass per stage and at most 8 corrections per window. Adjust with --beam, --dedup, --samples, --passes, --limit and --wide. A direct run saves TRACK-VEHICLE-best.rkg and verified.rkg, a log, run.json and allocation.csv. In a suite trial use verified.rkg. Each run has its own output directory.

## Decisions

Each new trial starts without history. It tries Beam, Refine and Recovery once in order if time permits. Each stage starts from the best verified ghost so far. Each stage has its own seed stream advancing by 100003 per call.

At each subsequent decision, reward is the reduction in verified finish time in milliseconds divided by elapsed seconds for that stage, including setup and replay. The first measurement initializes its rate estimate. Later measurements take 65% weight, or 85% for a zero gain. The scheduler adds a waiting bonus per skipped turn of 0.15 plus 8% of the highest rate. It switches after a zero gain and prioritizes a stage after five skipped choices. After initial probes it skips Beam when less than 110% of its mean duration remains, since an incomplete beam cannot export a ghost. Decisions happen between stages. A stage can run up to the global deadline, so a short trial might end during the probes.

## Audit

allocation.csv records each decision, reason, stage seed, elapsed seconds charged up to the deadline, gain, retained finish time, completion flag and post-stage rate estimates. A partial local pass can keep verified improvements. Unverified intermediate files do not count. The benchmark cycles column counts completed stage calls in Adaptive, completed sequences in Auto and completed beam searches in Beam. The cycle counts have different meanings and should not be compared as throughput.

The allocator is a heuristic. It does not persist performance history between ghosts. Test different budgets and courses before changing defaults.

Adaptive now also prioritizes individual sections during local passes. See [CONTINUOUS.md](CONTINUOUS.md) for selection rules and persistent runs.
