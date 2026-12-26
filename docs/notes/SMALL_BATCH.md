# Small-batch scheduling

Set KINOKO_PIPELINE_ISLANDS=1 before launching the optimizer to try pipelined Rolling evaluations in standalone Rolling and Recovery. The default stays off because additional dispatches cost time in short tests.

On eligible odd generations, evaluate enough parents to advance half the islands. Mix their children with remaining parent jobs. Each half keeps its own RNGs, stall state and the same split between exploratory and local search. Even generations still wait for the global champion before migration. Selection uses original generation and candidate order for ties.

From the project root run python -B runs/small_batch/paired.py runs/small_batch/recheck with an unused destination. The script compares both schedules with archived WGM files and needs psutil. The three 16-worker tests use seed 27 and the last 560 frames. Each schedule ran 4,902 multi-job candidates over 917,921 frames. Dividing jobs by worker slots in whole waves gives 68.2% versus 76.0%. This estimates packing only. It assumes equal duration per job and ignores worker speed differences. Dispatches increased from 225 to 271. Two opposite-order passes measured 1.352 s versus 1.364 s combined multi-job engine time. No demonstrated speedup.
