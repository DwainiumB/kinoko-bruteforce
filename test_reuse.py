"""Exact reuse checks from a local WGM ghost, including slot isolation."""
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from candidate_cache import Window
from cpu_beam import Search
from refine import decode_rkg,raw_block,CpuEngine,simulate
from gates import evaluate


def run(path):
    c,k,v,frames=decode_rkg(str(path))
    raw=raw_block(frames)
    with CpuEngine(c,k,v,workers=4) as e:
        ref=simulate(e,-1,raw[None])[0].copy()
        e.make_slots(3)
        simulate(e,-1,raw[None,:6000],0)
        simulate(e,-1,raw[None,:5960],1)
        tail=raw[6000:]
        rows=np.repeat(tail[None,:60],4,axis=0)
        rows[-1,-1,0]^=2
        parents=np.array([0,0,1,0],np.int32)
        search=SimpleNamespace(eng=e)
        search.run_fixed=lambda *a,**kw: Search.run_fixed(search,*a,**kw)
        for probe in (0,1):
            expected=search.run_fixed(parents,rows,policy=dict(probe=probe)).copy()
            start=e.frames_run
            got=Search.fixed_children(search,parents,rows,probe)
            assert e.frames_run-start==3*60 and got.tobytes()==expected.tobytes()
            assert not np.array_equal(got[0],got[2])
        win=Window(e,tail,ref[6000:],120,True)
        start=e.frames_run
        scores=list(win.race(rows,direct=True))
        assert e.frames_run-start==2*len(tail)
        assert [s[0] for s in scores]==list(range(4))
        assert np.array_equal(win.zero[0],ref[6119])
        keys=[win.key(r) for r in rows]
        assert win.key(tail[:80])==keys[0]
        observed=win.gate_scores(keys)
        assert win.fitness(keys,False)==[float(s[0]) for s in observed]
        assert list(win.race(rows))==scores
        assert e.frames_run-start==2*len(tail)
        full=np.repeat(tail[None,:win.span],len(rows),axis=0)
        full[:,:60]=rows
        expected=evaluate(simulate(e,0,full),ref[6000:],win.gate)
        assert np.array_equal(observed,np.stack(expected,axis=1))
        # A gate score alone must never qualify as a complete race.
        other=Window(e,tail,ref[6000:],120,True)
        other.gate_scores(keys)
        start=e.frames_run
        assert list(other.race(rows))==scores and e.frames_run-start==2*len(tail)
        # Slot zero is overwritten. The next window must get fresh results.
        simulate(e,-1,raw[None,:5960],0)
        start=e.frames_run
        changed=Window(e,tail,ref[6000:],120,True)
        list(changed.race(rows,direct=True))
        assert e.frames_run-start==2*len(tail)
        assert not np.array_equal(changed.zero[0],win.zero[0])
    print('Beam, gate, suffix and slot-isolation checks passed')


if __name__=='__main__':
    import sys
    run(Path(sys.argv[1] if len(sys.argv)>1 else 'runs/exact-refine/input.rkg'))
