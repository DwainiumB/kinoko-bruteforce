# Island search

Recovery runs small populations inside each selected section. Auto, Adaptive and Continuous inherit the settings when they use Recovery. Beam and Refine are unchanged. Use the following options with optimizer.py, recover.py or suite.py.

| Option | Default | Meaning |
|---|---:|---|
| --islands | 4 | Independent populations. Set to 0 for prior Recovery behaviour. |
| --island-size | 8 | Members per population, minimum 4. |
| --generations | 5 | Evaluations of each population per window. |

Continuous runs save these settings in the checkpoint. A pre-island checkpoint uses the defaults when resumed. The desktop uses the defaults for new runs. The existing --limit controls the number of island candidates sent to suffix replay separately from pulse and gate repairs. With --no-gates, only finish windows use islands.

Each group starts with the reference and independent mutations. Available local edits and repairs seed additional members. Half the groups periodically import the global champion. Explorers use larger mutations and restart around their own champion after three stagnant generations. Elites survive, duplicate scores have limited elite slots, and splice crossover combines sections before further stick and drift edge mutations. Identical inputs share simulation within a generation and with the previous generation.

For intermediate sections the objective is the smaller of two gate leads minus state penalties. Near the finish the objective is the exact crossing time. Only a faster full replay can replace the verified incumbent. Windows already improved by normal Recovery are revisited for evolution after the pass, so the next overlapping window sees the ordinary repair first. A time limit can interrupt a pass before these revisits.

The approach adapts the population loop in wgm_finish_search_cpu.py to short, multi-track CPU runs. It omits WGM-specific fall-height scoring and custom course rules. Extra simulation costs time. Check equal-duration results before assuming an efficiency gain.

In recovery/log.csv, accepted=island indicates a retained win. island_objective is gate, finish, deferred or off. island_evaluations counts simulated population members after cache hits. island_forwarded counts shortlisted patches submitted to suffix replay. Crossovers, migrations and restarts count breeding events.

Run python -B test_islands.py FIXTURES for the paired finish regression and python -B test_gates.py FIXTURES for all three WGM replays. Both use the reference checkout for fixtures and scoring only.
