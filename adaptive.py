"""Online selection between complete optimizer stages within one shared deadline."""
import csv
from time import perf_counter

STAGES = ("beam", "refine", "recovery")


class Allocator:
    def __init__(self):
        self.count = dict.fromkeys(STAGES, 0)
        self.last = dict.fromkeys(STAGES, -1)
        self.rate = dict.fromkeys(STAGES, 0.0)
        self.cost = dict.fromkeys(STAGES, 0.0)
        self.previous = None
        self.stalled = False

    def choose(self, remaining):
        for stage in STAGES:
            if not self.count[stage]:
                return stage, "probe"
        turn = sum(self.count.values())
        pool = list(STAGES)
        # A partial beam cannot export a ghost. Local searches checkpoint per window.
        if remaining < 1.10 * self.cost["beam"]:
            pool.remove("beam")
        if self.stalled and self.previous in pool:
            pool.remove(self.previous)
        oldest = min(pool, key=self.last.get)
        if turn - self.last[oldest] >= 6:
            return oldest, "revisit"
        peak = max(self.rate.values())
        def score(stage):
            age = turn - self.last[stage]
            return self.rate[stage] + (0.15 + 0.08 * peak) * (age - 1)
        return max(pool, key=score), "switch" if self.stalled else "rate"

    def observe(self, stage, gain, seconds):
        self.last[stage] = sum(self.count.values())
        self.count[stage] += 1
        self.previous = stage
        self.stalled = gain == 0
        # Initial gains are often large. Discount old measurements after a stall.
        weight = 1.0 if self.count[stage] == 1 else (0.85 if self.stalled else 0.65)
        self.rate[stage] += weight * (gain / max(seconds, 1e-6) - self.rate[stage])
        self.cost[stage] += (seconds - self.cost[stage]) / self.count[stage]


def execute(config, budget, planner, writer, run, strategy="adaptive"):
    start = perf_counter()
    initial_pause = getattr(budget, "paused_seconds", 0.)
    if strategy == "adaptive":
        stage, reason = planner.choose(budget.end - start)
    elif strategy == "auto":
        stage, reason = STAGES[sum(planner.count.values()) % len(STAGES)], "sequence"
    else:
        stage, reason = strategy, "fixed"
    config.mode = stage
    config.seed += planner.count[stage] * 100003
    before = budget.exact_ms
    budget.stage = stage
    finished = False
    try:
        run(config, budget)
        finished = True
    finally:
        end = min(perf_counter(), budget.end)
        duration = max(0, end - start - (getattr(budget, "paused_seconds", 0.) - initial_pause))
        gain = before - budget.exact_ms
        planner.observe(stage, gain, duration)
        writer.writerow([sum(planner.count.values()), stage, reason, config.seed,
                         round(duration, 5), gain, budget.ms, finished,
                         *[round(planner.rate[s], 5) for s in STAGES]])


def trace(file):
    writer = csv.writer(file)
    writer.writerow(["step","stage","reason","seed","seconds","saved_ms","best_ms",
                     "completed","beam_rate","refine_rate","recovery_rate"])
    return writer
