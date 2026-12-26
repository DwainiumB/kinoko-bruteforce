# Vehicle-aware and physics-aware inputs

Enabled by default in the optimizer. Add `--no-physics` to optimizer.py, recover.py, cpu_beam.py or suite.py for the previous input generator. This option affects proposals only. It never changes the simulator. Continuous sessions store the setting at creation. The desktop uses the default for new sessions.

The worker reports drift type, base speed and mini-turbo duration for the loaded character and vehicle from Kinoko KartParam. The proposal code in driving.py combines these stats with the incumbent trajectory, using post-input states to identify useful edits. Standard Beam also uses live parent states.

* Inward stick pulses try 3/7 and full deflection. Kinoko charges 2 units per frame plus 3 for inward stick past 0.4. The generator estimates the first frame above 270 for MT, or above 300 for kart-only SMT, and tries release edits. Actual charging depends on simulation.
* Bikes can try wheelie starts on straights and cancellation or straightening during unboosted turns. Outside-drift vehicles try earlier hop timing than inside-drift bikes.
* Jump and trick events prompt stick pitch, trick direction and landing changes. Wall contacts and turbo exits prompt short steering edits.
* These targeted edits preserve accelerator and item button timing. The original search still has its own mutation rules. Only faster full replays are retained.

The implementation adapts the original cpu_beam.py inward charge holds and wgm_finish_search_cpu.py hop, trick and wheelie ideas. Direction, timing and event selection are heuristics. They do not guarantee that an attempted action is possible or faster.

Refine and Recovery add up to 12 targeted direct edits per window. Recovery also uses guided seeds for islands and rolling search. Standard Beam adds up to eight continuations per expansion after native or Python child generation. Policy and explicit search-window Beam configurations keep their original generation rules. The additional work can increase runtime.

Inspect recovery/log.csv columns physics_count and physics_types for direct proposals. A direct winning edit appears as physics- followed by the action name. Island or recovery wins may have multiple contributing edits.

Run `python -B test_driving.py FIXTURES` for profile and input assertions plus three paired WGM checks. These tests match settings and seeds, not elapsed time. They load real profiles for three vehicle types and use synthetic states for the action assertions. The WGM ghosts all use the Flame Runner.
