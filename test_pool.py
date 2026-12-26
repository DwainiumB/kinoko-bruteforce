"""Exercise session lifetime, frame-zero replay isolation and engine replacement."""
from cpu_engine import search_engine, search_session, replay_engine
from refine import simulate,raw_block
from rkg import decode_rkg
import numpy as np

def test_pool():
    c,k,v,frames=decode_rkg('runs/exact-refine/input.rkg')
    raw=raw_block(frames)[None]
    def replay(reuse=True):
        return replay_engine(c,k,v,len(frames)+16,reusable=reuse)
    def search(slots=64):
        return search_engine(c,k,v,workers=2,slots=slots)
    with search_session():
        with replay() as first:
            expected=simulate(first,-1,raw).copy()
            pid=first.procs[0].pid
        with search() as eng:
            assert pid not in [p.pid for p in eng.procs]
            simulate(eng,-1,raw)
            eng.make_slots(64)
        with search_session():
            with search() as again:
                assert again is eng
            with replay() as same:
                assert same is first
                simulate(same,-1,raw[:,:100])
                assert np.array_equal(expected,simulate(same,-1,raw))
            with replay(False) as fresh:
                assert fresh.procs[0].pid!=pid
                assert np.array_equal(expected,simulate(fresh,-1,raw))
            assert not fresh.procs
        with search(65) as bigger:
            assert not eng.procs
        try:
            with search() as interrupted:
                assert interrupted is bigger
                raise InterruptedError
        except InterruptedError:
            assert not interrupted.procs
        with search() as last:
            assert last is not bigger
        first.procs[0].stdin.write('quit\n')
        first.procs[0].wait(timeout=5)
        with replay() as replacement:
            assert replacement is not first and not first.procs
            assert np.array_equal(expected,simulate(replacement,-1,raw))
    assert not last.procs and not replacement.procs
    print('Reuse, fresh replay, growth, interruption, worker exit and session cleanup passed')

if __name__=='__main__':
    test_pool()
