"""Equal-time, fixed-worker benchmark of the unified Kinoko optimizer."""
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime
from contextlib import redirect_stdout
from time import perf_counter
import argparse, csv, hashlib, json, random, shutil, sys, traceback
import optimizer
import adaptive
from contextlib import ExitStack
from cpu_engine import CpuEngine, search_session
import islands
import rolling
import driving
from refine import verified_input,verify
from names import COURSES, VEHICLES, CHARACTERS
from rkg import parse_rkg

ROOT=Path(__file__).resolve().parent

class Deadline(Exception):
    pass

class Budget:
    def __init__(self, seconds, ghost, ms, exact_ms):
        self.exact_ms=exact_ms
        self.frames=0
        self.path,self.ms=ghost,ms
        self.stage=self.winner="input"
        self.start=perf_counter()
        self.end=self.start+seconds

    def check(self):
        if perf_counter()>=self.end:
            raise Deadline

    def offer(self,path,ms,exact_ms):
        self.check()
        if (ms,exact_ms)<(self.ms,self.exact_ms):
            self.exact_ms=exact_ms
            self.path,self.ms,self.winner=path,ms,self.stage

def trial(a, folder, ghost, ms, seed, mode):
    folder.mkdir()
    cycles=0
    with ExitStack() as stack, (folder/'search.log').open('x') as log, redirect_stdout(log):
        if mode == 'adaptive':
            planner = adaptive.Allocator()
            fp = stack.enter_context((folder/'allocation.csv').open('x', newline=''))
            writer = adaptive.trace(fp)
        stack.enter_context(search_session())
        initial=verified_input(ghost,ms).exact_ms
        budget=Budget(a.seconds,ghost,ms,initial)
        if mode == 'adaptive':
            from sections import Sections
            budget.sections = Sections(stack.enter_context((folder/'sections.csv').open('x',newline='')))
        CpuEngine.budget=budget
        try:
            while True:
                budget.check()
                config=SimpleNamespace(inputs=[str(budget.path)],mode=mode,effort='quick',
                    top_ghosts=1,beam=a.beam,workers=a.workers,passes=getattr(a,"passes",None) or 1,samples=a.samples,
                    seed=seed+cycles*100003,wide=a.wide,gates=getattr(a,"gates",True),physics=getattr(a,"physics",True),**rolling.options(a),**islands.options(a),limit=a.limit,last=getattr(a,"last",0),dedup=a.dedup,
                    out=folder/f'cycle-{cycles}')
                if mode == 'adaptive':
                    config.seed = seed
                    adaptive.execute(config,budget,planner,writer,optimizer.run)
                    fp.flush()
                else:
                    optimizer.run(config,budget)
                cycles+=1
        except Deadline:
            pass
        finally:
            CpuEngine.budget=None
    elapsed=perf_counter()-budget.start
    final=folder/'verified.rkg'
    shutil.copyfile(budget.path,final)
    verify(final,budget.ms,budget.exact_ms)
    return dict(input_exact_ms=initial,finish_exact_ms=budget.exact_ms,saved_exact_ms=initial-budget.exact_ms,
                finish_ms=budget.ms,saved_ms=ms-budget.ms,winning_stage=budget.winner,
                cutoff_stage=budget.stage,cycles=cycles,elapsed_s=round(elapsed,4),
                frames=budget.frames,verified=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cases',type=Path,default=ROOT/'suite-inputs')
    ap.add_argument('--out',type=Path,default=ROOT/'runs'/datetime.now().strftime('suite-%Y%m%d-%H%M%S-%f'))
    ap.add_argument('--seconds',type=float,default=12)
    ap.add_argument('--seeds',type=int,nargs='+',default=[0,1])
    ap.add_argument('--modes',nargs='+',choices=['auto','beam','refine','recovery','rolling','adaptive'],default=['auto'])
    ap.add_argument('--dedup',choices=['legacy','diverse'],default='diverse')
    ap.add_argument('--wide',action='store_true')
    for k,v in dict(workers=16,beam=16,samples=12,limit=8).items():
        ap.add_argument('--'+k,type=int,default=v)
    islands.arguments(ap)
    rolling.arguments(ap)
    driving.arguments(ap)
    a=ap.parse_args()
    islands.validate(ap,a)
    rolling.validate(ap,a)
    if not 0<a.seconds<float('inf') or min(a.seeds)<0 or min(a.workers,a.beam,a.samples,a.limit)<1:
        ap.error('Use positive budgets and nonnegative seeds')
    if len(set(a.seeds))!=len(a.seeds) or len(set(a.modes))!=len(a.modes): ap.error('Duplicate mode or seed')
    cases=sorted(a.cases.resolve().glob('*.rkg'))
    if not cases: ap.error('No .rkg files in case folder')
    a.out=a.out.resolve()
    a.out.mkdir(parents=True,exist_ok=False)
    print(a.out,flush=True)
    fingerprints={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
                  [*cases,*ROOT.glob('*.py'),ROOT/'worker'/'ksw.exe']}
    (a.out/'config.json').write_text(json.dumps(dict(args=vars(a),sha256=fingerprints),default=str,indent=2))
    ready={}
    for p in cases:
        h=parse_rkg(p.read_bytes())
        if h['driftAuto'] or h['laps']!=3 or not h['timeMs']: raise ValueError(f'Unsupported input {p}')
        verify(p,h['timeMs'])
        ready[p]=dict(case=p.stem,track=COURSES[h['course']],vehicle=VEHICLES[h['vehicle']],
                      character=CHARACTERS[h['character']],input_ms=h['timeMs'])
    jobs=[(p,s,m) for s in a.seeds for p in cases for m in a.modes]
    random.Random(42).shuffle(jobs)
    results=[]
    fields='case track vehicle character input_ms seed mode workers budget_s finish_ms saved_ms input_exact_ms finish_exact_ms saved_exact_ms winning_stage cutoff_stage cycles elapsed_s frames verified error'.split()
    with (a.out/'results.csv').open('x',newline='') as fp:
        writer=csv.DictWriter(fp,fieldnames=fields)
        writer.writeheader()
        for i,(p,s,m) in enumerate(jobs,1):
            row=dict(ready[p],seed=s,mode=m,workers=a.workers,budget_s=a.seconds)
            folder=a.out/f'{p.stem}-{m}-{s}'
            try:
                row.update(trial(a,folder,p,row['input_ms'],s,m))
            except (Exception,SystemExit) as e:
                row.update(verified=False,error=str(e))
                (folder/'failure.txt').write_text(traceback.format_exc())
            writer.writerow(row)
            fp.flush()
            results.append(row)
            print(i,len(jobs),folder.name,row.get('saved_ms'),row.get('cutoff_stage'),row.get('error',''),flush=True)
    from suite_report import summarize
    if any(r['verified'] for r in results): summarize(a.out)
    if any(not r['verified'] for r in results):sys.exit('Incomplete suite. See failure.txt in failed trials.')

if __name__=='__main__': main()
