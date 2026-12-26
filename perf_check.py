"""Small fixed-work performance check. psutil is used only by this script."""
import argparse, cProfile, hashlib, json, pstats, time, contextlib
from pathlib import Path
from collections import Counter
from types import SimpleNamespace
import psutil
import optimizer
from cpu_engine import CpuEngine

from rkg import parse_rkg

def measure(folder, mode, profile, workers):
    src=Path('suite-inputs/ryf-rta-0-58-648.rkg')
    args=SimpleNamespace(inputs=[str(src)],mode=mode,effort='quick',top_ghosts=1,beam=16,workers=workers,
        passes=1,samples=12,seed=0,wide=False,limit=8,last=0,dedup='diverse',out=folder/mode)
    class Meter:
        frames=0
        def check(self): pass
        def offer(self,*a):pass
    meter=Meter()
    tally=Counter()
    orig,close=CpuEngine.run,CpuEngine.close
    def sample(e,n,*a,**kw):
        last=e.engine_seconds
        r=orig(e,n,*a,**kw)
        key='solo' if n==1 else 'jobs'+str(n) if n<=32 else 'large'
        tally[key]+=e.engine_seconds-last
        tally[key+' calls']+=1
        return r
    def done(e):
        for p in e.procs:
            t=psutil.Process(p.pid).cpu_times()
            tally['cpu']+=t.user+t.system
        return close(e)
    CpuEngine.run=sample;CpuEngine.close=done;CpuEngine.budget=meter
    pr=cProfile.Profile()
    try:
        with (folder/(mode+'.log')).open('w') as log, contextlib.redirect_stdout(log):
            start=time.perf_counter();cpu=time.process_time()
            if profile:pr.enable()
            optimizer.run(args,meter)
            if profile:pr.disable()
            elapsed=time.perf_counter()-start
            host=time.process_time()-cpu
    finally:
        CpuEngine.run=orig;CpuEngine.close=close;CpuEngine.budget=None
    if profile:
        with (folder/(mode+'.txt')).open('w') as fp:
            pstats.Stats(pr,stream=fp).strip_dirs().sort_stats('tottime').print_stats(28)
    best=next((folder/mode).glob('*-best.rkg')).read_bytes()
    result=dict(mode=mode,elapsed=elapsed,host_cpu=host,worker_cpu=tally['cpu'],avg_worker_cores=tally['cpu']/elapsed,
        frames=meter.frames,sha256=hashlib.sha256(best).hexdigest(),ms=parse_rkg(best)['timeMs'],batches=dict(tally))
    print(mode,round(elapsed,3),'host',round(host,3),'cores',round(tally['cpu']/elapsed,2),meter.frames,result['ms'],flush=True)
    return result

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('folder',type=Path)
    ap.add_argument('--profile',action='store_true')
    ap.add_argument('--workers',type=int,default=16)
    ap.add_argument('--modes',nargs='+',default=['beam','refine','recovery'])
    a=ap.parse_args()
    a.folder.mkdir(parents=True)
    results=[measure(a.folder,m,a.profile,a.workers) for m in a.modes]
    (a.folder/'metrics.json').write_text(json.dumps(results,indent=2))

