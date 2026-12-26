"""Greedy overlapping-window refinement of a completed manual-drift RKG."""
import argparse, csv, random, time
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from checkpoints import events
from cpu_engine import replay_engine, replay_cache, game_root, HERE
from cpu_beam import Search, CpuEngine, STAGE, TIMER, raw_block, clock
from rkg import decode_rkg, decode_rkg_bytes, encode_rkg, parse_rkg, GO_FRAME

def simulate(engine, parent, inputs, dest=None):
    return Search.run_fixed(SimpleNamespace(eng=engine), parent, inputs, dests=dest, every_frame=dest is None,
                            policy=dict(probe=2) if dest is None else None)

def finish(rows):
    hit = rows[:, :, STAGE] >= 4
    idx = hit.argmax(axis=1)
    return np.where(hit.any(axis=1), rows[np.arange(len(rows)), idx, TIMER], 10**9).astype(int), idx

def verified_input(path, expected, cache=None):
    """Keep four recent trajectories within the outer search session."""
    if cache is None:
        cache=replay_cache()
    if cache is None:
        return verify(path,expected,capture=True)
    data=path.read_bytes()
    key=(game_root() or HERE,expected,data)
    frames=cache.pop(key,None)
    if frames is None:
        frames=verify(path,expected,capture=True,data=data)
        if data!=path.read_bytes():
            raise ValueError("Ghost changed during verification")
        if len(cache)>=4:
            del cache[next(iter(cache))]
    cache[key]=frames
    # Keep mutable lists private. Only the read-only trajectory is shared.
    result=Replay(frames)
    result.checkpoints=frames.checkpoints.copy()
    result.exact_ms=frames.exact_ms
    result.pages=frames.pages
    result.trajectory=frames.trajectory.view()
    return result


class Replay(list):
    """Verified inputs through the finish frame."""
    exact_ms: float
    checkpoints: list

def best_name(ms, exact):
    import struct
    return f"best-{ms}-{struct.pack('>d',exact).hex()}.rkg"

def verify(path, expected, expected_exact=None, *, capture=False, data=None):
    if data is not None and not capture:
        raise ValueError("Final verification must read the saved file")
    c,k,v,f = decode_rkg(str(path)) if data is None else decode_rkg_bytes(data,path)
    with replay_engine(c,k,v,len(f)+16,reusable=capture) as engine:
        rows = simulate(engine,-1,raw_block(f)[None])
        times,idx = finish(rows)
        exact = float(rows[0,idx[0],19])
        records = events(rows[0,:idx[0]])
        if capture:
            # The shared buffer belongs to the verification worker. Keep one
            # owned trajectory for the exact RKG bytes in verified_input.
            trajectory=rows[0,:idx[0]+1].copy()
            trajectory.setflags(write=False)
            pages=engine.page_count
        if times[0] != expected:
            raise ValueError(f'{path} expected {expected}, replayed {times[0]}')
    if not expected-1 <= exact <= expected or (expected_exact is not None and exact != expected_exact):
        raise ValueError(f'{path} exact finish mismatch {exact} (expected {expected_exact})')
    replay = Replay(f[:idx[0]+1])
    replay.exact_ms = exact
    replay.checkpoints = records
    if capture:
        replay.trajectory=trajectory
        replay.pages=pages
    return replay

def proposals(f, lo, hi, count, rng, scale):
    base = tuple(f[lo:hi])
    seen = {base}
    changes = [j for j in range(1,len(base)) if base[j]!=base[j-1]]
    rng.shuffle(changes)
    for n in range(count*8):
        a = list(base)
        if n < min(count//3,2*len(changes)):
            j = changes[n//2]
            a[j-1+n%2] = base[j-n%2]
        else:
            for _ in range(rng.choice([1,1,1,2])):
                j = rng.randrange(len(a))
                end = min(len(a),j+rng.choice([1,2,3,scale,2*scale]))
                if rng.random()<0.25 and changes:
                    j = rng.choice(changes)
                    shift = rng.choice([-1,1])*rng.randint(1,scale)
                    if shift>0:
                        a[j:j+shift] = [a[j-1]]*min(shift,len(a)-j)
                    else:
                        a[max(0,j+shift):j] = [a[j]]*min(-shift,j)
                else:
                    delta = rng.choice([-3,-2,-1,-1,1,1,2,3])
                    for i in range(j,end):
                        b,t,x,y = a[i]
                        a[i] = (b,t,max(-7,min(7,round(x*7)+delta))/7,y)
        key = tuple(a)
        if key not in seen:
            seen.add(key)
            yield a
            if len(seen)>count: break

def run(args):
    # The original CLI keeps its defaults and CSV layout.
    from recover import run as optimize
    args.no_recovery = True
    args.wide = False
    args.last = 0
    args.legacy_csv = True
    optimize(args)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('ghost',type=Path,nargs='?',default=Path('start-68714.rkg'))
    ap.add_argument('--out',type=Path,default=Path(time.strftime('run-%Y%m%d-%H%M%S')))
    ap.add_argument('--seed',type=int,default=0)
    ap.add_argument('--passes',type=int,default=2)
    ap.add_argument('--samples',type=int,default=192)
    ap.add_argument('--workers',type=int,default=16)
    args=ap.parse_args()
    if min(args.passes,args.samples,args.workers)<1: ap.error('Counts must be positive')
    run(args)
