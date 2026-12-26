"""Compare pulse inputs, inverse mapping and recovery outputs with the pre-change path."""
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
from random import Random
from statistics import median
from time import perf_counter
import numpy as np
import pulse, recover
from refine import CpuEngine, raw_block, simulate, proposals, decode_rkg

def mapping():
    assert pulse.native is not None
    rng=np.random.default_rng(42)
    total=0
    for h in (15,60,208,252):
        for wide in (False,True):
            table=pulse.table(wide)
            width=h-6
            base=np.zeros((h,4),np.int32)
            base[:,0]=1
            base[:,1:3].view(np.float32)[:]=rng.integers(-7,9,(h,2))/7
            base[:4,1]=np.float32(1).view(np.int32)
            starts=np.array([1,1,1,width-1,3,5],np.int32)
            edits=np.repeat(base[None,:width],len(starts),axis=0)
            for i,j in enumerate(starts):
                edits[i,j-1,0]^=2 if i!=2 else 4
            for reuse in (False,True):
                a=np.empty((len(starts),len(table),h,4),np.int32)
                b=np.empty_like(a)
                x=pulse.generate(a,base,edits,starts,wide,reuse)
                y=pulse.python_generate(b,base,edits,starts,table,reuse)
                assert a.tobytes()==b.tobytes()
                assert all(np.array_equal(m,n) for m,n in zip(x,y))
                total+=x[0].size
    print(total,'pulse positions matched including duplicates and clipped edits')


def compare():
    spec=spec_from_file_location('prior',Path('runs/pulses/before/recover.py'))
    old=module_from_spec(spec)
    spec.loader.exec_module(old)
    c,k,v,f=decode_rkg('runs/exact-refine/input.rkg')
    raw=raw_block(f)
    with CpuEngine(c,k,v,workers=16) as eng:
        ref=simulate(eng,-1,raw[None])[0].copy()
        eng.make_slots(95)
        simulate(eng,-1,raw[None,:6000],0)
        for wide,count in ((False,31),(True,12)):
            h=252 if wide else 208
            edits=raw_block(list(proposals(f,6000,6160,count,Random(27),6)))
            edits[-1]=edits[0]
            group=np.repeat(raw[None,6000:6000+h],len(edits),axis=0)
            group[:,:160]=edits
            zero=simulate(eng,0,group)[:,-1].copy()
            args=(eng,raw[6000:],edits,ref[6000:6000+h],10000,wide,zero)
            timings={name:[] for name in ('old','full')}
            baseline=None
            for name in ('old','full','full','old','old','full'):
                func=old.recover if name=='old' else recover.recover
                frames=eng.frames_run
                worker=eng.engine_seconds
                start=perf_counter()
                result=[(i,r.tobytes(),before,after) for i,r,before,after in func(*args)]
                elapsed=perf_counter()-start
                timings[name].append((elapsed,elapsed-(eng.engine_seconds-worker),eng.frames_run-frames))
                if baseline is None: baseline=result
                assert result==baseline
            # Force two batches and a small shortlist to catch stale shared views.
            if not wide:
                many=np.concatenate([edits,edits[:4]])
                z=np.concatenate([zero,zero[:4]])
                short=(eng,raw[6000:],many,ref[6000:6000+h],5,False,z)
                def ranked(fn):
                    return [(i,x.tobytes(),a,b) for i,x,a,b in fn(*short)]
                assert ranked(old.recover)==ranked(recover.recover)
            for name,ts in timings.items():
                print('wide' if wide else 'normal',name,'repairs',len(baseline),
                    'ms',round(1000*median(x[0] for x in ts),3),
                    'host ms',round(1000*median(x[1] for x in ts),3),'frames',ts[0][2])


if __name__=='__main__':
    mapping()
    compare()
