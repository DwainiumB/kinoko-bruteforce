"""WGM finish regression. Run test_gates.py separately for the three ghost checks."""
import csv
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import recover
from test_exact import check


def run(root,folder):
    sys.path.append(str(root/'tools'))
    from game_split import entry_offset_ms
    source=next((root/'samples/tracks/warios-gold-mine/ghosts').rglob('*104.983s_057f981.rkg'))
    initial=check(source,104983,entry_offset_ms)
    def trial(label,count,workers):
        out=folder/label
        saved=recover.run(SimpleNamespace(ghost=source,out=out,workers=workers,seed=27,
            samples=4,last=80,passes=1,limit=8,no_recovery=False,wide=False,
            islands=count,island_size=8,generations=5))
        with (out/'log.csv').open() as fp:
            row=next(csv.DictReader(fp))
        if count:
            assert row['accepted']=='island' and row['island_objective']=='finish'
            assert 0<int(row['island_evaluations'])<=count*8*5
            assert int(row['crossovers'])>0
        else:
            assert row['island_objective']=='off' and int(row['island_evaluations'])==0
        exact=check(saved,104983,entry_offset_ms)
        assert exact==float(row['exact_ms'])
        return exact,saved.read_bytes()

    control,_=trial('off',0,2)
    winner=trial('on',4,4)
    assert winner[0]<control<=initial
    assert trial('repeat',4,2)==winner
    print('Reproducible island gain vs control (ms)',control-winner[0])


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        run(Path(sys.argv[1] if len(sys.argv)>1 else 'D:/Kinoko'),Path(folder))
