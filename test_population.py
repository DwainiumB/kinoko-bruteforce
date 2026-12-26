"""Short differential test for the optional native island loop."""
import random
from timeit import repeat
from statistics import median
import numpy as np
import islands


def test_population():
    assert hasattr(islands._search_native,'breed')
    assert islands.os.getenv('KINOKO_PY_BREED')!='1'
    source=random.Random(80)
    totals=islands.statistics('test')
    for frames in (1,20,21,160):
        for count,size in ((1,4),(2,8),(5,16),(4,8)):
            def make():
                data=np.zeros((frames,4),np.int32)
                data[:,0]=source.choices(range(16),k=frames)
                data[:,1:3].view(np.float32)[:]=source.randint(-7,7)/7
                return data.tobytes()
            groups=[[make() for _ in range(size)] for _ in range(count)]
            groups[-1]=[groups[-1][0]]*size
            streams=[[random.Random(77+i) for i in range(count)] for _ in range(2)]
            stalls=[[(-np.inf,0)]*count for _ in range(2)]
            stats=[islands.statistics('test') for _ in range(2)]
            for gen in range(1,13):
                fitness={k:source.choice([0.,.00004,.00005,.1,-np.inf])-gen
                         for pool in groups for k in pool}
                args=(groups,fitness)
                a=islands.python_breed(*args,streams[0],stalls[0],gen,stats[0])
                b=islands.breed(*args,streams[1],stalls[1],gen,stats[1])
                assert a==b and stalls[0]==stalls[1] and stats[0]==stats[1],(frames,count,gen)
                assert all(x.getstate()==y.getstate() for x,y in zip(*streams))
                groups=a
            for k in ('crossovers','migrations','restarts'):
                totals[k]+=stats[0][k]
                assert totals[k]>0 or count==1
    print('192 generations matched',totals)
    fitness={k:source.random() for pool in groups for k in pool}
    for fn in (islands.python_breed,islands.breed):
        def batch():
            rngs=[random.Random(i) for i in range(count)]
            state=[(-np.inf,0)]*count
            counters=islands.statistics('test')
            for g in range(1,101):
                fn(groups,fitness,rngs,state,g,counters)
        print(fn.__name__,round(median(repeat(batch,number=1,repeat=5))*1000,3),'ms/100 calls')


if __name__=='__main__':
    test_population()
