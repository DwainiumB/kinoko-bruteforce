"""Compare warm, cold and divergent rail branches with the installed worker."""
from pathlib import Path
import numpy as np
from unittest.mock import patch
from cpu_engine import CpuEngine,KSW,search_engine,search_session,replay_engine
from refine import simulate,raw_block,decode_rkg,finish,parse_rkg

def test_rail():
    orig=CpuEngine._all
    def count(e,cmd,*a,**kw):
        replies=orig(e,cmd,*a,**kw)
        if cmd=='go' and len(replies[0])==6:
            for row in replies:
                totals[:]+=np.array(row[4:],dtype=np.int64)
        return replies
    with patch.object(CpuEngine,'_all',count),search_session():
        for path in [Path('runs/exact-refine/input.rkg'),next(Path('suite-inputs').glob('mt-rta-*.rkg'))]:
            c,k,v,f=decode_rkg(str(path))
            raw=raw_block(f)
            reference={}
            totals=np.zeros(2,np.int64)
            def check(key,rows):
                if not enabled:reference[key]=rows.tobytes()
                else:assert reference[key]==rows.tobytes(),(path,key)
            for enabled in (False,True):
                with patch.dict('os.environ',KINOKO_RAIL_CACHE=str(int(enabled))):
                    with search_engine(c,k,v,workers=1,slots=1) as e:
                        assert ('ksw-rail.exe' in str(e.procs[0].args))==enabled
                        rows=simulate(e,-1,raw[None])
                        check('full',rows)
                        assert finish(rows)[0][0]==parse_rkg(path.read_bytes())['timeMs']
                        e.make_slots(1)
                        for lo in np.linspace(520,len(f)-210,6,dtype=int):
                            simulate(e,-1,raw[None,:lo],0)
                            for steer in (0,-7,7,-3,3):
                                trial=raw[lo:lo+192].copy()
                                if steer:trial[:48,1]=np.float32(steer/7).view(np.int32)
                                check((lo,steer),simulate(e,0,trial[None]))
                        check('full',simulate(e,-1,raw[None]))
                    if enabled:
                        with replay_engine(c,k,v,len(f)+16,reusable=False) as fresh:
                            assert fresh.procs[0].args[0]==KSW
                            check('full',simulate(fresh,-1,raw[None]))
            print(path,len(reference),'matched, hits and misses',totals)
            assert totals.min()>0
            if c==7:assert (1715,-7) in reference

if __name__=='__main__':
    test_rail()
