from io import StringIO
import numpy as np
from sections import Sections, GO_FRAME, FLI, QXI
from cpu_engine import ROW

def test():
    ref=np.zeros((GO_FRAME+2400,ROW))
    ref[:,QXI+3]=1
    ref[GO_FRAME+400:GO_FRAME+450,FLI]=16
    state=Sections(StringIO())
    windows=state.windows(ref,0,160)
    lo,hi,meta=next(windows)
    assert lo<=GO_FRAME+400<hi and meta[2]>0
    state.observe(meta,'refine',lo,hi,2,.1,lo+60)
    lo,hi,second=next(state.windows(ref,0,160))
    assert meta[0]==second[0] and hi-lo==80 and second[1]=='gain'
    state.observe(second,'recovery',lo,hi,2,.1,lo+40)
    assert next(state.windows(ref,0,160))[2][1]=='coverage'
    for _ in range(15):
        for lo,hi,m in state.windows(ref,0,160):
            if m[0]==meta[0] and state.state['bins'][m[0]]['misses']==0:
                assert hi-lo==40
            state.observe(m,'refine',lo,hi,0,.01)
    assert all(v['last']>=0 for v in state.state['bins'].values())
    assert all(hi>len(ref)-100 for lo,hi,m in state.windows(ref,100,160))
    print('Window selection, narrowing and coverage passed')

if __name__=='__main__':test()
