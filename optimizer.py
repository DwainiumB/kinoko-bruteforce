"""One entry point for Kinoko beam search, refinement and trajectory recovery."""
import argparse
from datetime import datetime
from pathlib import Path
import json
import shutil
import subprocess
import sys
from types import SimpleNamespace

from cpu_beam import EFFORT, clock, find_ghosts, default_workers
from rkg import parse_rkg
from names import ghost_name
from gamefiles import FROZEN, HERE
from refine import verify, verified_input
import recover
import islands
import rolling
import driving
import checkpoints
from cpu_engine import search_session, replay_cache

HOME = Path(HERE)


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", help="RKG files or folders with one course and combo")
    parser.add_argument("--mode", choices=["auto","beam","refine","recovery","rolling","adaptive","continuous"], default="auto",
                        help="auto runs beam, refinement, then recovery")
    parser.add_argument("--resume",type=Path,help="continue a checkpoint directory with its saved settings")
    parser.add_argument("--seconds", type=float, help="adaptive or continuous budget for this session, in seconds")
    parser.add_argument("--out", type=Path, help="new run directory")
    parser.add_argument("--effort", choices=EFFORT, default="normal", help="beam preset")
    parser.add_argument("--dedup", choices=["legacy","diverse"], default="diverse")
    parser.add_argument("--top-ghosts", type=int, help="maximum beam inputs, fastest first")
    parser.add_argument("--beam", type=int, help="override beam width")
    parser.add_argument("--workers", type=int, default=default_workers())
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--passes", type=int, help="passes per local stage (refine 2, recovery 3)")
    parser.add_argument("--samples", type=int, help="edits per window (refine 192, recovery 256)")
    parser.add_argument("--last", type=int, default=0, help="restrict local window ends to last N frames")
    parser.add_argument("--limit", type=int, help="maximum corrections per window")
    parser.add_argument("--wide", action="store_true", help="expanded timing and steering in recovery")
    parser.add_argument("--no-gates",dest="gates",action="store_false",help="disable gate rejoining in recovery")
    islands.arguments(parser)
    rolling.arguments(parser)
    driving.arguments(parser)
    a=parser.parse_args()
    islands.validate(parser,a)
    rolling.validate(parser,a)
    if a.resume:
        if a.inputs or a.out or a.mode not in ("auto","continuous"):
            parser.error("Use --resume RUN_DIRECTORY with optional --seconds")
        a.mode="continuous"
    elif not a.inputs:
        parser.error("Supply a ghost or --resume RUN_DIRECTORY")
    budgets = [a.workers,a.passes,a.samples,a.limit,a.beam,a.top_ghosts]
    if any(n is not None and n<1 for n in budgets) or a.last<0 or a.seed<0:
        parser.error("Positive budgets and nonnegative --last and --seed required")
    if a.seconds is not None and (a.mode not in ("adaptive","continuous") or not 0<a.seconds<float("inf")):
        parser.error("--seconds requires adaptive or continuous mode and a positive finite budget")
    if a.mode=="adaptive":
        a.seconds = a.seconds or 60
    if a.mode in ("adaptive","continuous"):
        a.beam = a.beam or 16
        a.samples = a.samples or 12
    if a.limit is None:
        a.limit = 8 if a.mode in ("adaptive","continuous") else 64
    return a


def run(a, budget=None):
    with search_session():
        return _run(a, budget)


