"""Typed pulse generation and exact duplicate mapping."""
from pathlib import Path
from functools import lru_cache
import ctypes as ct
import os
import numpy as np


def load():
    if os.environ.get('KINOKO_PY_PULSES')=='1':
        return None
    try:
        lib=ct.CDLL(str(Path(__file__).resolve().with_name('pulse_native.dll')))
        fn=lib.pulses_v1
    except (OSError,AttributeError):
        return None
    read=np.ctypeslib.ndpointer(dtype=np.int32,flags=('C_CONTIGUOUS','ALIGNED'))
    write=np.ctypeslib.ndpointer(dtype=np.int32,flags=('C_CONTIGUOUS','ALIGNED','WRITEABLE'))
    fn.argtypes=[ct.c_int]*5+[read]*4+[write]*4
    fn.restype=ct.c_int
    return fn


native=load()


@lru_cache(maxsize=2)
def table(wide):
    pulses=[(0,0,0)]+[(delay,duration,d) for delay,duration in
                        [(0,1),(2,3),(6,6),(13,4),(22,8)] for d in (-3,-1,1,3)]
    if wide:
        pulses += [(delay,length,d) for delay in (0,8,16,32,48,64)
                   for length in (2,5,10) for d in (-7,-4,-2,2,4,7)]
    return np.array(pulses,np.int32)


def generate(group,tail,edits,starts,wide,reuse_zero):
    n,k,h,channels=group.shape
    spec=table(wide)
    starts=np.ascontiguousarray(starts,np.int32)
    if (channels!=4 or edits.shape!=(n,edits.shape[1],4) or tail.shape!=(h,4)
        or starts.shape!=(n,) or spec.shape!=(k,3) or edits.shape[1]>h):
        raise ValueError('Inconsistent pulse input shapes')
    if native is None:
        return python_generate(group,tail,edits,starts,spec,reuse_zero)
    inverse=np.empty((n,k),np.int32)
    first=np.empty(n*k,np.int32)
    delays=np.empty_like(first)
    count=native(n,edits.shape[1],h,k,reuse_zero,np.ascontiguousarray(tail),
                 np.ascontiguousarray(edits),starts,spec,group,inverse,first,delays)
    if count<0:
        raise ValueError('Invalid pulse dimensions or offsets')
    return inverse,first[:count],delays[:count]


def python_generate(group,tail,edits,starts,spec,reuse_zero):
    n,k,h,_=group.shape
    group[:]=tail
    group[:,:,:edits.shape[1]]=edits[:,None]
    inverse=np.full((n,k),-1,np.int32)
    first,delays,unique=[],[],{}
    for i in range(n):
        for j,(offset,length,delta) in enumerate(spec):
            if j==0 and reuse_zero:
                continue
            lo=int(starts[i]+offset)
            x=group[i,j,lo:lo+length,1].view(np.float32)
            old=x.copy()
            if j:
                x[:]=np.clip(np.rint(old*7).astype(np.float64)+delta,-7,7)/7
                if np.array_equal(old,x):
                    continue
            key=group[i,j].tobytes()
            index=unique.setdefault(key,len(unique))
            if index==len(first):
                first.append(i*k+j)
                delays.append(offset+np.flatnonzero(old.view(np.int32)!=x.view(np.int32))[0]
                              if j else h-starts[i])
            inverse[i,j]=index
    return inverse,np.asarray(first,np.int32),np.asarray(delays,np.int32)
