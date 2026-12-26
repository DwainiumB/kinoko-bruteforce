"""Short standalone WGM tests plus independent scoring of retained RKG files."""
import csv
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from optimizer import run
from refine import parse_rkg
from test_exact import check


def test(root,folder):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms
    g=root/'samples/tracks/warios-gold-mine/ghosts'
    paths=[next(g.rglob('*104.983s_057f981.rkg'))]
    paths.extend(next(g.glob(f'*44s{s}*.rkg')) for s in (961,937))
    for source in paths:
        ms=parse_rkg(source.read_bytes())['timeMs']
        before=check(source,ms,entry_offset_ms)
        out=folder/str(ms)
        cfg=SimpleNamespace(inputs=[str(source)],mode='rolling',seed=27,workers=4,
            last=560,limit=8,samples=32,passes=1,wide=False,out=out)
        run(cfg)
        with (out/'rolling'/'rolling.csv').open() as fp:
            rows=list(csv.DictReader(fp))
        assert rows[0]['objective']=='gate' and rows[-1]['objective']=='finish'
        assert any(r['objective']=='finish-proof' for r in rows)
        assert all(int(r['kept_until'])==int(t['start'])==int(r['start'])+60
                   for r,t in zip(rows,rows[1:]))
        assert all(float(r['proof_ms'])>0 for r in rows if r['action']=='commit')
        assert all(int(r['proof_to'])>int(r['gate']) for r in rows[:-1])
        assert all(float(r['best_exact_ms'])>=float(t['best_exact_ms'])
                   for r,t in zip(rows,rows[1:]))
        saved=next(out.glob('*-best.rkg'))
        final=parse_rkg(saved.read_bytes())['timeMs']
        after=check(saved,final,entry_offset_ms)
        assert (final,after)<=(ms,before) and after==float(rows[-1]['best_exact_ms'])
        assert float(rows[-1]['proof_ms'])>=0 or any(r['accepted']=='True' for r in rows)
        print(ms,len(rows),'windows',sum(r['action']=='commit' for r in rows),
              'positive proofs',sum(int(r['evaluations']) for r in rows),'evaluations',before-after,'ms saved')


    # Controlled retention fixture: offer the known single-frame WGM edit
    # in the terminal window. This is not a naturally discovered search win.
    def known_edit(parent,rng,explore):
        variant=parent.copy()
        x=variant[-63:-62,1].view(np.float32)
        x[:]=(np.rint(x*7)+1)/7
        return variant

    fixture=folder/'retention'
    cfg=SimpleNamespace(inputs=[str(paths[0])],mode='rolling',seed=27,workers=2,
                        last=120,limit=8,samples=4,passes=1,wide=False,out=fixture,
                        islands=1,island_size=4,generations=1)
    with patch('islands.mutate',known_edit):
        run(cfg)
    assert check(next(fixture.glob('*-best.rkg')),104983,entry_offset_ms)==104982.81438732147
    print('Controlled rolling retention passed')


if __name__=='__main__':
    root=Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko')
    if len(sys.argv)>2:
        test(root,Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as d:
            test(root,Path(d))
