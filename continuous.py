"""Resumable, adaptive search. Only verified, complete ghosts enter the journal."""
import csv
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
from time import perf_counter, sleep, time
from types import SimpleNamespace
import islands
import rolling
import msvcrt

import adaptive
from cpu_engine import CpuEngine, search_session
from cpu_beam import clock
from refine import verified_input,verify,best_name
from rkg import parse_rkg
from names import ghost_name
from sections import Sections
from suite import Budget, Deadline


def atomic(path, data):
    temp = path.with_suffix(path.suffix+'.tmp')
    with temp.open('wb') as fp:
        fp.write(data)
        fp.flush()
        os.fsync(fp.fileno())
    # On Windows a concurrent checkpoint reader can block replacement briefly.
    for attempt in range(9):
        try:
            os.replace(temp,path)
            return
        except PermissionError:
            if attempt==8: raise
            sleep(min(.005 * 2**attempt, .08))


def save_best(folder, data):
    """Save the run's best ghost under its track and vehicle. Returns the path."""
    path = folder/ghost_name(parse_rkg(data),'best')
    atomic(path,data)
    (folder/'best.rkg').unlink(missing_ok=True)   # the same copy under its name in older runs
    return path


class Session(Budget):
    isolate_workers = True
    def __init__(self, folder, state, planner, seconds):
        self.folder, self.state, self.planner = folder,state,planner
        entry=state['history'][-1]
        super().__init__(seconds or float('inf'),folder/entry['file'],entry['ms'],entry['exact_ms'])
        self.next_save=self.start+10
        self.next_poll=self.start
        self.stopping=False
        self.paused_seconds=0.
        self.control=Path(os.environ['KINOKO_PANEL']) if os.environ.get('KINOKO_PANEL') else None

    def status(self, paused=False):
        if not self.control: return
        message=dict(paused=paused,stage=self.stage,frames=self.prior_frames+self.frames,
                     seconds=self.prior_seconds+perf_counter()-self.start,
                     session=perf_counter()-self.start,sections=self.sections.state['turn'],
                     stages=sum(self.planner.count.values()),ms=self.ms,exact_ms=self.exact_ms)
        try: atomic(self.control/'status.json',json.dumps(message).encode())
        except PermissionError: pass

    def panel(self):
        def command():
            try:
                if time()-(self.control/'alive').stat().st_mtime>60: return 'stop'
                return (self.control/'command').read_text().strip()
            except FileNotFoundError: return 'stop'
            except PermissionError: return 'run'
        action=command()
        if action=='pause' and not self.stopping:
            self.save()
            self.status(True)
            began=perf_counter()
            while action=='pause' and not self.stopping:
                sleep(.10)
                action=command()
                if (self.folder/'STOP').exists(): self.stopping=True
            delay=perf_counter()-began
            self.start+=delay
            self.end+=delay
            self.next_save+=delay
            self.paused_seconds+=delay
        if action=='stop': self.stopping=True
        self.status()

    def save(self):
        self.state.update(planner=vars(self.planner),frames=self.frames+self.prior_frames,
                          seconds=self.prior_seconds+perf_counter()-self.start)
        atomic(self.folder/'checkpoint.json',json.dumps(self.state,indent=2).encode())
        self.next_save=perf_counter()+10

    def check(self):
        now=perf_counter()
        if now>=self.next_poll:
            if self.control:
                if now>=self.end: raise Deadline
                self.panel()
                now=perf_counter()
            self.next_poll=now+0.25
            if (self.folder/'STOP').exists():
                self.stopping=True
        if self.stopping or now>=self.end:
            raise Deadline
        if now>=self.next_save:
            self.save()

    def offer(self,path,ms,exact_ms):
        self.check()
        if (ms,exact_ms)>=(self.ms,self.exact_ms): return
        # The calling stage has replayed this exact file from frame zero in a separate worker.
        data=path.read_bytes()
        if parse_rkg(data)['timeMs']!=ms: raise ValueError('Unexpected ghost header')
        name=best_name(ms,exact_ms)
        atomic(self.folder/name,data)
        self.exact_ms=exact_ms
        self.path,self.ms,self.winner=self.folder/name,ms,self.stage
        self.state['history'].append(dict(file=name,ms=ms,exact_ms=exact_ms,sha256=sha256(data).hexdigest(),
            stage=self.stage,seconds=round(self.prior_seconds+perf_counter()-self.start,3)))
        self.save()
        save_best(self.folder,data)
        print('Verified',clock(ms),exact_ms,'ms via',self.stage,file=sys.__stdout__,flush=True)


