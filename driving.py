"""State-guided raw input edits. Rows describe the state AFTER each input."""
from dataclasses import dataclass
import numpy as np

GROUND,HOP,DRIFT,BOOST,WHEELIE,TRICK,WALL,PAD,CANNON,RESPAWN = (
    1<<i for i in (2,3,4,5,7,8,10,11,13,14))
SPEED,STATE,MT,HOP_X,FLAGS,SMT=9,10,11,12,13,16


@dataclass(frozen=True)
class Vehicle:
    drift: int  # KartParam::Stats::DriftType: kart, outside bike, inside bike
    speed: float
    turbo: int

    @property
    def bike(self):
        return self.drift!=0


def arguments(parser):
    parser.add_argument('--no-physics',action='store_false',dest='physics',
                        help='disable extra state-guided input candidates')


def steer(raw,start,end,axis,tick):
    raw[start:end,axis].view(np.float32)[:]=tick/7


def charge(vehicle,state):
    # Kinoko advances the charge state only AFTER exceeding the threshold.
    if state[STATE]==1:
        return 'mt',int(270-state[MT])//5+1
    if state[STATE]==2 and not vehicle.bike:
        return 'smt',int(300-state[SMT])//5+1
    return None


def first(mask):
    return np.flatnonzero(mask & ~np.r_[False,mask[:-1]])


def proposals(vehicle,raw,rows,limit):
    """Bounded round-robin of candidate families. Never change item or gas timing."""
    n=len(raw)
    if not limit or n<2:
        return []
    flags=rows[:,FLAGS].astype(np.int64)
    safe=(flags&(CANNON|RESPAWN))==0
    ground=(flags&GROUND)!=0
    drift=rows[:,STATE]
    families={}

    def add(kind,i,end,axis,tick):
        end=min(n,end)
        if i<0 or i>=end or not safe[i:end].all():
            return
        family=families.setdefault(kind,[])
        if len(family)<limit:
            family.append((i,end,axis,tick))

    # Try the weakest bonus stick (3/7) and full deflection on the inward side.
    for state in (1,2):
        if vehicle.bike and state==2:
            continue
        for i in first((drift==state)&ground&safe):
            kind,needed=charge(vehicle,rows[i])
            # Close to release, test the pulse that just crosses the threshold.
            for j in (i,min(n-1,i+max(0,needed-6))):
                if drift[j]!=state or rows[j,HOP_X]==0:
                    continue
                _,left=charge(vehicle,rows[j])
                direction=1 if rows[j,HOP_X]==-1 else -1
                for tick in (3,7):
                    end=min(n,j+1+left)
                    add(kind,j+1,end,'charge',direction*tick)
        for i in first((drift==state+1)&ground&safe):
            if state==1 and not vehicle.bike and rows[i,MT]<270:
                continue
            for delay in (1,2):
                add('release',i+delay,i+delay+2,'release',0)

    # Move only the brake/drift bits at hop onset, with more lead for outward drift.
    for i in first(((flags&HOP)!=0)&safe):
        if i and raw[i,0]&8:
            for d in ((1,2) if vehicle.drift==2 else (2,4)):
                add('hop',i-d,i,'hold',int(raw[i,0])&10)
            add('hop',i,i+1,'release',0)

    if vehicle.bike:
        x=np.abs(raw[:,1].view(np.float32))
        free=ground&safe&((flags&(HOP|DRIFT|WALL|TRICK|WHEELIE))==0)
        fast=rows[:,SPEED]>=.3*vehicle.speed
        for i in first(free&fast&(x<3/7)):
            for delay in (1,3):
                j=i+delay
                if j<n and free[j] and not raw[j,3] and not raw[j,0]&8:
                    add('wheelie',j,j+1,'trick',1)
        for i in first(ground&safe&((flags&WHEELIE)!=0)&((flags&BOOST)==0)&(x>=3/7)):
            if not raw[i,3]:
                add('cancel',i,i+1,'trick',2)
            add('straighten',i,i+3,1,0)

    # Takeoff, existing trick inputs and landings anchor the air-control edits.
    air=~ground&safe&((flags&HOP)==0)
    for i in first(air):
        if not i or i+3>=n or not air[i:i+4].all():
            continue
        for tick in (-7,7):
            add('pitch',i,i+min(10,int(np.argmax(~air[i:])) or n-i),2,tick)
        if flags[i]&(TRICK|PAD) or raw[max(0,i-3):i+5,3].any():
            for direction in (1,2,3,4):
                add('trick',i,i+1,'trick',direction)
    for i in first(ground&safe):
        if i>=3 and air[i-3:i].all():
            for tick in (7,-7,0):
                add('landing',i-3,i,2,tick)
    for i in first(((flags&WALL)!=0)&safe):
        if i:
            for tick in (-7,7):
                add('wall',max(0,i-3),i,1,tick)
    for i in first(((flags&BOOST)!=0)&ground&safe):
        # Early steering adjustments near the expected turbo exit.
        if i and drift[i-1]>=2 and not flags[i]&(1<<6):
            end=i+vehicle.turbo*(3 if drift[i-1]==3 else 1)
            add('boost_exit',end-2,end+1,1,0)

    seen={raw.tobytes()}
    result=[]
    for r in range(limit):
        for name,actions in families.items():
            if r>=len(actions):
                continue
            i,end,axis,tick=actions[r]
            child=raw.copy()
            if axis=='charge':
                child[i:end,0]|=10
                steer(child,i,end,1,tick)
            elif axis=='release':
                child[i:end,0]&=~10
            elif axis=='hold':
                child[i:end,0]=(child[i:end,0]&~10)|tick
            elif axis=='trick':
                child[i:end,3]=tick
            else:
                steer(child,i,end,axis,tick)
            key=child.tobytes()
            if key not in seen:
                seen.add(key)
                result.append((name,child))
                if len(result)==limit:
                    return result
    return result


def beam_child(vehicle,state,raw,seg):
    """One extra continuation from a live Beam parent. Preserve look-ahead."""
    flags=int(state[FLAGS])
    if flags&(CANNON|RESPAWN) or seg<2:
        return None
    charging=charge(vehicle,state)
    child=raw.copy()
    if charging and state[HOP_X] and flags&GROUND:
        stop=min(seg,charging[1])
        child[:stop,0]|=10
        steer(child,0,stop,1,3 if state[HOP_X]==-1 else -3)
        if stop<seg:
            child[stop,0]&=~10
    elif flags&GROUND and state[STATE]==(2 if vehicle.bike else 3):
        child[:2,0]&=~10
    elif not flags&GROUND and not flags&HOP:
        steer(child,0,min(5,seg),2,-7 if raw[0,2].view(np.float32)>=0 else 7)
    elif vehicle.bike and not flags&(HOP|DRIFT|WALL|TRICK) and not raw[0,3]:
        turning=abs(raw[0,1].view(np.float32))>=3/7
        if flags&WHEELIE and turning and not flags&BOOST:
            child[0,3]=2
        elif not flags&WHEELIE and not turning and state[SPEED]>=.3*vehicle.speed and not raw[0,0]&8:
            child[0,3]=1
    return child if not np.array_equal(child,raw) else None
