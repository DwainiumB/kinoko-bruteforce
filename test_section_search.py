"""Section search checks on the WGM ghost: python test_section_search.py [KINOKO_FOLDER]  (about 20 s)"""
from pathlib import Path
import random
import sys
import tempfile

import numpy as np

import section_search as S
from rkg import parse_rkg


def main(root):
    ghost = next((root / 'samples/tracks/warios-gold-mine/ghosts').rglob('*104.983s_057f981.rkg'))
    race = S.Race(ghost, 8, 1024)
    try:
        goal = S.Finish(race, [.3], .4)
        assert race.last_cp == 44 and race.finish - S.GO == 6293
        # The ghost scores exactly itself, on every kind of goal.
        rows = race.ref[None, :goal.end + 1]
        assert goal.cost(rows[:, -45:])[0] == race.exact
        for tight in (True, False):
            g = S.Gate(race, 5650, tight, 30, 100, 0)
            assert abs(g.cost(race.ref[None, g.end + 1 - g.tail:g.end + 1])[0] - g.base) < 1e-6
        # A copy of the ghost's state from n rows later is a perfect n-frame lead.
        early = S.Early(race, 5600, 2)
        fake = race.ref[None, early.end + 1 - early.tail + 2:early.end + 3]
        assert abs(early.base - early.cost(fake)[0] - 2 * S.P) < 1e-6
        # Edits stay legal, stay in their window, and leave locked items alone.
        rng, A = random.Random(3), S.GO + 6165
        base = race.inputs[A:goal.end + 1]
        items = base[:, 0] & 4
        m = S.Mutator(rng, len(base), [40], [20, 50], items)
        for _ in range(3000):
            g = m(base.copy())
            assert abs(g[:, 2:]).max() <= 7 and 0 <= g[:, 1].min() and g[:, 1].max() <= 4 and ((g[:, 0] & 4) == items).all()
            g = S.Mutator(rng, len(base), [], None, None)(base.copy(), (30, 60))
            assert np.array_equal(g[:30], base[:30]) and np.array_equal(g[60:], base[60:])
        # Soft score: equal to the real score for runs that count, near the real time for all of them, WGM corner rule.
        N, F = 1000, len(base)
        X = np.repeat(base[None], N, 0).copy()
        m = S.Mutator(rng, F, [], None, None)
        for g in X[1:]:
            m(g)
        race.play(race.inputs, A, dest=0)
        race.eng.inputs[:N * F] = S.to_raw(X).reshape(-1, 4)
        j = race.eng.jobs(N)
        j['dest'], j['frames'] = -1, F
        j['in_ofs'] = j['row_ofs'] = np.arange(N) * F
        race.eng.run(N, batch=16)
        rows = race.eng.rows[:N * F].reshape(N, F, -1)[:, -45:].copy()
        cost = goal.cost(rows)
        soft = goal.soft_cost(rows, cost, .3)
        ok = cost < S.BAD
        assert 50 < ok.sum() < N and np.array_equal(cost[ok], soft[ok])
        t, miss, low, lost = goal.estimate(rows)
        assert np.abs(t - cost)[ok].max() < .5 and not miss[ok].any() and not lost[ok].any()
        # Batch replays equal a run from frame 0.
        k = int(np.where(ok, cost, np.inf)[1:].argmin()) + 1
        assert race.result(np.concatenate([race.inputs[:A], X[k]]))[0] == cost[k]
    finally:
        race.eng.close()

    with tempfile.TemporaryDirectory() as folder:
        def trial(name, *extra):
            out = Path(folder) / name
            assert S.main([str(ghost), '--pop', '512', '--islands', '4', '--minutes', '.1', '--out', str(out), *extra]) == 0
            return out
        out = trial('finish', '--last', '125')
        assert parse_rkg(next(out.glob('*-best.rkg')).read_bytes())['timeMs'] <= 104983
        out = trial('gate', '--from', '6113', '--to', '6193')
        assert len(np.load(next(out.glob('line-*.npy')))) > S.GO + 5700
        assert len(np.load(next(out.glob('line-*.npy')))) == S.GO + 1 + int(next(out.glob('line-*.npy')).stem[5:]) - S.FRAME   # named by viewer frame
    print('PASSED')


if __name__ == '__main__':
    main(Path(sys.argv[1] if len(sys.argv) > 1 else 'D:/Kinoko'))
