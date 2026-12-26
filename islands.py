"""Bounded CPU adaptation of wgm_finish_search_cpu.py's population loop."""
import random
import os
try:
    import _search_native
except ImportError:
    _search_native=None
if os.environ.get('KINOKO_PY_MUTATIONS')=='1':
    _search_native=None
import driving
import numpy as np
from gates import AFTER, RADIUS

DEFAULTS = dict(islands=4, island_size=8, generations=5)


def options(args):
    return {k: getattr(args,k,v) for k,v in DEFAULTS.items()}


def arguments(parser):
    parser.add_argument('--islands',type=int,default=DEFAULTS['islands'],
                        help='Recovery populations per window (0 disables evolution)')
    parser.add_argument('--island-size',type=int,default=DEFAULTS['island_size'],
                        help='individuals per island (minimum 4)')
    parser.add_argument('--generations',type=int,default=DEFAULTS['generations'],
                        help='population evaluations per window')


def validate(parser,args):
    if args.islands<0 or args.island_size<4 or args.generations<1:
        parser.error('Use --islands >= 0, --island-size >= 4 and --generations >= 1')


def mutate(parent,rng,explore):
    if (_search_native is None or type(rng) is not random.Random or
            parent.dtype!=np.int32 or parent.ndim!=2 or parent.shape[1]!=4 or
            not 0<len(parent)<=1000000):
        return python_mutate(parent,rng,explore)
    child=parent.copy()
    _search_native.mutate(child,rng,explore)
    return child


def python_mutate(parent,rng,explore):
    """Raw inputs store stick float32 values in int32 columns."""
    child=parent.copy()
    for _ in range(rng.choice((1,2,3) if explore else (1,1,2))):
        start=rng.randrange(len(child))
        stop=start+rng.choice((1,1,2,3,5,10,25) if explore else (1,1,2,3,5))
        if rng.random()<.18:
            edges=np.flatnonzero(np.diff(child[:,0]&2))+1
            if len(edges):
                i=int(rng.choice(edges))
                dst,src=(i,i-1) if rng.random()<.5 else (i-1,i)
                child[dst,0]=(child[dst,0]&~10)|(child[src,0]&10)
                continue
        axis=2 if explore and rng.random()<.25 else 1
        x=child[start:stop,axis].view(np.float32)
        if explore and rng.random()<.25:
            x[:]=rng.randint(-7,7)/7
        else:
            delta=rng.choice((-3,-2,-1,1,2,3) if explore else (-2,-1,-1,1,1,2))
            x[:]=np.clip(np.rint(x*7)+delta,-7,7)/7
    return child


def breed(groups,fitness,rngs,stalls,gen,stats):
    if (not hasattr(_search_native,'breed') or os.environ.get('KINOKO_PY_BREED')=='1'
            or any(type(r) is not random.Random for r in rngs)):
        return python_breed(groups,fitness,rngs,stalls,gen,stats)
    result,updates,cross,migrate,restart=_search_native.breed(
        tuple(map(tuple,groups)),fitness,tuple(rngs),tuple(stalls),gen)
    stalls[:]=updates
    stats['crossovers']+=cross
    stats['migrations']+=migrate
    stats['restarts']+=restart
    return result


