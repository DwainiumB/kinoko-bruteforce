import subprocess, sys, time, pathlib, re
root=pathlib.Path(sys.argv[1] if len(sys.argv)>1 else time.strftime('bench-%Y%m%d-%H%M%S'))
root.mkdir()
for seed in range(5):
    for name,script in ([('base','baseline.py'),('new','cpu_beam.py')][::(-1)**seed]):
        path=root/f'{name}{seed}'
        if path.with_suffix('.log').exists(): continue
        start=time.perf_counter()
        with path.with_suffix('.log').open('x') as log:
            subprocess.run([sys.executable,'-u',script,'ghosts','--effort','quick','--top-ghosts','3','--seed',str(seed),'--out',str(path)+'.rkg'],stdout=log,stderr=subprocess.STDOUT,check=True)
        print(path, time.perf_counter()-start,flush=True)

subprocess.run([sys.executable,'report.py',str(root)],check=True)
