"""Fast parity tests that do not need a game or worker."""
from types import SimpleNamespace as NS
from unittest.mock import patch
import numpy as np
import cpu_beam as b
import native_beam as native

def run():
    rng=np.random.default_rng(7)
    lib=native.library()
    for i in range(160):
        a=NS(beam=1+i%44,pareto=False,mt_weight=i%2,dedup='diverse' if i%3 else 'legacy',
             max_per_parent=1+i%6)
        nodes=[NS(lineage=j if j<3 else None) for j in range(14)]
        n=144
        meta=np.zeros((n,3),np.int32)
        meta[:,0]=rng.integers(0,len(nodes),size=n)
        meta[:,1:]=[2,-1]
        meta[:3,:]=[[j,0,j] for j in range(3)]
        rows=rng.integers(-40,41,(n,20)).astype(np.float64)
        rows[:,[2,4,9,10]]=rng.integers(-1,2,(n,4))
        rows[3::4]=rows[2::4]
        ex=dict(specs=[(p,native.LABELS[k]) for p,k,_ in meta.tolist()],
                done=rng.integers(-3,2,n,dtype=np.int32),value=rng.integers(-2,3,n).astype(float),
                seg_rows=rows,native_meta=meta)
        expected=b.Search.select(NS(a=a),nodes,{**ex,'native_meta':None})
        actual=native.Native.select(NS(lib=lib),a,nodes,ex)
        assert actual==expected,(i,expected,actual)
    print('160 exact selection comparisons passed')

    a=NS(beam_backend='auto',verbose=False,seg=20,lookahead=30,graft_window=40,mutations=4,
         graft_mutations=2,graft_shifts=[-1,0,1],beam=16,max_per_parent=8,foreign_ghosts=False,
         state_align=False,pareto=False,reverse_children=False,hold_children=False,smt_children=False)
    search=NS(a=a,policy_on=False,windows=None,gpad=98)
    with patch.object(native,'library',side_effect=OSError('absent')):
        assert native.prepare(search,[{}]) is None
    a.pareto=True
    assert native.prepare(search,[{}]) is None
    print('Missing DLL and specialized settings fall back to Python')

if __name__=='__main__':run()