def _run(a, budget=None):
    if a.mode=="continuous":
        import continuous
        directory = a.resume or a.out or HOME/"runs"/datetime.now().strftime("continuous-%Y%m%d-%H%M%S-%f")
        source=None
        if not a.resume:
            names,_=find_ghosts(a.inputs)
            if len(names)!=1: raise ValueError("Continuous mode takes one starting ghost")
            source=Path(names[0]).resolve()
        return continuous.run(a,directory.resolve(),source,run)
    names, _ = find_ghosts(a.inputs)
    paths = list(dict.fromkeys(Path(name).resolve() for name in names))
    if not paths:
        raise ValueError("No RKG files found")
    heads = {p:parse_rkg(p.read_bytes()) for p in paths}
    if len({(h["course"], h["character"], h["vehicle"]) for h in heads.values()}) != 1:
        raise ValueError("Choose a single course, character and vehicle")
    if any(h["driftAuto"] or h["laps"]!=3 or not h["timeMs"] for h in heads.values()):
        raise ValueError("Use completed manual-drift three-lap ghosts")
    paths.sort(key=lambda p:heads[p]["timeMs"])
    stages = ["beam","refine","recovery"] if a.mode=="auto" else [a.mode]
    count = (a.top_ghosts or EFFORT[a.effort]["top_ghosts"]) if "beam" in stages else 1
    cutoff = heads[paths[:count][-1]]["timeMs"]
    paths = [p for p in paths if heads[p]["timeMs"] <= cutoff]
    verified_frames=replay_cache()
    scores={}
    records={}
    for path in reversed(paths):
        ms=heads[path]["timeMs"]
        replay=verified_input(path,ms,verified_frames)
        scores[path]=(ms,replay.exact_ms)
        records[path]=replay.checkpoints
    paths = sorted(paths,key=scores.get)[:count]
    out = a.out or HOME/"runs"/datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out = out.resolve()
    if a.mode=="adaptive":
        from suite import trial
        if len(paths)!=1 or len(names)!=1:
            raise ValueError("Adaptive mode requires one starting RKG. Use suite.py for a batch.")
        ghost = paths[0]
        ms = heads[ghost]["timeMs"]
        out.parent.mkdir(parents=True,exist_ok=True)
        print("Adaptive search",ghost.name,a.seconds,"seconds in",out,flush=True)
        result = trial(a,out,ghost,ms,a.seed,"adaptive")
        final_path=out/ghost_name(heads[ghost],"best")
        shutil.copyfile(out/"verified.rkg",final_path)
        (out/"run.json").write_text(json.dumps(dict(options=vars(a),result=result),indent=2,default=str))
        final=verify(final_path,result["finish_ms"],result["finish_exact_ms"])
        checkpoints.report(out/"checkpoints.csv",records[ghost],final.checkpoints)
        print("Kinoko verified",clock(result["finish_ms"]),result["finish_exact_ms"],"ms",final_path)
        return
    out.mkdir(parents=True,exist_ok=False)
    print("Run folder",out,flush=True)
    manifest = dict(options=vars(a), inputs=[str(p) for p in paths], stages=[])
    def record():
        (out/"run.json").write_text(json.dumps(manifest,indent=2,default=str))
    record()
    incumbent = out/"input.rkg"
    shutil.copyfile(paths[0],incumbent)
    best,best_exact = scores[paths[0]]
    manifest["input_exact_ms"]=best_exact
    print("Verified starting point",paths[0].name,clock(best),flush=True)
    for stage in stages:
        if budget is not None:
            budget.check()
            budget.stage = stage
        print("Starting",stage,flush=True)
        previous,previous_exact = best,best_exact
        if stage=="beam":
            candidate = out/"beam.rkg"
            cmd = [sys.executable,"-B",str(HOME/"cpu_beam.py"),*map(str,paths),
                   "--out",str(candidate),"--effort",a.effort,"--dedup",a.dedup,
                   "--seed",str(a.seed),"--workers",str(a.workers)]
            if not getattr(a,'physics',True):
                cmd.append('--no-physics')
            if a.beam:
                cmd.extend(["--beam",str(a.beam)])
            if budget is None and a.mode != "auto" and not FROZEN:
                subprocess.run(cmd,check=True,cwd=HOME)
            else:
                import cpu_beam
                if cpu_beam.main(cmd[3:]):
                    raise RuntimeError("Beam search failed")
        else:
            local = stage=="refine"
            folder = out/stage
            candidate = recover.run(SimpleNamespace(ghost=incumbent,out=folder,workers=a.workers,
                        seed=a.seed,passes=a.passes or (2 if local else 3),verified_frames=verified_frames,
                        samples=a.samples or (192 if local else 256),last=a.last,
                        wide=a.wide and not local,no_recovery=local,limit=a.limit,gates=getattr(a,"gates",True),budget=budget,rolling_only=stage=="rolling",physics=getattr(a,"physics",True),
                        **rolling.options(a),**islands.options(a)))
        result = parse_rkg(candidate.read_bytes())["timeMs"]
        exact = verified_input(candidate,result,verified_frames).exact_ms
        if budget is not None:
            budget.offer(candidate,result,exact)
        if (result,exact)<(best,best_exact):
            best_exact=exact
            incumbent,best = candidate,result
        manifest["stages"].append(dict(stage=stage,finish_ms=best,saved_ms=previous-best,
                                       exact_ms=best_exact,saved_exact_ms=previous_exact-best_exact,
                                       selected=str(incumbent.relative_to(out))))
        record()
        print(stage,"kept",clock(best),best_exact,"ms",flush=True)
    final = out/ghost_name(heads[paths[0]],"best")
    shutil.copyfile(incumbent,final)
    replay=verify(final,best,best_exact)
    if budget is None:
        checkpoints.report(out/"checkpoints.csv",records[paths[0]],replay.checkpoints)
    print("Kinoko verified",clock(best),best_exact,"ms",final)


if __name__=="__main__":
    try:
        run(options())
    except (ValueError,OSError,subprocess.CalledProcessError) as error:
        sys.exit(str(error))
