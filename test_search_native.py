"""Fast deterministic parity and timing checks for the optional C++ mutation kernel."""
from random import Random
from statistics import median
from time import perf_counter
import numpy as np
import islands


def run():
    assert islands._search_native is not None, 'Build with python build_search.py first'
    inputs=np.random.default_rng(108)
    src=[]
    for length in (1,2,6,32,60,80,120,160,208,320):
        for edges in (False,True):
            a=np.zeros((length,4),np.int32)
            a[:,0]=inputs.choice([1,5,11,15] if edges else [1,5],length)
            a[:,1:3].view(np.float32)[:]=inputs.integers(-7,9,(length,2))/7
            a[:,3]=inputs.integers(0,5,length)
            src.append(a)
    for i in range(2000):
        a=src[i%len(src)]
        r,s=Random(i),Random(i)
        before=a.tobytes()
        explore=bool(i//len(src)%2)
        x=islands.python_mutate(a,r,explore)
        y=islands.mutate(a,s,explore)
        assert before==a.tobytes() and x.tobytes()==y.tobytes() and r.getstate()==s.getstate(),i
    print('2000 mutation and RNG parity checks passed')
    for fn in (islands.python_mutate,islands.mutate):
        times=[]
        for _ in range(5):
            rng=Random(7)
            t=perf_counter()
            for i in range(4000):
                fn(src[i%len(src)],rng,bool(i//len(src)%2))
            times.append(perf_counter()-t)
        print(fn.__name__,round(median(times)*1000,3),'ms per 4000')


if __name__=='__main__':
    run()
