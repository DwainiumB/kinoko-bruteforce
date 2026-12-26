"""Exact results local to one immutable slot-0 snapshot and reference suffix."""
import numpy as np
from gates import AFTER, RADIUS, evaluate
from refine import simulate, finish


class Window:
    def __init__(self,eng,tail,ref,horizon,gates):
        self.eng,self.tail,self.ref=eng,tail,ref
        self.horizon=horizon
        self.gate=horizon+23
        span=self.gate+AFTER+RADIUS+1
        self.span=min(span,len(tail)) if gates else len(tail)
        # All changes end at or before width. Remaining inputs are fixed.
        self.width=self.gate-RADIUS if self.span<len(tail) else min(len(tail),span)
        self.base=tail[:self.width].tobytes()
        self.results={}
        self.scores={}
        self.zero=None
        self.can_score=gates and span<len(tail)
        self.capacity=max(256,min(4096,16*1024*1024//len(self.base)))

    def key(self,patch):
        if len(patch)>self.width:
            raise ValueError('Candidate extends outside the active window')
        return patch.tobytes()+self.base[patch.nbytes:]

    def _run(self,keys,full):
        length=len(self.tail) if full else self.span
        batch=min(256,len(self.eng.inputs)//length)
        for start in range(0,len(keys),batch):
            part=keys[start:start+batch]
            raw=self.eng.inputs[:len(part)*length].reshape(len(part),length,4)
            raw[:]=self.tail[:length]
            raw[:,:self.width]=np.frombuffer(b''.join(part),np.int32).reshape(len(part),self.width,4)
            yield part,simulate(self.eng,0,raw)

    def _score(self,keys,rows):
        rank,early,late=evaluate(rows[:,:self.span],self.ref,self.gate)
        self.scores.update(zip(keys,zip(rank,early,late)))

    def race(self,patches,*,direct=False):
        # Keep only the endpoint needed by the zero-pulse comparison.
        if direct:
            self.zero=np.empty((len(patches),self.ref.shape[1]),self.ref.dtype)
        for start in range(0,len(patches),256):
            keys=[self.key(p) for p in patches[start:start+256]]
            pending=list(dict.fromkeys(k for k in keys if k not in self.results))
            self._finish(pending)
            for i,key in enumerate(keys,start):
                t,end,endpoint=self.results[key]
                if direct:
                    self.zero[i]=endpoint
                yield i,t,end
            self.trim()

    def gate_scores(self,keys):
        pending=list(dict.fromkeys(k for k in keys if k not in self.scores))
        for part,rows in self._run(pending,False):
            self._score(part,rows)
        values=[self.scores[k] for k in keys]
        self.trim()
        return values

    def _finish(self,pending):
        for part,rows in self._run(pending,True):
            times,end=finish(rows)
            for j,key in enumerate(part):
                self.results[key]=((int(times[j]),float(rows[j,end[j],19])),int(end[j]),
                                   rows[j,self.horizon-1].copy())
            if self.can_score:
                self._score(part,rows)

    def fitness(self,keys,ending):
        if not ending:
            return [float(score[0]) for score in self.gate_scores(keys)]
        self._finish([k for k in keys if k not in self.results])
        values=[-self.results[k][0][1] if self.results[k][0][0]<10**9 else -np.inf for k in keys]
        self.trim()
        return values

    def trim(self):
        # Eviction only costs a future replay. Never share between windows.
        for table in (self.results,self.scores):
            if len(table)>self.capacity:
                table.clear()
