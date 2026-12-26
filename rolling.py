"""Local receding-horizon search based on the step and proof loop in wgm_roll.py."""
import csv
import os
import random

import numpy as np

import islands
import driving
import checkpoints
from cpu_beam import FLI, GO_FRAME, raw_block, tuples
from gates import AFTER, RADIUS, crossing, evaluate
from cpu_beam import Search
from types import SimpleNamespace
from refine import best_name, encode_rkg, finish, simulate, verified_input


def options(a):
    return dict(rolling=getattr(a,'rolling',True), roll_step=getattr(a,'roll_step',60),
                roll_look=getattr(a,'roll_look',60))


def arguments(parser):
    parser.add_argument('--no-rolling',dest='rolling',action='store_false',
                        help='skip the forward pass after Recovery')
    parser.add_argument('--roll-step',type=int,default=60,help='frames to commit per step')
    parser.add_argument('--roll-look',type=int,default=60,help='frames of look-ahead per step')


def validate(parser,a):
    if not (8<=a.roll_step<=2048 and 8<=a.roll_look<=2048):
        parser.error('Use 8 to 2048 frames for --roll-step and --roll-look')
    if getattr(a,'mode',None)=='rolling' or 'rolling' in getattr(a,'modes',[]):
        if not a.rolling or not a.islands or not getattr(a,'gates',True):
            parser.error('Rolling mode requires islands, gates and rolling enabled')


def ground(ref,requested):
    """Prefer a stable ground crossing near the requested horizon."""
    flags=ref[:requested+154,FLI].astype(np.int64)&4
    for before,after in ((5,4),(3,2)):
        for i in range(requested,min(requested+150,len(ref)-after+1)):
            if flags[i-before:i+after].all():
                # Prefer a nearby grounded checkpoint for exact timing.
                for event in np.flatnonzero(ref[i+1:i+26,checkpoints.EVENT]>0):
                    row=i+int(event)
                    if row+after<=len(flags) and flags[row-before:row+after].all():
                        return row
                return i
    return requested


