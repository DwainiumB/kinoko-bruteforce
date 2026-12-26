"""Short real worker tests, including a cooperative stop and a timed restart."""
import csv,json,sys,subprocess,tempfile,time
from pathlib import Path
from refine import verify

def main():
    with tempfile.TemporaryDirectory(dir="runs") as scratch:
        root=Path(scratch)/"test"
        cmd=[sys.executable,"-B","optimizer.py"]
        src="suite-inputs/ryf-rta-0-58-648.rkg"
        p=subprocess.Popen(cmd+[src,"--mode","continuous","--out",str(root),"--workers","4","--seed","3"])
        try:
            start=time.monotonic()
            while time.monotonic()-start<10 and p.poll() is None:
                time.sleep(.2)
                if (root/'sections.csv').exists() and (root/'sections.csv').stat().st_size>150: break
            assert p.poll() is None
            (root/'STOP').touch()
            assert p.wait(timeout=10)==0
        finally:
            if p.poll() is None:
                (root/'STOP').touch()
                p.wait(timeout=10)
        def read():
            s=json.loads((root/'checkpoint.json').read_text())
            verify(next(root.glob('*-best.rkg')),s['history'][-1]['ms'])
            return s
        before=read()
        (root/'STOP').unlink()
        subprocess.run(cmd+['--resume',str(root),'--seconds','4'],check=True,timeout=15)
        after=read()
        assert before['options']==after['options']
        assert after['history'][:len(before['history'])]==before['history']
        assert after['frames']>before['frames'] and after['seconds']>before['seconds']
        assert after['sections']['turn']>before['sections']['turn']>0
        calls=list(csv.DictReader((root/'allocation.csv').open()))
        assert [int(r['step']) for r in calls]==list(range(1,len(calls)+1))
        assert not list(root.glob('stage-*'))
        print('Stop, restart, statistics, log continuity and verification passed')
if __name__=='__main__':main()
