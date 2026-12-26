"""Online selection of local windows on the incumbent race timeline."""
import csv
from math import log1p
import numpy as np
from cpu_beam import FLI, QXI, GO_FRAME, fwd


class Sections:
    def __init__(self, fp, state=None):
        self.state = state if state is not None else {"turn":0, "bins":{}}
        self.log = csv.writer(fp)
        if fp.tell() == 0:
            self.log.writerow("turn stage anchor lo hi reason difficulty gain_ms elapsed_s".split())
        self.fp = fp

    def candidates(self, ref, last):
        # Frame anchors include the intro and stay distinct across laps. Rebuild
        # the driving features for every new pass on the current reference.
        end = len(ref)
        first = max(GO_FRAME, end-last) if last else GO_FRAME
        hx,hz = fwd(*ref[:,QXI:QXI+4].T)
        turn = np.hypot(np.diff(hx), np.diff(hz))
        flags = ref[:,FLI].astype(np.int64)
        transitions = (flags[1:] ^ flags[:-1]) & (4|8|16|32|128|256)
        choices = {}
        for hi in range(end,first,-80):
            lo = max(GO_FRAME,hi-160)
            center = (lo+hi)//2
            key = str((center-GO_FRAME+40)//80)
            difficulty = min(2., float(turn[lo:hi-1].sum())) + min(2., np.count_nonzero(transitions[lo:hi-1])/4)
            stat = self.state["bins"].setdefault(key,dict(last=-1,hits=0,misses=0,rate=0.,offset=0))
            choices[key] = (center,difficulty,stat)
            if lo==GO_FRAME: break
        return choices

    def windows(self, ref, last, width, count=12):
        pool = self.candidates(ref,last)
        used = set()
        for _ in range(min(count,len(pool))):
            turn = self.state['turn']
            def score(k):
                center,d,s = pool[k]
                return (1+d+2*log1p(s['rate']))/(1+0.65*s['misses'])
            eligible = [k for k in pool if k not in used]
            if turn%3==2:
                key = min(eligible,key=lambda k:(pool[k][2]['last'],-score(k)))
                reason = 'coverage'
            else:
                key = max(eligible,key=score)
                reason = 'gain' if pool[key][2]['rate'] else 'features'
            used.add(key)
            center,d,s = pool[key]
            size = min(width, 40 if s['hits']>=2 else 80) if s['hits'] and s['misses']<2 else width
            if size<width:
                center += s['offset']
            hi = min(len(ref),max(GO_FRAME+size,center+size//2))
            if last: hi=max(hi,len(ref)-last+1)
            yield max(GO_FRAME,hi-size),hi,(key,reason,d,pool[key][0])

    def observe(self, meta, stage, lo, hi, gain, elapsed, focus=None):
        key,reason,d,center = meta
        stat = self.state['bins'][key]
        stat['last'] = self.state['turn']
        self.state['turn'] += 1
        stat['rate'] = 0.4*stat['rate']+0.6*gain/max(elapsed,0.01)
        if gain:
            stat['hits'] += 1
            stat['misses'] = 0
            if focus is not None:
                stat['offset'] = int(focus-center)
        else:
            stat['misses'] += 1
        self.log.writerow([self.state['turn'],stage,key,lo,hi,reason,round(d,3),gain,round(elapsed,5)])
        self.fp.flush()
