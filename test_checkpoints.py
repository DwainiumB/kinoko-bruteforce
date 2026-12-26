"""Compare intermediate events with Claude's float32 timing routine on WGM."""
import sys
from pathlib import Path
import numpy as np
from checkpoints import events, lead
from refine import CpuEngine, decode_rkg, raw_block, simulate, verify, parse_rkg
from gates import crossing
from test_exact import check


def run(root):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms,rkg_splits
    g=root/'samples/tracks/warios-gold-mine/ghosts'
    paths=[next(g.rglob('*104.983s_057f981.rkg'))]
    paths.extend(next(g.glob(f'*44s{s}*.rkg')) for s in (961,937))
    for path in paths:
        ms=parse_rkg(path.read_bytes())['timeMs']
        exact=check(path,ms,entry_offset_ms)
        c,k,v,_=decode_rkg(str(path))
        frames=verify(path,ms,exact)
        raw=raw_block(frames)
        with CpuEngine(c,k,v,workers=1) as eng:
            lines=eng.checkpoint_lines()
            ref=simulate(eng,-1,raw[None])[0].copy()
            records=events(ref)
            assert records==frames.checkpoints and len(records)>100
            laps=[]
            for lap,cp,i,stamp in records:
                delta,offset=entry_offset_ms(*ref[i-2:i][:,[2,4]].astype(np.float32),*lines[cp])
                assert 0<offset<=1000/59.94+1e-5
                assert ref[i,1]+offset==stamp,(lap,cp,i,stamp,offset)
                if cp==0 and lap>1:
                    laps.append(int(ref[i,1])+delta)
            assert len(laps)==2
            splits=np.diff([0,*laps,ms]).tolist()
            print(ms,len(records),'exact matches, splits',splits,'RKG',rkg_splits(path))
            assert splits==rkg_splits(path)
            # Check a crossing on the first row after restoring a snapshot.
            eng.make_slots(1)
            for lap in (1,2,3):
                i=next(frame for l,cp,frame,_ in records if l==lap and cp==3)
                simulate(eng,-1,raw[None,:i],0)
                single=simulate(eng,0,raw[None,i:i+1])[0,0]
                assert np.array_equal(single,ref[i])
                # Same trajectory, change event time only. The gate must consume it.
                sample=np.repeat(ref[None,i-10:i+10],3,axis=0)
                sample[0,10,19]-=.125
                sample[1,10,18]+=65536
                sample[2,10,18]=0
                scores,_=crossing(sample,ref[i-10:i+10],9)
                assert scores[0]==.125 and np.isneginf(scores[1:]).all(),scores
    print('Snapshot and checkpoint ranking checks passed')


if __name__=='__main__':
    run(Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko'))
