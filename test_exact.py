"""Short WGM integration checks. Pass the Claude Kinoko checkout as argv[1] if needed."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np

import continuous
import optimizer
from refine import CpuEngine, decode_rkg, raw_block, simulate, verify
from suite import Deadline

def check(path, ms, reference):
    c, ch, v, frames = decode_rkg(str(path))
    raw = raw_block(frames)
    with CpuEngine(c,ch,v,workers=1) as engine:
        rows = simulate(engine,-1,raw[None])[0].copy()
        i = np.argmax(rows[:,0]>=4)
        assert i >= 2 and rows[i,1] == ms
        k, offset = reference(*rows[i-2:i][:,[2,4]].astype(np.float32),*engine.finish_line)
        expected = ms-k+float(offset)
        assert rows[i,19] == expected
        engine.make_slots(1)
        simulate(engine,-1,raw[None,:i],0)
        assert simulate(engine,0,raw[None,i:i+1])[0,0,19] == expected
        print(path.name,expected)
        return expected

def run(root):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms
    ghosts = root/'samples/tracks/warios-gold-mine/ghosts'
    source = next(ghosts.rglob('*104.983s_057f981.rkg'))
    initial = check(source,104983,entry_offset_ms)
    for suffix in (961,937):
        check(next(ghosts.glob(f'*44s{suffix}*.rkg')),104000+suffix,entry_offset_ms)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)/'run'
        args = SimpleNamespace(seed=27,workers=2,passes=1,samples=32,last=80,limit=4,
                               wide=False,dedup='diverse',effort='quick',beam=4,seconds=10)
        def stage(cfg,budget):
            cfg.mode = budget.stage = 'refine'
            # Use the deterministic last window, independent of adaptive scheduling.
            cfg.seed = 27
            prior = budget.sections; budget.sections = None
            try:
                optimizer.run(cfg,budget)
            finally:
                budget.sections = prior
            budget.offer(source,104983,initial)
            raise Deadline
        continuous.run(args,folder,source,stage)
        history = json.loads((folder/'checkpoint.json').read_text())['history']
        assert len(history)==2 and history[-1]['ms']==104983
        exact = check(next(folder.glob('*-best.rkg')),104983,entry_offset_ms)
        assert exact == history[-1]['exact_ms'] < initial
        def stop(cfg,budget):
            assert budget.exact_ms == exact
            raise Deadline
        continuous.run(args,folder,None,stop)
        verify(next(folder.glob('*-best.rkg')),104983,exact)
        print('Retained and resumed gain in ms',initial-exact)

if __name__=='__main__':
    run(Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko'))