def optimize(eng,slot,ref,plan,base,gate,lock,cfg,seed):
    """Evolve only the unlocked interval. All candidates share the committed state."""
    ending=gate+AFTER+RADIUS+1>=len(base)
    span=len(base) if ending else gate+AFTER+RADIUS+1
    stop=span if ending else gate-RADIUS
    count,size=cfg['islands'],cfg['island_size']
    rngs=[random.Random(seed+i) for i in range(count)]
    groups=[]
    guided=driving.proposals(eng.vehicle_stats,plan[lock:stop],ref[lock:stop],min(12,count)) if cfg['physics'] else []
    for i,rng in enumerate(rngs):
        start=plan[lock:stop]
        pool=[start.tobytes(),base[lock:stop].tobytes()]
        while len(pool)<size:
            pool.append(islands.mutate(start,rng,i>=(count+1)//2).tobytes())
        if i<len(guided) and size>4:
            pool[-1]=guided[i][1].tobytes()
        groups.append(pool)
    stalls=[(-np.inf,0)]*count
    stats=islands.statistics('rolling')
    scores={}
    # Opt in until lower scheduling overhead translates into faster real runs.
    pipeline=os.environ.get("KINOKO_PIPELINE_ISLANDS")=="1" and eng.workers<=min(256,eng.frames_cap//span)
    logical_order={} if pipeline else None
    finishes={}
    # The proof population shares the same frozen step. Save it once in
    # the other rolling slot. State tests involving that prefix must still
    # see a respawn or early finish, so retain full simulation in those cases.
    skip=0
    if lock:
        prefix=Search.run_fixed(SimpleNamespace(eng=eng),slot,plan[None,:lock],dests=1-slot)[0]
        if not (prefix[:,0]>=4).any() and not ((prefix[:,FLI].astype(np.int64)&(1<<14))!=0).any():
            skip=lock
    batch=min(256,eng.frames_cap//span)
    def evaluate_pending(pending):
        for offset in range(0,len(pending),batch):
            part=pending[offset:offset+batch]
            raw=np.repeat(base[None,skip:span],len(part),axis=0)
            if lock and not skip:
                raw[:,:lock]=plan[:lock]
            raw[:,lock-skip:stop-skip]=np.frombuffer(b''.join(part),np.int32).reshape(len(part),-1,4)
            rows=simulate(eng,1-slot if skip else slot,raw)
            if ending:
                ms,idx=finish(rows)
                exact=rows[np.arange(len(part)),idx,19]
                rank=np.where(ms<10**9,ref[-1,19]-exact,-np.inf)
                for j in np.flatnonzero(rank>1e-8):
                    finishes[part[j]]=(int(ms[j]),float(exact[j]),int(idx[j])+skip)
            elif lock:
                rank,_,_=evaluate(rows,ref[skip:],gate-skip)
            else:
                lead,cost=crossing(rows,ref,gate)
                rank=lead-.1*cost
            # WGM may set BeforeRespawn on the very frame it awards the finish.
            bad=False if ending else ((rows[:,:,FLI].astype(np.int64)&(1<<14))!=0).any(axis=1)
            scores.update(zip(part,map(float,np.where(bad|~np.isfinite(rank),-np.inf,rank))))

    for gen in range(1,cfg['generations']+1):
        keys=dict.fromkeys(k for group in groups for k in group)
        if pipeline:
            logical_order.update(keys)
        pending=[k for k in keys if k not in scores]
        if gen==cfg['generations']:
            evaluate_pending(pending)
            break
        split=pipeline and islands.wave_split(groups,len(pending),eng.workers,gen)
        if not split:
            evaluate_pending(pending)
            groups=islands.breed(groups,{k:scores[k] for k in keys},rngs,stalls,gen,stats)
            continue

        # Each half has the original ratio of local and exploratory islands.
        # On odd generations no global champion is needed for breeding.
        children=[None]*count
        def advance(indices):
            subset=[groups[i] for i in indices]
            fitness={k:scores[k] for group in subset for k in group}
            state=[stalls[i] for i in indices]
            result=islands.breed(subset,fitness,[rngs[i] for i in indices],state,gen,stats)
            for i,pool,stall in zip(indices,result,state):
                children[i]=pool
                stalls[i]=stall

        first,second=split
        ready=dict.fromkeys(k for i in first for k in groups[i] if k not in scores)
        wave=list(dict.fromkeys([*ready,*pending]))[:eng.workers]
        evaluate_pending(wave)
        advance(first)
        tail=[k for k in pending if k not in scores]
        ahead=dict.fromkeys(k for i in first for k in children[i] if k not in scores and k not in keys)
        evaluate_pending(tail+list(ahead)[:eng.workers-len(tail)])
        advance(second)
        groups=children
    # A prefetched child may finish first but must never win a tie by doing so.
    winner=max(logical_order if pipeline else scores,key=scores.get)
    result=base.copy()
    result[:lock]=plan[:lock]
    result[lock:stop]=np.frombuffer(winner,np.int32).reshape(-1,4)
    return result,scores[winner],ending,len(scores),finishes.get(winner)


def checkpoint_label(ref,gate,ending):
    if ending:
        return 'finish'
    at=checkpoints.anchor(ref,gate,RADIUS)
    if at is None:
        return 'virtual'
    lap,cp=divmod(int(ref[at,checkpoints.EVENT])-1,checkpoints.STRIDE)
    return f'{lap}/{cp}'


def run(eng,a,combo,frames,best,retained,ref=None,prefixes=None):
    """Rolling plans are provisional. Only verified, complete races leave this function."""
    cfg=islands.options(a)
    cfg["physics"]=getattr(a,"physics",True)
    opts=options(a)
    step,look=opts['roll_step'],opts['roll_look']
    raw=raw_block(frames)
    n=len(raw)
    first=max(GO_FRAME,n-a.last) if a.last else GO_FRAME
    if (not opts['rolling'] or not cfg['islands'] or a.no_recovery or
            not getattr(a,'gates',True) or first>=n):
        return retained
    if n-first<step+look and not getattr(a,'rolling_only',False):
        return retained
    if ref is None:
        ref=simulate(eng,-1,raw[None])[0].copy()
    slot=0
    # Reuse a valid recovery anchor, then reserve slot 2 for the clean line.
    # Recovery is complete, so no prefix cache entries are needed after this.
    anchor=min(prefixes.valid,first//prefixes.step) if prefixes else 0
    start=anchor*prefixes.step if anchor else 0
    simulate(eng,anchor or -1,raw[None,start:first],slot)
    clean=first
    simulate(eng,slot,raw[None,:0],2)
    plan=raw.copy()
    proven_until=first
    with (a.out/'rolling.csv').open('x',newline='') as fp:
        log=csv.writer(fp)
        log.writerow('start kept_until gate proof_to objective search_ms proof_ms evaluations action finish_exact_ms accepted best_exact_ms gate_checkpoint proof_checkpoint'.split())
        for lo in range(first,n,step):
            tail=raw[lo:]
            local=ref[lo:]
            gate=ground(local,step+look-1)
            seed=(a.seed<<48)+(lo<<16)
            proposed,score,end,trials,finished=optimize(eng,slot,local,plan[lo:],tail,gate,0,cfg,seed)
            proof=gate
            proven=score
            if not end:
                proof=ground(local,gate+look)
                repaired,proven,at_finish,extra,finished=optimize(eng,slot,local,proposed,tail,
                                                         proof,step,cfg,seed+32768)
                trials+=extra
                proposed=repaired
            else:
                at_finish=True
            keep=min(n,lo+step)
            accepted=False
            exact=''
            if proven>1e-8:
                plan[lo:]=proposed
                action='commit'
                proven_until=n if at_finish else lo+proof+1
                # A finish objective already ran the whole suffix. A gate
                # objective still requires the full continuation.
                if finished is None:
                    rows=simulate(eng,slot,proposed[None])
                    ms,idx=finish(rows)
                    if ms[0]<10**9:
                        finished=(int(ms[0]),float(rows[0,idx[0],19]),int(idx[0]))
                if finished is not None:
                    official,exact,last=finished
                    target=(official,exact)
                    if target<best:
                        tmp=a.out/'rolling.tmp'
                        tmp.write_bytes(encode_rkg(*combo,tuples(plan[:lo+last+1]),target[0]))
                        replay=verified_input(tmp,target[0],getattr(a,'verified_frames',None))
                        if replay.exact_ms!=exact:
                            raise ValueError('Rolling score changed during full replay')
                        retained=a.out/best_name(*target)
                        tmp.rename(retained)
                        if getattr(a,'budget',None) is not None:
                            a.budget.offer(retained,*target)
                        best=target
                        accepted=True
                        print('Rolling verified',lo,exact,'ms',flush=True)
            elif not end and keep<=proven_until and not np.array_equal(plan[:proven_until],raw[:proven_until]):
                # Preserve a previously demonstrated continuation across a failed extension.
                action='fallback'
            else:
                proven_until=keep
                # A stale snapshot would preserve the failed branch after a reset.
                action='reset' if not np.array_equal(plan[:lo],raw[:lo]) else 'reference'
                plan[:]=raw
            log.writerow([lo,n if end else keep,n-1 if end else lo+gate,n-1 if at_finish else lo+proof,
                          'finish' if end else ('finish-proof' if at_finish else 'gate'),
                          score,proven,trials,action,exact,accepted,best[1],
                          checkpoint_label(local,gate,end),checkpoint_label(local,proof,at_finish)])
            fp.flush()
            if end:
                break
            if action=='reset':
                simulate(eng,2,raw[None,clean:keep],1-slot)
                simulate(eng,1-slot,raw[None,:0],2)
                clean=keep
            elif not np.array_equal(plan[lo:keep],proposed[:step]):
                # Otherwise the proof snapshot already holds the chosen step.
                simulate(eng,slot,plan[None,lo:keep],1-slot)
            slot=1-slot
    return retained
