"""Build an auditable summary of verified paired benchmark trials."""
from pathlib import Path
import csv, json, statistics, sys
from collections import defaultdict

def stamp(ms):
    return f'{ms//60000}:{ms%60000/1000:06.3f}'

def gain(row):
    return float(row.get('saved_exact_ms') or row['saved_ms'])

def summarize(folder):
    folder=Path(folder)
    options=json.loads((folder/'config.json').read_text())['args']
    with (folder/'results.csv').open(newline='') as fp:
        rows=list(csv.DictReader(fp))
    valid=[r for r in rows if r['verified']=='True']
    if not valid: raise ValueError('No verified results')
    seeds=options['seeds']
    groups=defaultdict(dict)
    for r in valid:
        groups[r['mode'],r['track'],r['vehicle'],r['case']][int(r['seed'])]=r
    seconds=[float(r['elapsed_s']) for r in valid]
    report=['# Kinoko optimizer benchmark','',
        f"{len(valid)} of {len(rows)} logged trials passed independent Kinoko replay. Each trial had {options['seconds']} seconds and {options['workers']} workers. Observed duration including shutdown ranged from {min(seconds):.3f} to {max(seconds):.3f} seconds. Only verified improvements offered before the deadline counted.",'',
        f"Beam width {options['beam']}, {options['dedup']} selection, {options['samples']} proposals per window, correction limit {options['limit']}, wide recovery {options['wide']}. One pass per local stage. Each completed cycle restarted from its best result with a new seed.",'',
        'Savings use fractional crossing times when available. Input and best times use the official RKG clock. Input ghosts vary in route, character and quality. These results measure optimizer gains on these ghosts and cannot isolate vehicle effects.','']
    for mode in options['modes']:
        runs=[r for r in valid if r['mode']==mode]
        if not runs:continue
        saved=[gain(r) for r in runs]
        report.extend([f'## {mode.title()}','',
            f"{sum(v>0 for v in saved)}/{len(saved)} improved. Mean savings {statistics.mean(saved):.6f} ms. Median {statistics.median(saved):.6f} ms. {sum(int(r['cycles'])>0 for r in runs)} completed at least one full cycle.",''])
        columns=['Track','Vehicle','Input']+[f'Seed {s} (ms)' for s in seeds]+['Mean (ms)','Best time']
        report.extend([' | '.join(columns),' | '.join(['---']*len(columns))])
        for (m,track,vehicle,case),entries in sorted(groups.items()):
            if m!=mode: continue
            ms=int(next(iter(entries.values()))['input_ms'])
            gains=[gain(v) for v in entries.values()]
            report.append(' | '.join([track,vehicle,stamp(ms)]+[f"{gain(entries[s]):.6f}" if s in entries else 'missing' for s in seeds]+[f'{statistics.mean(gains):.6f}',stamp(min(int(row['finish_ms']) for row in entries.values()))]))
        report.append('')
    report.append('The CSV contains input identifiers, seed, elapsed time, simulated frames, completed cycles and the stage that delivered the retained time. Verification covers Kinoko only.')
    text='\n'.join(report)
    (folder/'Summary.md').write_text(text,encoding='utf8')
    print(text)

if __name__=='__main__':
    summarize(sys.argv[1])
