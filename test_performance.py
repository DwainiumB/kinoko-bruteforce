"""Fast checks for snapshot invalidation, stage reuse and recovery equivalence."""
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
import random
import numpy as np
from cpu_beam import raw_block, STICK_SHIFT, STICK_STEPS, snap
from cpu_engine import search_session,search_engine
from refine import simulate,proposals
from rkg import decode_rkg
from recover import PrefixCache,recover

def main():
    for d,table in zip(STICK_STEPS,STICK_SHIFT):
        for x in table:
            assert table[x]==snap(max(-1.,min(1.,x+d/7)))
    c,k,v,f=decode_rkg('start-68706.rkg')
    raw=raw_block(f)
    def pool():
        return search_engine(c,k,v,workers=4,slots=PrefixCache.slots)
    with search_session():
        with pool() as e:
            first=[p.pid for p in e.procs]
            ref=simulate(e,-1,raw[None])[0].copy()
            e.make_slots(PrefixCache.slots)
            pc=PrefixCache(len(f))
            for lo in [4096,4095,601,2950,3072]:
                pc.prepare(e,raw,lo)
                got=simulate(e,0,raw[None,lo:lo+50])[0]
                assert np.array_equal(got,ref[lo:lo+50])
            pc.invalidate_after(601)
            changed=raw.copy()
            changed[610:620,1]=np.float32(1.).view(np.int32)
            pc.prepare(e,changed,2200)
            got=simulate(e,0,changed[None,2200:2300])[0].copy()
            assert np.array_equal(got,simulate(e,-1,changed[None,:2300])[0,2200:])
        with pool() as e:
            assert first==[p.pid for p in e.procs]
            baseline=Path('runs/perf-before/code/recover.py')
            if baseline.exists():
                spec=spec_from_file_location('previous_recovery',baseline)
                old=module_from_spec(spec)
                spec.loader.exec_module(old)
                lo=4200
                simulate(e,-1,raw[None,:lo],0)
                variants=raw_block(list(proposals(f,lo,lo+80,10,random.Random(4),3)))
                for wide in (False,True):
                    args=(e,raw[lo:],variants,ref[lo:lo+140],120,wide)
                    a,b=list(old.recover(*args)),list(recover(*args))
                    assert len(a)==len(b) and len(a)>0
                    for x,y in zip(a,b):
                        assert x[0]==y[0] and x[2:]==y[2:] and np.array_equal(x[1],y[1])
                    print('Recovered patches match',len(b),'wide',wide)
    assert not e.procs
    print('Worker lifetime, cached prefixes and mutations passed')
if __name__=='__main__': main()
