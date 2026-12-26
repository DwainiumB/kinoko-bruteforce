# Trajectory recovery

Run Recover.bat to repeat the wide experiment on start-68706.rkg, or drag a manual three-lap ghost onto it. The launcher focuses on windows ending in the last 640 frames. From PowerShell in this directory:

    python recover.py --wide --last 640 --samples 96 --limit 2500 --seed 3
    python recover.py --wide --last 640 --samples 96 --limit 2500 --seed 3 --no-recovery
    python recover.py

The second command is the control. The third is the narrower full-course search. Supply a ghost path to continue from a saved best. Each run needs a new output folder, timestamped by default. Use --workers to adjust CPU usage. Requires Python with NumPy and the original extracted game data via settings.json.

## Algorithm

The search works backward over overlapping 160, 80 and 40 frame windows. Direct proposals include steering edits and transition shifts. Wide mode adds timing shifts to local sections of the drift, trick, item or combined input streams. After the last changed frame, the worker tests short steering pulses with several delays, strengths and durations. It compares the resulting state with the reference at a common horizon up to 92 frames beyond the window in wide mode, 48 otherwise.

The error score combines lateral displacement across the reference line, vertical displacement, heading and speed differences. It ignores distance along the tangent. The shortlist includes only corrections reducing that error. The search then plays direct edits and shortlisted corrections through the remaining ghost inputs. Only a strictly faster RKG verified by a new Kinoko worker from frame zero can become the next reference. This is a local search and can miss improvements.

Each log.csv records zero-based windows including the intro, end exclusive, and counts of direct and corrected suffix trials. Short steering probes are excluded from these counts. The edit_alone_ms column reports the winning edit without the pulse. Unfinished means it had not finished by the incumbent's last frame. Error scores are simulation units, not milliseconds. After the first accepted change, paired searches can follow different trajectories. Results compare search settings, not equal CPU time.

Use python check_results.py to recheck saved improvements. Do not use a candidate.tmp left after an interruption. The inherited writer leaves Mii and lap splits blank. Dolphin verification remains separate.
