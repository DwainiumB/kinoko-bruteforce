"""Short paired WGM searches and action checks with actual Kinoko vehicle profiles."""
import csv
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import numpy as np

import driving
from refine import CpuEngine, parse_rkg, raw_block
from test_exact import check
from optimizer import run


def vehicles():
    raw=raw_block([(5,0,0.,0.)]*60)
    rows=np.zeros((60,20))
    rows[:,driving.FLAGS]=driving.GROUND
    rows[:,driving.SPEED]=80
    rows[8:14,driving.FLAGS]+=driving.HOP
    raw[8:28,0]|=10
    rows[14:28,driving.FLAGS]+=driving.DRIFT
    rows[14:28,driving.HOP_X]=-1
    rows[14:21,driving.STATE]=1
    rows[14:21,driving.MT]=265
    rows[21:28,driving.STATE]=2
    rows[21:28,driving.MT]=270
    rows[21:28,driving.SMT]=295
    rows[32:40,driving.FLAGS]=driving.PAD
    rows[44:48,driving.FLAGS]+=driving.WHEELIE
    raw[44:48,1]=np.float32(1).view(np.int32)
    for number,kind in ((2,0),(20,1),(23,2)):
        with CpuEngine(7,22,number,workers=1) as e:
            vehicle=e.vehicle_stats
        assert vehicle.drift==kind
        actions=driving.proposals(vehicle,raw,rows,32)
        names={k for k,_ in actions}
        assert {'mt','hop','trick','pitch','landing'}<=names
        assert ('wheelie' in names)==vehicle.bike and ('cancel' in names)==vehicle.bike
        assert ('smt' in names)==(kind==0)
        assert driving.charge(vehicle,rows[14])==('mt',2)
        for label,patch in actions:
            assert np.array_equal(patch[:,0]&5,raw[:,0]&5)
            assert np.all(abs(patch[:,1:3].view(np.float32))<=1)
            assert np.all((patch[:,3]>=0)&(patch[:,3]<=4))
        hop=next(p for k,p in actions if k=='hop')
        assert np.flatnonzero(hop[:,0]&8)[0]==(7 if kind==2 else 6)
        beam=driving.beam_child(vehicle,rows[14],raw,10)
        assert beam[0,1].view(np.float32)==np.float32(3/7)
        assert np.array_equal(beam[10:],raw[10:])
        print(number,vehicle,sorted(names))


def paired(root,out):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms
    g=root/'samples/tracks/warios-gold-mine/ghosts'
    paths=[next(g.rglob('*104.983s_057f981.rkg'))]
    paths.extend(next(g.glob(f'*44s{s}*.rkg')) for s in (961,937))
    for source in paths:
        ms=parse_rkg(source.read_bytes())['timeMs']
        initial=check(source,ms,entry_offset_ms)
        results=[]
        for enabled in (False,True):
            folder=out/(str(ms)+('-on' if enabled else '-off'))
            cfg=SimpleNamespace(inputs=[str(source)],mode='recovery',seed=27,workers=4,
                                last=320,limit=8,samples=32,passes=1,wide=False,out=folder,physics=enabled)
            run(cfg)
            saved=next(folder.glob('*-best.rkg'))
            final=parse_rkg(saved.read_bytes())['timeMs']
            exact=check(saved,final,entry_offset_ms)
            assert (final,exact)<=(ms,initial)
            with (folder/'recovery/log.csv').open() as fp:
                logs=list(csv.DictReader(fp))
            count=sum(int(row['physics_count']) for row in logs)
            assert (count>0)==enabled
            results.append(exact)
        print('Paired',ms,'direct guided candidates',count,'off/on gains',initial-results[0],initial-results[1])


if __name__=='__main__':
    vehicles()
    root=Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko')
    if len(sys.argv)>2:
        paired(root,Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as folder:
            paired(root,Path(folder))
