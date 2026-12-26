"""Short Beam phase timers and optional deterministic step fingerprints."""
import argparse, contextlib, hashlib, json, time
from pathlib import Path
import numpy as np
import cpu_beam as b

def measure(folder,label,source,width,extra,a):
    counts=dict(steps=0,children=0,build=0.,select=0.,score=0.,engine=0.)
    trace=[]
    original=b.Search.expand,b.Search.select,b.Search.run_fixed
    def expand(s,*args):
        if not counts['steps']:counts['start']=time.perf_counter()
        ex=original[0](s,*args)
        counts['build']=s.t_build
        counts['score']=s.t_score
        counts['steps']+=1
        counts['children']+=len(ex['specs'])
        return ex
    def fixed(s,parents,raw,*args,**kwargs):
        if a.trace:
            d=hashlib.sha256(raw.tobytes())
            d.update(np.asarray(parents,dtype=np.int32).tobytes())
            trace.append(d.hexdigest())
        result=original[2](s,parents,raw,*args,**kwargs)
        counts['engine']=s.eng.engine_seconds
        counts['end']=time.perf_counter()
        return result
    def select(s,nodes,ex):
        start=time.perf_counter()
        keep=original[1](s,nodes,ex)
        counts['select']+=time.perf_counter()-start
        if a.trace:
            meta=[(int(i),label) for i,label in ex['specs']]
            trace.append(hashlib.sha256(repr((meta,list(map(int,keep)))).encode()).hexdigest())
        return keep
    b.Search.expand,b.Search.select,b.Search.run_fixed=expand,select,fixed
    file=folder/(label+'.rkg')
    cmd=[source,'--beam',str(width),'--workers','16','--top-ghosts','3','--seed',str(a.seed),'--out',str(file),*extra]
    if a.backend:cmd+=['--beam-backend',a.backend]
    try:
        with file.with_suffix('.log').open('x') as fp, contextlib.redirect_stdout(fp):
            start=time.perf_counter()
            if b.main(cmd)!=0: raise RuntimeError('Beam search failed')
            counts['total']=time.perf_counter()-start
    finally:
        b.Search.expand,b.Search.select,b.Search.run_fixed=original
    counts['search']=counts.pop('end')-counts.pop('start')
    counts['rkg']=hashlib.sha256(file.read_bytes()).hexdigest()
    if trace: file.with_suffix('.trace').write_text('\n'.join(trace))
    print(label,{k:round(v,4) if isinstance(v,float) else v for k,v in counts.items()},flush=True)
    return counts

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('out',type=Path)
    p.add_argument('--backend')
    p.add_argument('--seed',type=int,default=1)
    p.add_argument('--trace',action='store_true')
    p.add_argument('--legacy',action='store_true')
    a=p.parse_args()
    a.out.mkdir(parents=True)
    data={}
    for case,src,width in [('single','suite-inputs/ryf-rta-0-58-648.rkg',16),('multi','ghosts',32)]:
        data[case]=measure(a.out,case,src,width,['--dedup','legacy'] if a.legacy else [],a)
    (a.out/'metrics.json').write_text(json.dumps(data,indent=2))

