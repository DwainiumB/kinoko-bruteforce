"""Recover the racing line after local edits, then validate the entire suffix."""
from refine import best_name,simulate,finish,verify,verified_input,proposals
from cpu_engine import search_engine
import islands
from candidate_cache import Window
import driving
import rolling
from itertools import chain
from gates import rejoin
import pulse
from cpu_beam import CpuEngine, raw_block, tuples, clock, parse_rkg, GO_FRAME, encode_rkg
from cpu_beam import PXI,PZI,PYI,QXI,SI,fwd
from pathlib import Path
import numpy as np
import time, random, argparse, csv

def deviation(rows, ref):
    # Use the tangent of the recorded path, including while drifting.
    dx,dz = ref[-1,[PXI,PZI]]-ref[-6,[PXI,PZI]]
    norm=max(np.hypot(dx,dz),1e-8)
    x,z=dx/norm,dz/norm
    end=rows[:,-1]
    err=end-ref[-1]
    lateral=err[:,PXI]*z-err[:,PZI]*x
    hx,hz=fwd(*end[:,QXI:QXI+4].T)
    rx,rz=fwd(*ref[-1,QXI:QXI+4])
    # Compare where a kart pointed this way would be two thousand units ahead.
    return np.sqrt(lateral**2+err[:,PYI]**2+2000**2*((hx-rx)**2+(hz-rz)**2)
                   +(5*err[:,SI])**2)

def save_prefixes(eng,ids,parents,dests,begin,end,stride):
    """Advance distinct edit prefixes, with a barrier before their children."""
    jobs=eng.jobs(len(ids))
    jobs['parent']=parents
    jobs['dest']=dests
    jobs['frames']=end-begin
    jobs['in_ofs']=ids*stride+begin
    jobs['row_ofs']=np.arange(len(ids))
    jobs['row_mode']=1
    eng.run(len(ids),balance=True)


def share_delays(eng,cut,owner,delays,skip,parents,k,horizon,wide):
    """Branch from pulse zero only before the first differing stick word."""
    bank=33+len(cut)
    anchors=[]
    # Prefer the middle of the delay range when scratch slots are scarce.
    # All anchors run from their edit snapshot in a single independent batch.
    for delay in ((32,64,16,48,8) if wide else (13,)):
        end=cut+delay
        gain=end[owner]-skip
        use=(delays>=delay)&(gain>0)
        # Charge the full cost of building the anchor. Later choices must
        # save additional frames beyond the anchors already selected.
        net=np.bincount(owner[use],weights=gain[use],minlength=len(cut))-delay
        selected=np.flatnonzero((cut>0)&(end<horizon)&(net>=24))
        free=eng.slots-bank
        if len(selected)>free:
            selected=selected[np.argsort(-net[selected],kind='stable')[:free]]
        if not len(selected):
            continue
        lookup=np.full(len(cut),-1,np.int32)
        lookup[selected]=bank+np.arange(len(selected))
        use&=lookup[owner]>=0
        skip[use]=end[owner[use]]
        parents[use]=lookup[owner[use]]
        anchors.append((selected,end[selected]))
        bank+=len(selected)
        if bank==eng.slots:
            break
    if anchors:
        ids,ends=map(np.concatenate,zip(*anchors))
        save_prefixes(eng,ids,33+ids,np.arange(33+len(cut),bank),
                      cut[ids],ends,k*horizon)


