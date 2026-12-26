"""Typed interface to the optional Beam DLL. All arrays are owned by Python."""
import ctypes as ct
import os
from pathlib import Path
import numpy as np

LABELS=('ghost','ghost_mut','graft','graft_mut')
_DLL=None


def library():
    global _DLL
    if _DLL is None:
        lib=ct.CDLL(str(Path(__file__).resolve().with_name('beam_native.dll')))
        if lib.beam_abi()!=1:
            raise OSError('Rebuild the Beam DLL (incompatible ABI)')
        array=lambda dt:np.ctypeslib.ndpointer(dtype=dt,flags=('C_CONTIGUOUS','ALIGNED'))
        i,d,u,n=array(np.int32),array(np.float64),array(np.uint32),ct.c_int
        lib.beam_build.argtypes=[i,d,d,i,i,i,i,u,n,i,i,i,i]
        lib.beam_select.argtypes=[n]*6+[i,i,d,d,i]
        _DLL=lib
    return _DLL


def prepare(search,ghosts):
    a=search.a
    mode=getattr(a,'beam_backend','auto')
    if mode=='python':return None
    from cpu_beam import PXI,PYI,PZI,QXI,SI,DSI,MTI,HSI,FLI,CI,MI,SMTI,ROW
    layout=(PXI,PYI,PZI,QXI,SI,DSI,MTI,HSI,FLI,CI,MI,SMTI,ROW)
    unsupported=(layout!=(2,3,4,5,9,10,11,12,13,14,15,16,20)
        or search.policy_on or search.windows is not None or a.state_align or a.pareto
        or a.reverse_children or a.hold_children or a.smt_children or a.foreign_ghosts
        or any(g.get('partial') for g in ghosts)
        or not (0<a.seg<=100000 and 0<=a.lookahead<=100000 and 0<=a.graft_window<=100000)
        or not (0<a.beam<10000000 and 0<a.max_per_parent<10000000)
        or not (0<=a.mutations<=1000000 and 0<=a.graft_mutations<=1000000)
        or any(abs(sh)>search.gpad for sh in a.graft_shifts))
    if unsupported:
        if mode=='native': raise ValueError('Unsupported native Beam option. Use auto or python.')
        return None
    try:
        return Native(search,library())
    except (OSError,AttributeError) as e:
        if mode=='native':raise
        if a.verbose:print('Python Beam fallback:',e)
        return None


class Native:
    def __init__(self,s,lib):
        self.lib=lib
        self.bg=s.rng.bg
        self.words=np.empty(0,np.uint32)
        self.shifts=np.array(s.a.graft_shifts,np.int32)
        parts=[np.column_stack((t[:,:2],m)) for t,m in zip(s.tracks,s.reached_max)]
        self.tracks=np.ascontiguousarray(np.concatenate(parts),np.float64)
        if len(self.tracks)>=2**30 or any(len(t)==0 for t in parts):
            raise ValueError('Invalid Beam track lengths')
        self.offsets=np.cumsum([0]+[len(t) for t in parts],dtype=np.int32)
        self.ga,self.gn=s.GA,s.GN
        self.pad=s.gpad
        if self.ga.shape!=self.gn.shape or self.ga.shape[0]!=len(parts) or self.ga.shape[2]!=4:
            raise ValueError('Unexpected padded ghost layout')

    def generate(self,a,nodes,frame,seg):
        g,t,_=self.ga.shape
        parents=np.asarray([(node.slot,-1 if node.lineage is None else node.lineage,
                             node.info[2],node.info[4],node.info[14]) for node in nodes],np.float64)
        owned=sum(n.lineage is not None for n in nodes)
        cross=(len(nodes)*g-owned) if a.grafts else 0
        count=owned*(1+a.mutations)+cross*(len(self.shifts)+a.graft_mutations)
        if count>a.work or count>=2**26:raise ValueError('Too many Beam candidates for --work')
        if not (0<=frame<2**30 and t<2**30 and seg==a.seg and parents.shape==(len(nodes),5)):
            raise ValueError('Invalid Beam dimensions')
        cfg=np.array([len(nodes),g,t,self.pad,frame,seg,a.lookahead,a.graft_window,a.mutations,
                      a.graft_mutations,len(self.shifts),a.grafts,count],np.int32)
        raw=np.empty((count,seg+a.lookahead,4),np.int32)
        slots=np.empty(count,np.int32)
        meta=np.empty((count,3),np.int32)
        consumed=np.zeros(1,np.int32)
        # Match FastRng's low/high halves and keep unused words across steps.
        need=10*(owned*a.mutations+cross*a.graft_mutations)
        while True:
            if len(self.words)<need:
                more=self.bg.random_raw(max(8192,(need-len(self.words)+1)//2)).view(np.uint32)
                self.words=np.concatenate((self.words,more))
            rc=self.lib.beam_build(cfg,parents,self.tracks,self.offsets,self.ga,self.gn,
                                   self.shifts,self.words,len(self.words),raw,meta,slots,consumed)
            if rc!=-1:break
            need=len(self.words)+1  # rejection sampling exhausted the buffer; retry from word zero
        if rc!=count:raise ValueError('Native Beam input outside padded ghost bounds')
        self.words=self.words[int(consumed[0]):]
        specs=[(p,LABELS[k]) for p,k,_ in meta.tolist()]
        return specs,raw,slots,meta

    def select(self,a,nodes,ex):
        meta=ex['native_meta']
        n=len(meta)
        done=np.ascontiguousarray(ex['done'],np.int32)
        scores=np.ascontiguousarray(ex['value'],np.float64)
        rows=np.ascontiguousarray(ex['seg_rows'],np.float64)
        if meta.shape!=(n,3) or rows.shape!=(n,20) or done.shape!=(n,) or scores.shape!=(n,):
            raise ValueError('Invalid selection buffers')
        out=np.empty(n,np.int32)
        used=self.lib.beam_select(n,len(nodes),a.beam,a.max_per_parent,a.dedup=='diverse',
                                  a.mt_weight>0,meta,done,scores,rows,out)
        return out[:used].tolist() if used>=0 else None
