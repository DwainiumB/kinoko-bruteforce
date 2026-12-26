from pathlib import Path
from recover import verify,parse_rkg,GO_FRAME
import csv
seed=Path('start-68706.rkg')
start=verify(seed,68706)
for log in sorted(Path('.').glob('*/log.csv')):
    rows=list(csv.DictReader(log.open()))
    print(log,len(rows),sum(int(r['direct']) for r in rows),sum(int(r['recovered']) for r in rows),rows[-1]['elapsed_s'])
    for r in rows:
        if not r['accepted']:continue
        t=int(r['best_ms'])
        p=log.parent/f'best-{t}.rkg'
        assert parse_rkg(p.read_bytes())['timeMs']==t
        f=verify(p,t)
        assert f[:GO_FRAME]==start[:GO_FRAME]
        diffs=[i for i,(a,b) in enumerate(zip(start,f)) if a!=b]
        print(p,len(diffs),min(diffs),max(diffs),r['accepted'],r['edit_alone_ms'])
