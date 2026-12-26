"""Short synthetic gate checks plus real WGM recovery and reference replay."""
import csv
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from gates import AFTER, FRAME_MS, evaluate
from test_exact import check
from refine import parse_rkg
import recover


def planes():
    ref = np.zeros((90,20))
    ref[:,2] = np.arange(len(ref))*80
    ref[:,8] = 1
    rows = np.repeat(ref[None],8,axis=0)
    rows[1:,:,2] += 20
    gate = 25
    rows[2,gate+AFTER-8:,2] -= 40  # loses lead on unchanged inputs
    rows[3,:,4] += 800              # misses the line
    rows[4,:,13] = 1<<14           # respawn
    rows[5,:,10] = 1               # wrong drift
    rows[6,:,2] += 1000            # already past the plane
    rows[7,:,15] = 1               # different item count
    score,first,second = evaluate(rows,ref,gate)
    assert np.allclose(score[:2],[0,FRAME_MS/4])
    assert first[2]>0 and second[2]<0
    assert (score[2:]<0).all()
    assert np.isneginf(evaluate(rows,np.zeros_like(ref),gate)[0]).all()


def run(root,out):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms
    ghosts = root/'samples/tracks/warios-gold-mine/ghosts'
    paths = [next(ghosts.rglob('*104.983s_057f981.rkg'))]
    paths.extend(next(ghosts.glob(f'*44s{s}*.rkg')) for s in (961,937))
    total = 0
    for path in paths:
        ms = parse_rkg(path.read_bytes())['timeMs']
        initial = check(path,ms,entry_offset_ms)
        folder = out/str(ms)
        options = SimpleNamespace(ghost=path,out=folder,workers=4,seed=27,passes=1,
                                  samples=32,last=560,limit=8,no_recovery=False,wide=False)
        saved = recover.run(options)
        final_ms = parse_rkg(saved.read_bytes())['timeMs']
        exact = check(saved,final_ms,entry_offset_ms)
        assert (final_ms,exact)<=(ms,initial)
        with (folder/'log.csv').open() as fp:
            logs = list(csv.DictReader(fp))
        trials = sum(int(row['gate_trials']) for row in logs)
        passed = [row for row in logs if int(row['gate_passed'])]
        assert trials>0
        assert all(min(float(row['gate_lead_ms']),float(row['after_lead_ms']))>0 for row in passed)
        count = sum(int(row['gate_passed']) for row in passed)
        total += count
        print(ms,'trials',trials,'forwarded',count,'gate wins',sum(row['accepted']=='gate' for row in logs),'saved ms',initial-exact)
    assert total>0


if __name__=='__main__':
    planes()
    root = Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko')
    if len(sys.argv)>2:
        run(root,Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as folder:
            run(root,Path(folder))
