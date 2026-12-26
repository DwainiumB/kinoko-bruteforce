# Rolling horizon optimization

Run a standalone forward sweep with `python -B optimizer.py ghost.rkg --mode rolling --last 560 --workers 4`. Omit `--last` for the full race. Standalone mode runs one sweep. Adjust `--roll-step` and `--roll-look` (both default to 60 frames), `--islands`, `--island-size` and `--generations` to change the search budget.

Recovery automatically runs a forward sweep after its ordinary passes when at least one step plus look-ahead fits. Auto, Adaptive and Continuous inherit this through Recovery. Use `--no-rolling` to skip it. Disabling gates or islands also skips the forward pass. Continuous runs save settings and verified ghosts. Speculative plans are transient and a new sweep starts from the verified ghost after resume.

## Search

The implementation adapts the step and proof loop in the earlier wgm_roll.py to local CPU workers. At each step it searches toward a position on the reference trajectory, preferring stable ground. It then locks the proposed first step and evolves the remaining inputs toward a later gate. This stricter check compares kart state and requires the lead to survive another 32 frames on reference inputs. Near the end it uses actual finish times.

A positive proof permits one step to advance. The rest of the plan seeds the next overlapping search. If an extension fails, the search can follow the previous proven plan within its horizon or reset to a clean reference snapshot. The full suffix is tested on positive proofs. Only a faster, freshly replayed RKG replaces the best result. The reference stays fixed for a sweep. The implementation does not run remote workers or retry from earlier gates.

## Results

In rolling.csv the start and kept_until columns use absolute input indices with an exclusive end. gate and proof_to are inclusive reference indices. search_ms and proof_ms are local scores with state penalties at intermediate gates. A commit is provisional. Only accepted=True indicates a verified race improvement. The standalone output is TRACK-VEHICLE-best.rkg.

Run `python -B test_rolling.py FIXTURES` to test the three WGM ghosts and a separate controlled retention fixture. Verification uses Kinoko and the reference game_split.py timing calculation.