def python_breed(groups,fitness,rngs,stalls,gen,stats):
    # Groups contain immutable byte strings. Mutations always operate on a copy.
    champion=max(fitness,key=fitness.get)
    result=[]
    for i,(pool,rng) in enumerate(zip(groups,rngs)):
        order=sorted(dict.fromkeys(pool),key=fitness.get,reverse=True)
        explore=i>=(len(groups)+1)//2
        top=fitness[order[0]]
        if top>stalls[i][0]:
            stalls[i]=(top,gen)
        elite=[]
        seen={}
        for key in order:
            value=round(fitness[key],4)
            if seen.get(value,0)>=2:
                continue
            seen[value]=seen.get(value,0)+1
            elite.append(key)
            if len(elite)>=max(2,len(pool)//4):
                break
        restart=explore and gen-stalls[i][1]>=3
        if restart:
            stats['restarts']+=1
            stalls[i]=(-np.inf,gen)
            elite=elite[:1]
        elif not explore and gen%2==0 and champion not in elite:
            elite.append(champion)
            stats['migrations']+=1
        children=elite.copy()
        while len(children)<len(pool):
            key=elite[int(len(elite)*rng.random()**2)]
            parent=np.frombuffer(key,np.int32).reshape(-1,4)
            if len(elite)>1 and rng.random()<.3:
                other=rng.choice([e for e in elite if e!=key])
                a,b=sorted(rng.sample(range(len(parent)+1),2))
                parent=parent.copy()
                parent[a:b]=np.frombuffer(other,np.int32).reshape(-1,4)[a:b]
                stats['crossovers']+=1
            child=mutate(parent,rng,explore)
            if restart:
                child=mutate(child,rng,True)
            children.append(child.tobytes())
        result.append(children)
    return result


def wave_split(groups,pending,workers,gen):
    """Fill a partial second wave from independent next-generation work."""
    count=len(groups)
    if gen%2==0 or count<4 or count%4 or not workers<pending<2*workers:
        return None
    size=len(groups[0])
    # Require the first half to fit, and room for most of its new children.
    if count//2*size>workers or pending+count//2*(size-max(2,size//4))>2*workers+2:
        return None
    return range(0,count,2),range(1,count,2)


def statistics(objective):
    return dict(objective=objective,evaluations=0,crossovers=0,migrations=0,restarts=0)


def evolve(eng,tail,ref,edits,fixes,gates,horizon,args,seed,window):
    """Return promising new patches. Caller must replay the entire suffix."""
    cfg=options(args)
    count,size=cfg['islands'],cfg['island_size']
    stats=statistics('off')
    gate=horizon+23
    span=gate+AFTER+RADIUS+1
    ending=span>=len(tail)
    if not count or args.no_recovery or (not ending and not getattr(args,'gates',True)):
        return [],stats
    if ending:
        span=len(tail)
    width=span if ending else gate-RADIUS
    stats['objective']='finish' if ending else 'gate'
    base=tail[:width]
    rngs=[random.Random(seed+i) for i in range(count)]
    seeds=[base.tobytes()]
    original={seeds[0]}  # Existing edits were already raced. New guided seeds still need replay.
    if getattr(args,'physics',True):
        seeds.extend(p.tobytes() for _,p in driving.proposals(eng.vehicle_stats,base,ref[:width],min(count,12)))
    for patch in [r[1] for r in gates]+[r[1] for r in fixes]+list(edits[:count*size]):
        item=base.copy()
        item[:len(patch)]=patch
        seeds.append(item.tobytes())
        original.add(seeds[-1])
    seeds=list(dict.fromkeys(seeds))
    groups=[]
    for i,rng in enumerate(rngs):
        pool=[seeds[0]]+seeds[1+i::count][:size//2-1]
        while len(pool)<size:
            pool.append(mutate(base,rng,i>=(count+1)//2).tobytes())
        groups.append(pool)
    stalls=[(-np.inf,0)]*count
    cache={}
    archive={}
    for gen in range(1,cfg['generations']+1):
        unique=dict.fromkeys(key for pool in groups for key in pool)
        pending=[key for key in unique if key not in cache]
        stats['evaluations']+=len(pending)
        # Keep logical evaluations and tie order unchanged. Earlier stages
        # and earlier generations may already have scored these exact inputs.
        cache.update(zip(pending,window.fitness(pending,ending)))
        fitness={key:cache[key] for key in unique}
        if gen==1:
            threshold=fitness[seeds[0]] if ending else 1e-8
        archive.update((key,val) for key,val in fitness.items() if val>threshold and key not in original)
        archive=dict(sorted(archive.items(),key=lambda kv:-kv[1])[:args.limit])
        if gen<cfg['generations']:
            groups=breed(groups,fitness,rngs,stalls,gen,stats)
            cache=fitness
    return [np.frombuffer(key,np.int32).reshape(-1,4) for key in archive],stats

