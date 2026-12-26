# Steering-pulse recovery

The optional pulse_native.dll builds steering variants and an inverse index for duplicate inputs. It updates a fingerprint only for changed stick words and checks all input bytes on a hit. Inactive pulses inherit the unchanged score. Duplicate variants keep their original ranking positions. The shortlist uses stable ordering and copies only survivors before the shared input buffer is overwritten.

## Shared simulation prefixes

An edit snapshot must save at least 24 simulated frames across its distinct branches. Normal recovery considers another snapshot at delay 13. Wide recovery considers delays 32, 64, 16, 48 and 8 in that priority order. Each new snapshot must save another 24 frames after its own simulation cost. The worker builds the selected delay snapshots in one batch. Each pulse resumes at the latest selected point before its first differing input.

Cold Normal and Wide pools request 95 and 141 slots respectively, up from 64 and 95. Extra shared memory equals the additional slot count times the engine snapshot stride. Existing smaller pools use only available slots. Rolling-only and Refine keep their previous 64-slot request.

Run python -B runs/pulse_frames/check.py for a short comparison with runs/pulse_frames/before/recover.py. All 22 Normal and 96 Wide ranked repairs matched including scores and input bytes. The WGM seed 27 integrated test (16 workers, 32 samples, last 560 frames) reduced pulse work from 552,472 to 534,955 frames across seven windows. The seven output files matched except elapsed time. Results and the comparison script are in runs/pulse_frames.

Build with python build_pulses.py on Windows with MinGW-w64. Missing DLLs fall back to Python. Set KINOKO_PY_PULSES=1 before launch to force that path. This setting only selects the pulse builder.

## Earlier short checks

The baseline is the optimizer immediately after candidate reuse. At 16 workers the fixed WGM pulse test used a 95-slot pool, seed 27 and a deliberate duplicate. Medians of three calls per mode are shown. Host time is elapsed time outside worker execution.

| Batch | Old host ms | New host ms | Old total ms | New total ms |
|---|---:|---:|---:|---:|
| Normal, 31 edits | 3.707 | 1.895 | 64.403 | 62.031 |
| Wide, 12 edits | 9.164 | 3.128 | 147.179 | 135.145 |

All 7,200 generated positions matched the Python reference. All 22 normal and 96 wide repairs matched the pre-change version in order, inputs and both deviation scores. A separate small-shortlist test covered reuse across batches.

The final integrated WGM Recovery check used 16 workers, the last 560 frames, 32 samples, seed 27 and one pass. Two alternating runs per version averaged 2.398 s before and 2.340 s after, with 1,256,680 and 1,253,170 search frames respectively. RKG bytes and CSV fields except elapsed time matched. These short timings vary and do not establish a general speedup.

Run python -B test_pulses.py for the focused checks and python -B runs/phase3/pulse_check.py runs/pulses/recheck for a new paired check. Keep runs/pulses/before for the baseline and use an unused output directory. Final timings are in runs/pulses/selected.
