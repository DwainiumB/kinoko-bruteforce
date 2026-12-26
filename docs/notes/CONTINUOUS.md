# Continuous optimization and adaptive sections

Run in PowerShell from the project folder. Give one completed manual three-lap ghost. The following commands use a sample and an example output directory.

    python optimizer.py suite-inputs/ryf-rta-0-58-648.rkg --mode continuous --out runs/my-search
    python optimizer.py --resume runs/my-search
    python optimizer.py --resume runs/my-search --seconds 300

The first command keeps searching until stopped. Use a new --out directory for a new run, or omit --out to create a timestamped directory. Press Ctrl+C once and wait for the checkpoint message. Alternatively, create an empty file named STOP in the run folder and remove it before resuming. A stop takes effect at the next budget check, usually between simulation batches. A second process cannot resume a run that is still active.

Resume uses the saved search settings, per-algorithm seed counters, rates, section history and fastest verified ghost. Only --seconds applies to the new session. Its time limit is additional search time. The optimizer verifies the saved ghost's hash and replays it before continuing. A checkpoint resumes at stage boundaries and does not preserve in-flight worker snapshots. After an abrupt shutdown it can repeat work since the last checkpoint. The worker pool and temporary stage files are recreated each session.

## Section selection

Adaptive and continuous share this selector. Beam still searches the full race. Refine and Recovery each test up to 12 overlapping windows per pass. Every pass reads the current ghost trajectory. Changes in forward direction and state transitions such as landing, hopping, starting a drift or boosting increase priority. Recent verified gains per second raise priority and repeated misses reduce it. Every third decision favors a least recently visited window. Successful windows narrow from 160 to 80 and then 40 frames around edited inputs. After two misses they can widen again.

The section IDs are approximate 80-frame buckets on the race timeline. Large route changes can shift which physical corner a bucket covers. This is an online heuristic. The fixed Auto, Beam, Refine and Recovery modes keep their previous strategies.

## Files in a continuous run

- TRACK-VEHICLE-best.rkg, such as MH-Flame-Runner-best.rkg, is a convenient copy of the fastest verified ghost. input.rkg and best-*.rkg preserve the original and individual improvements.
- checkpoint.json records improvement history, configuration, active search time, frame count and scheduler state. It is replaced atomically on each improvement, stage boundary, stop and approximately every ten seconds at simulation checks.
- sections.csv logs zero-based frame ranges with exclusive upper bounds, selection reasons, gains and time. allocation.csv records algorithm choices. These logs grow over time.
- Temporary stage files are discarded after each stage. Use the permanent ghosts for playback. Verification is in Kinoko, with Dolphin playback separate.

Run python test_sections.py and python test_continuous.py for short checks. The latter uses four workers, an isolated temporary directory and a STOP marker.
