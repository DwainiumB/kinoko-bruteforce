"""Lap-aware course checkpoint events, only for worker jobs with probe=2."""
import csv
import numpy as np

EVENT = 18
TIME = 19
STRIDE = 65536


def events(rows):
    """Copy compact records before the worker reuses its shared rows."""
    result=[]
    for frame in np.flatnonzero(rows[:,EVENT]>0):
        lap,cp=divmod(int(rows[frame,EVENT])-1,STRIDE)
        result.append((lap,cp,int(frame),float(rows[frame,TIME])))
    return result


def report(path,before,after):
    def index(records):
        counts={}
        result={}
        for lap,cp,frame,ms in records:
            counts[lap,cp]=counts.get((lap,cp),0)+1
            result[lap,cp,counts[lap,cp]]=frame,ms
        return result
    left,right=index(before),index(after)
    with path.open('w',newline='') as fp:
        writer=csv.writer(fp)
        writer.writerow('lap checkpoint visit input_frame input_ms best_frame best_ms gain_ms'.split())
        for key in dict.fromkeys([*left,*right]):
            a,b=left.get(key,('','')),right.get(key,('',''))
            writer.writerow([*key,*a,*b,a[1]-b[1] if key in left and key in right else ''])


def anchor(ref,gate,radius):
    # RaceManager records a position crossing on the next simulation row.
    center=gate+1
    start=max(0,center-radius)
    keys=ref[start:center+radius+1,EVENT]
    hits=np.flatnonzero(keys>0)
    if not len(hits):
        return None
    return start+int(hits[np.argmin(abs(hits+start-center))])


def lead(rows,ref,gate,radius,virtual):
    """Use only a unique entry into the same checkpoint on the same lap."""
    at=anchor(ref,gate,radius)
    if at is None:
        return virtual
    lo=max(0,at-radius)
    nearby=rows[:,lo:at+radius+1]
    match=nearby[:,:,EVENT]==ref[at,EVENT]
    times=nearby[np.arange(len(rows)),match.argmax(axis=1),TIME]
    valid=(match.sum(axis=1)==1)&(times>0)&np.isfinite(times)
    return np.where(valid,ref[at,TIME]-times,-np.inf)