def run(args,folder,source,run_stage):
    if source is not None:
        data=source.read_bytes()
        h=parse_rkg(data)
        if h['driftAuto'] or h['laps']!=3 or not h['timeMs']:
            raise ValueError('A completed manual three-lap RKG is required')
        initial=verified_input(source,h['timeMs']).exact_ms
        folder.mkdir(parents=True,exist_ok=False)
    elif not (folder/'checkpoint.json').is_file():
        raise ValueError('No checkpoint.json in the specified run')
    with ExitStack() as stack:
        lock=stack.enter_context((folder/'.session.lock').open('a+b'))
        lock.seek(0)
        try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as e: raise ValueError('Another process is using this run') from e
        planner=adaptive.Allocator()
        if source is not None:
            atomic(folder/'input.rkg',data)
            opts={k:getattr(args,k) for k in ('seed','workers','beam','samples','passes','limit','last','wide','dedup','effort')}
            opts.update(islands.options(args))
            opts.update(rolling.options(args))
            opts["physics"]=getattr(args,"physics",True)
            opts["gates"]=getattr(args,"gates",True)
            state=dict(version=1,strategy=os.environ.get('KINOKO_STRATEGY','adaptive') if os.environ.get('KINOKO_PANEL') else 'adaptive',options=opts,sections=dict(turn=0,bins={}),seconds=0,frames=0,
                history=[dict(file='input.rkg',exact_ms=initial,ms=h['timeMs'],sha256=sha256(data).hexdigest(),stage='input',seconds=0)])
        else:
            state=json.loads((folder/'checkpoint.json').read_text())
            if state.get('version')!=1: raise ValueError('Unsupported checkpoint')
            entry=state['history'][-1]
            if entry['file'] not in ('input.rkg',f"best-{entry['ms']}.rkg",best_name(entry['ms'],entry.get('exact_ms',0))):
                raise ValueError('Unexpected checkpoint filename')
            saved=folder/entry['file']
            data=saved.read_bytes()
            if sha256(data).hexdigest()!=entry['sha256']: raise ValueError('Checkpoint ghost has changed')
            exact=verified_input(saved,entry['ms']).exact_ms
            if entry.get('exact_ms') is not None and entry['exact_ms']!=exact:
                raise ValueError('Checkpoint exact finish mismatch')
            entry['exact_ms']=exact
            # Replay available legacy records once to recover historical gains.
            for old in state['history'][:-1]:
                if 'exact_ms' in old or old['file'] not in ('input.rkg',f"best-{old['ms']}.rkg"):
                    continue
                path=folder/old['file']
                if path.is_file() and sha256(path.read_bytes()).hexdigest()==old['sha256']:
                    old['exact_ms']=verify(path,old['ms']).exact_ms
            vars(planner).update(state['planner'])
        if (folder/'STOP').exists():
            raise ValueError('Remove the STOP marker before restarting this run')
        save_best(folder,data)
        sections=stack.enter_context((folder/'sections.csv').open('a',newline=''))
        allocation=stack.enter_context((folder/'allocation.csv').open('a',newline=''))
        writer=csv.writer(allocation) if allocation.tell() else adaptive.trace(allocation)
        strategy=state.get('strategy','adaptive')
        if strategy not in ('adaptive','auto','beam','refine','recovery'):
            raise ValueError('Unknown strategy')
        b=Session(folder,state,planner,args.seconds)
        b.prior_seconds,b.prior_frames=state['seconds'],state['frames']
        b.sections=Sections(sections,state['sections'])
        b.save()
        print('Continuous search',folder,'starting at',clock(b.ms),flush=True)
        print('Press Ctrl+C to checkpoint and stop.',flush=True)
        original=signal.signal(signal.SIGINT,lambda *_:setattr(b,'stopping',True))
        stack.callback(signal.signal,signal.SIGINT,original)
        stack.enter_context(search_session())
        CpuEngine.budget=b
        try:
            while True:
                b.check()
                with tempfile.TemporaryDirectory(dir=folder,prefix='stage-') as scratch:
                    cfg=SimpleNamespace(**state['options'],inputs=[str(b.path)],mode='adaptive',
                                        top_ghosts=1,out=Path(scratch)/'work')
                    cfg.passes=cfg.passes or 1
                    with (Path(scratch)/'progress.log').open('w') as stream:
                        # Keep console output concise but show live verified improvements.
                        def invoke(config,budget):
                            with redirect_stdout(stream):
                                run_stage(config,budget)
                        adaptive.execute(cfg,b,planner,writer,invoke,strategy)
                allocation.flush()
                b.save()
                print('Stage',sum(planner.count.values()),b.stage,'best',clock(b.ms),flush=True)
        except (Deadline,KeyboardInterrupt):
            pass
        finally:
            CpuEngine.budget=None
            allocation.flush()
            b.save()
            b.status()
        verify(b.path,b.ms,b.exact_ms)
        print('Checkpoint saved.',clock(b.ms),folder/ghost_name(parse_rkg(data),'best'),flush=True)
