from types import SimpleNamespace as NS
import numpy as np
import cpu_beam as b
import baseline

def select(rows, mode='diverse', beam=16, cap=8, protected=False, impl=b):
    options = NS(beam=beam, pareto=False, mt_weight=0, max_per_parent=cap, dedup=mode)
    n=len(rows)
    ex=dict(done=[-1]*n, value=-np.arange(n), specs=[(0,'ghost' if protected and i==n-1 else 'mut') for i in range(n)],seg_rows=rows)
    return impl.Search.select(NS(a=options), [NS(lineage=0)], ex)

r=np.zeros(b.ROW)
r[b.QXI+3]=1
def change(i,v):
    a=r.copy()
    a[i]=v
    return a
turn=change(b.QXI+1,0.1)
turn[b.QXI+3]=np.sqrt(.99)
assert select([r,r.copy(),turn,change(b.PYI,50)])==[0,2]
assert select([r,turn],cap=1)==[0]
assert select([r,r],protected=True)==[0,1]
assert select([r,turn],'legacy')==[0]
for i,v in [(b.PYI,25),(b.FLI,128),(b.MTI,90),(b.SMTI,100),(b.MI,1),(b.HSI,-1)]:
    assert select([r,change(i,v)])==[0,1]
assert select([r,change(b.FLI,1)])==[0]
assert select([r,change(b.QXI+1,-.001)])==[0]
a=change(b.PXI,20)
c=a.copy()
c[b.FLI]=8
assert select([r,turn,a,c],beam=8)==[0,1,2]
rng=np.random.default_rng(7)
for _ in range(100):
    rows=rng.integers(0,4,(80,b.ROW)).astype(float)
    assert select(rows,'legacy')==select(rows,impl=baseline)
print('Selection checks passed')