def recover(eng,tail,edits,ref,limit,wide=False,zero=None):
    """Roll out steering pulses starting after the last modified input."""
    horizon=len(ref)
    changed=np.any(edits!=tail[None,:edits.shape[1]],axis=2)
    starts=changed.shape[1]-np.argmax(changed[:,::-1],axis=1)
    ids=np.flatnonzero(changed.any(axis=1)&(starts<horizon-6))
    if not len(ids): return
    # Pulse zero remains the unmodified comparison.
    k=len(pulse.table(wide))
    size=min(len(eng.inputs)//(k*horizon),eng.jobs_cap//k)
    # Extra slots are disjoint from PrefixCache's window and 32 anchors.
    # The original worker path remains available for smaller engine pools.
    scratch=max(0,min(31,eng.slots-33))
    if scratch:
        size=min(size,scratch)
    kept=[]
    for part in range(0,len(ids),size):
        ix=ids[part:part+size]
        group=eng.inputs[:len(ix)*k*horizon].reshape(len(ix),k,horizon,4)
        inverse,offsets_used,delays=pulse.generate(
            group,tail[:horizon],edits[ix],starts[ix],wide,zero is not None)
        # Only first occurrences need work. All aliases recover their original
        # score positions before the unchanged ranking and tie-breaking steps.
        owner=offsets_used//k
        counts=np.bincount(owner,minlength=len(ix))
        cut=np.zeros(len(ix),np.int32)
        shared=np.flatnonzero((starts[ix]*np.maximum(counts-1,0)>=24)&(counts>1)) if scratch else []
        if len(shared):
            cut[shared]=starts[ix[shared]]
            save_prefixes(eng,shared,0,33+shared,0,cut[shared],k*horizon)
        skip=cut[owner]
        parents=np.where(skip,33+owner,0)
        if len(shared) and eng.slots>33+len(ix):
            share_delays(eng,cut,owner,delays,skip,parents,k,horizon,wide)
        jobs=eng.jobs(len(offsets_used))
        jobs['parent'],jobs['dest'],jobs['frames']=parents,-1,horizon-skip
        jobs['in_ofs']=offsets_used*horizon+skip
        jobs['row_ofs']=np.arange(len(jobs))
        jobs['row_mode']=1
        eng.run(len(jobs),balance=True)
        values=deviation(eng.rows[:len(jobs),None,:],ref)
        baseline=deviation(zero[ix,None,:],ref) if zero is not None else values[inverse[:,0]]
        score=np.broadcast_to(baseline[:,None],inverse.shape).copy()
        active=inverse>=0
        score[active]=values[inverse[active]]
        order=np.argsort(score,axis=1)[:,:12 if wide else 1]
        for i in range(len(ix)):
            distinct=set()
            for j in order[i]:
                if not j or score[i,0]-score[i,j]<=0.01: break
                # Buttons, tricks and Y are fixed within an edit. The exact
                # duplicate map already identifies equal X sequences.
                key=inverse[i,j]
                if key in distinct: continue
                distinct.add(key)
                kept.append((ix[i],group[i,j],score[i,0],score[i,j]))
        # Stable top-k across batches. Own only the shortlisted inputs
        # before the next worker batch overwrites the shared input buffer.
        kept.sort(key=lambda r:r[3]-0.1*min(100,r[2]-r[3]))
        kept=[(idx,patch if patch.flags.owndata else patch.copy(),before,after)
              for idx,patch,before,after in kept[:limit]]
    yield from kept

def timing(f,lo,hi):
    # Move an entire input channel around a transition, preserving the
    # original pulse length. Try item, drift, trick, or all controls together.
    base=f[lo:hi]
    seen={tuple(base)}
    for i in range(1,len(base)):
        for mask in (4,10,16,31):
            a,b=base[i-1],base[i]
            if not ((a[0]^b[0])&mask or (mask&16 and a[1]!=b[1])): continue
            for shift in (-6,-4,-3,-2,-1,1,2,3,4,6):
                out=base.copy()
                for j in range(max(0,i-9),min(len(base),i+12)):
                    src=base[max(0,min(len(base)-1,j-shift))]
                    old=base[j]
                    if mask==31: out[j]=src
                    elif mask==16: out[j]=(old[0],src[1],*old[2:])
                    else: out[j]=((old[0]&~mask)|(src[0]&mask),*old[1:])
                key=tuple(out)
                if key not in seen:
                    seen.add(key)
                    yield out

class PrefixCache:
    """Slot 0 is the window start. Slots 1..32 cache earlier race states."""
    # One edit and five delay snapshots per wide edit (18 at 252 frames).
    slots=141

    def __init__(self,n):
        self.step=max(256,(n+31)//32)
        self.valid=0

    def prepare(self,eng,raw,lo):
        anchor=lo//self.step
        while self.valid<anchor:
            i=self.valid
            simulate(eng,i or -1,raw[None,i*self.step:(i+1)*self.step],i+1)
            self.valid+=1
        simulate(eng,anchor or -1,raw[None,anchor*self.step:lo],0)

    def invalidate_after(self,lo):
        self.valid=min(self.valid,lo//self.step)


def run(a):
    h=parse_rkg(a.ghost.read_bytes())
    if h['driftAuto'] or h['laps']!=3: raise ValueError('Requires a three-lap manual ghost')
    best=h['timeMs']
    cache=getattr(a,"verified_frames",None)
    f=verified_input(a.ghost,best,cache)
    retained=a.ghost
    best=(best,f.exact_ms)
    print('Verified input',clock(best[0]),flush=True)
    combo=h['course'],h['character'],h['vehicle']
    a.out.mkdir(parents=True)
    rng=random.Random(a.seed)
    started=time.monotonic()
    legacy = getattr(a,'legacy_csv',False)
    log = 'windows.csv' if legacy else 'log.csv'
    with search_engine(*combo,workers=a.workers,slots=64) as eng,(a.out/log).open('x',newline='') as fp:
        w=csv.writer(fp)
        w.writerow('pass start end_exclusive candidates best_ms elapsed_s exact_ms'.split() if legacy else 'pass lo hi direct recovered best_ms accepted edit_alone_ms before_error after_error elapsed_s exact_ms gate_trials gate_passed gate_lead_ms after_lead_ms island_objective island_evaluations crossovers migrations restarts island_forwarded physics_count physics_types'.split())
        raw=raw_block(f)
        ref=f.trajectory
        # Size slots using the complete verification replay, even on a cold pool.
        # Keep existing pools and fit the delay anchors into available slots.
        wanted=64 if a.no_recovery or getattr(a,"rolling_only",False) else (PrefixCache.slots if a.wide else 95)
        eng.make_slots(min(eng.slots or wanted,wanted),extra=64+3*max(0,f.pages-eng.page_count))
        prefixes=PrefixCache(len(f))
        for p in range(0 if getattr(a,"rolling_only",False) else a.passes):
            width=max(32,160>>min(p,2))
            picker=getattr(getattr(a,"budget",None),"sections",None)
            if picker:
                windows=picker.windows(ref,a.last,width)
            else:
                def backwards(n):
                    for h in range(n,GO_FRAME,-width//2):
                        lo=max(GO_FRAME,h-width)
                        yield lo,h,None
                        if lo==GO_FRAME: break
                windows=backwards(len(f))
            # Let successful edits feed the next overlapping window first.
            # Revisit them on the latest verified trajectory after the pass.
            deferred=[]
            for lo,hi,meta,polish in chain(((l,h,m,False) for l,h,m in windows),deferred):
                hi=min(hi,len(f))
                if not picker:
                    lo=max(GO_FRAME,hi-width)
                    if a.last and len(f)-hi>=a.last: continue
                if hi<=lo: continue
                budget=getattr(a,"budget",None)
                def active_time():
                    return time.monotonic()-getattr(budget,"paused_seconds",0.)
                window_start=active_time()
                previous=best
                focus=None
                prefixes.prepare(eng,raw,lo)
                tail=raw[lo:]
                variants=[] if polish else list(proposals(f,lo,hi,a.samples,rng,max(1,6>>p)))
                if not polish and a.wide: variants.extend(timing(f,lo,hi))
                normal_count=len(variants)
                guided=[]
                if not polish and getattr(a,'physics',True):
                    guided=driving.proposals(eng.vehicle_stats,tail[:hi-lo],ref[lo:hi],min(12,max(2,a.samples//4)))
                    variants.extend(tuples(patch) for _,patch in guided)
                if not polish and not variants:
                    if picker:
                        picker.observe(meta,a.budget.stage,lo,hi,0,active_time()-window_start)
                    continue
                edits=raw_block(variants) if variants else raw[None,lo:hi][:0]
                horizon=min(len(tail),hi-lo+(92 if a.wide else 48))
                enabled=not a.no_recovery and getattr(a,'gates',True)
                window=Window(eng,tail,ref[lo:],horizon,enabled)
                direct=list(window.race(edits,direct=True))
                fixes=[] if polish or a.no_recovery else list(recover(eng,tail,edits,ref[lo:lo+horizon],a.limit,a.wide,window.zero))
                fixed=list(window.race(np.stack([r[1] for r in fixes]))) if fixes else []
                gates,trials=[],0
                if not polish and not a.no_recovery and getattr(a,'gates',True):
                    gates,trials=rejoin(eng,tail,ref[lo:],edits,fixes,horizon,a.limit,window)
                leads=list(gates[0][2:]) if gates else ['','']
                target=best
                info=['','','','']
                for j,t,end in direct:
                    if t<target:
                        target=t
                        candidate=(f[:lo]+variants[j]+f[hi:])[:lo+end+1]
                        label='direct' if j<normal_count else 'physics-'+guided[j-normal_count][0]
                        info=[label,t[0],'','']
                if fixes:
                    for j,t,end in fixed:
                        if t<target:
                            target=t
                            idx,patch,before,after=fixes[j]
                            candidate=(f[:lo]+tuples(patch)+f[lo+horizon:])[:lo+end+1]
                            alone=direct[idx][1][0]
                            info=['recovery',alone if alone<10**9 else 'unfinished',round(before,3),round(after,3)]
                if gates:
                    for j,t,end in window.race(np.stack([g[1] for g in gates])):
                        if t<target:
                            target=t
                            idx,patch,early,late=gates[j]
                            candidate=(f[:lo]+tuples(patch)+f[lo+len(patch):])[:lo+end+1]
                            alone=direct[idx][1][0]
                            info=['gate',alone if alone<10**9 else 'unfinished','','']
                            leads=[early,late]
                if target<best and not a.no_recovery and islands.options(a)['islands']:
                    deferred.append((lo,hi,meta,True))
                    evolved,stats=[],islands.statistics('deferred')
                else:
                    evolved,stats=islands.evolve(eng,tail,ref[lo:],edits,fixes,gates,horizon,a,
                                                 (a.seed<<48)+(p<<32)+(lo<<8),window)
                if evolved:
                    for j,t,end in window.race(np.stack(evolved)):
                        if t<target:
                            target=t
                            patch=evolved[j]
                            candidate=(f[:lo]+tuples(patch)+f[lo+len(patch):])[:lo+end+1]
                            info=['island','','','']
                if target<best:
                    if picker:
                        patch=raw_block(candidate[lo:hi])
                        changed=lo+np.flatnonzero(np.any(patch!=raw[lo:lo+len(patch)],axis=1))
                        if len(changed): focus=changed[len(changed)//2]
                    tmp=a.out/'candidate.tmp'
                    tmp.write_bytes(encode_rkg(*combo,candidate,target[0]))
                    f=verified_input(tmp,target[0],cache)
                    if f.exact_ms != target[1]:
                        raise ValueError('Exact finish changed on full replay')
                    retained=a.out/best_name(*target)
                    tmp.rename(retained)
                    if getattr(a,'budget',None) is not None:
                        a.budget.offer(retained,*target)
                    prefixes.invalidate_after(lo)
                    best=target
                    raw=raw_block(f)
                    ref=f.trajectory
                    print(p+1,lo,hi,clock(best[0]),best[1],info,flush=True)
                elapsed=round(time.monotonic()-started,2)
                if legacy:
                    w.writerow([p+1,lo,hi,len(edits),best[0],elapsed,best[1]])
                else:
                    w.writerow([p+1,lo,hi,len(edits),len(fixes),best[0],*info,elapsed,best[1],trials,len(gates),*leads,*stats.values(),len(evolved),len(guided),' '.join(name for name,_ in guided)])
                fp.flush()
                if picker and not polish:
                    picker.observe(meta,a.budget.stage,lo,hi,previous[1]-best[1],active_time()-window_start,focus)

            print('Pass',p+1,clock(best[0]),best[1],round(time.monotonic()-started,2),flush=True)

        retained=rolling.run(eng,a,combo,f,best,retained,ref,prefixes)
    return retained

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('ghost',type=Path,nargs='?',default=Path('start-68706.rkg'))
    ap.add_argument('--out',type=Path,default=Path(time.strftime('run-%Y%m%d-%H%M%S')))
    for name,default in dict(seed=2,passes=3,samples=256,workers=16,limit=64,last=0).items():
        ap.add_argument('--'+name,type=int,default=default)
    ap.add_argument('--wide',action='store_true',help='also shift input channels and try more steering corrections')
    ap.add_argument('--no-gates',dest='gates',action='store_false',help='use pulse recovery only')
    ap.add_argument('--no-recovery',action='store_true',help='benchmark the same proposals without steering recovery')
    islands.arguments(ap)
    rolling.arguments(ap)
    driving.arguments(ap)
    a=ap.parse_args()
    islands.validate(ap,a)
    rolling.validate(ap,a)
    if min(a.passes,a.samples,a.workers,a.limit)<1 or a.last<0: ap.error('Invalid search budget')
    run(a)
