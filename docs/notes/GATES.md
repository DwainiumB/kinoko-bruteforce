# Gate rejoining

Recovery extends edits and pulse repairs automatically, including during Auto, Adaptive and Continuous searches. Use `--no-gates` on a new optimizer run to compare against pulse-only recovery. Resume uses saved settings.

Following the tight gate and after-gate checks in wgm_finish_search_cpu.py, the search interpolates crossings of planes perpendicular to the reference path at 59.94 frames per second. It ranks up to six parents and tries up to twelve additional steering corrections per parent. The first gate is 24 frames beyond the pulse horizon. The second follows 32 frames later on unchanged controls. Windows too close to the finish skip gate search.

The smaller lead is penalized for position, velocity, heading, drift and charge differences. Missing a crossing, respawning or changing the item count disqualifies a repair. Only positive scores advance to suffix simulation. Retention requires a faster official time or an earlier exact crossing at the same official time, verified by fresh replay.

In recovery/log.csv, gate_trials counts distinct extended patches. gate_passed counts repairs forwarded for suffix simulation after the correction limit. gate_lead_ms and after_lead_ms describe the winning gate repair or the highest-ranked forwarded repair if none won. Only accepted=gate indicates a retained gate improvement.

Run `python -B test_gates.py FIXTURES` for synthetic gate checks and three short WGM searches. That folder supplies the test fixtures and reference scoring.
