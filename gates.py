"""CPU rejoining based on wgm_finish_search_cpu.py --gate --tight --after."""
import numpy as np
import checkpoints
from cpu_beam import DSI, FLI, HSI, MI, MTI, QXI, fwd

FRAME_MS = 1000 / 59.94
AFTER = 32
RADIUS = 6


def crossing(rows, ref, gate):
    """Intersect a plane normal to reference travel. Return lead and state penalty in ms."""
    base = ref[gate]
    origin = base[2:5]
    velocity = origin - ref[gate-1,2:5]
    speed = np.hypot(velocity[0],velocity[2])
    n = len(rows)
    if speed < 1e-5:
        return np.full(n,-np.inf), np.full(n,np.inf)
    nx,nz = velocity[[0,2]] / speed
    start = gate-RADIUS
    xyz = rows[:,start:gate+RADIUS+1,2:5] - origin
    d = xyz[:,:,0]*nx + xyz[:,:,2]*nz
    past = d >= 0
    i = np.arange(n)
    j = past.argmax(1).clip(min=1)
    step = d[i,j]-d[i,j-1]
    u = -d[i,j-1]/np.maximum(step,1e-10)
    lead = (RADIUS+1-j-u)*FRAME_MS
    v = xyz[i,j]-xyz[i,j-1]
    point = xyz[i,j-1]+v*u[:,None]
    lateral = np.abs(point[:,0]*nz-point[:,2]*nx)
    height = np.abs(point[:,1])
    vy = u*v[:,1]+(1-u)*(rows[i,start+j-1,3]-rows[i,start+j-2,3])
    angle = np.degrees(np.abs(np.arctan2(v[:,0]*nz-v[:,2]*nx,step)))
    state = rows[i,start+j]
    yaw = np.arctan2(*fwd(*state[:,QXI:QXI+4].T))-np.arctan2(*fwd(*base[QXI:QXI+4]))
    facing = np.abs(np.degrees((yaw+np.pi)%(2*np.pi)-np.pi))
    charge = state[:,MTI]-base[MTI]
    drift = (state[:,DSI]!=base[DSI]) | ((base[DSI]>0)&(np.sign(state[:,HSI])!=np.sign(base[HSI])))
    invalid = (past[:,0] | ~past.any(1) | (step<=0) | (lateral>600) | (height>300)
               | (state[:,MI]!=base[MI]) | (state[:,0]!=base[0]) | ~np.isfinite(lead))
    pos = lambda x: np.maximum(0,x)
    penalty = (.4*pos(lateral-1)+.4*pos(height-2)+16*pos(abs(vy-velocity[1])-.05)
               +20*pos(speed-np.hypot(v[:,0],v[:,2]))+12*pos(angle-.1)
               +4*pos(facing-.3)+2.5*pos(-charge)+.5*pos(charge-5)+30*drift)
    # Keep the virtual gate for state penalties and route validity.
    lead=checkpoints.lead(rows,ref,gate,RADIUS,lead)
    return np.where(invalid,-np.inf,lead), penalty


def evaluate(rows,ref,gate):
    early,cost = crossing(rows,ref,gate)
    late,_ = crossing(rows,ref,gate+AFTER)
    bad = ((rows[:,:,FLI].astype(np.int64)&(1<<14))!=0).any(1)
    rank = np.minimum(early,late)-cost
    return np.where(bad | ~np.isfinite(rank),-np.inf,rank),early,late


def rejoin(eng,tail,ref,edits,fixes,horizon,limit,window):
    """Extend promising edits or pulse repairs. Slot 0 holds the window start."""
    gate = horizon+23
    size = gate+AFTER+RADIUS+1
    if size >= len(tail):
        return [],0
    seeds = [(i,p) for i,p in enumerate(edits)] + [(i,p) for i,p,*_ in fixes]
    def score(pool):
        scores=window.gate_scores([window.key(p) for _,p in pool])
        ranked=[(rank,idx,p,early,late) for (idx,p),(rank,early,late) in zip(pool,scores)
                if np.isfinite(rank)]
        return sorted(ranked,key=lambda r:-r[0])

    parents = score(seeds)
    children = []
    seen = set()
    for _,idx,p,_,_ in parents[:min(limit,6)]:
        # End all changes before the crossing bracket. Both gates then use
        # the original controls, including the complete look-ahead interval.
        base = tail[:gate-RADIUS].copy()
        base[:len(p)] = p
        for delay,duration in ((0,2),(5,5),(12,3)):
            for delta in (-3,-1,1,3):
                patch = base.copy()
                x = patch[horizon+delay:horizon+delay+duration,1].view(np.float32)
                x[:] = np.clip(np.rint(x*7)+delta,-7,7)/7
                key = patch.tobytes()
                if key in seen or np.array_equal(patch,base):
                    continue
                seen.add(key)
                children.append((idx,patch))
    passed = [(idx,p,early,late) for rank,idx,p,early,late in score(children)
              if rank>1e-8]
    return passed[:limit],len(children)
