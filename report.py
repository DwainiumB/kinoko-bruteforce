from pathlib import Path
import re, statistics, sys
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path("bench")
def read(name):
    log=(root/(name+'.log')).read_bytes().replace(b'\0',b'').decode('ascii',errors='ignore')
    t=re.search(r'Checked: the saved ghost replays to (\d+):(\d+)\.(\d+)',log)
    duration=re.search(r'(\d+)s in all',log)
    assert t and duration and (root/(name+'.rkg')).is_file(),name
    m,s,ms=map(int,t.groups())
    return m*60000+s*1000+ms,int(duration[1])
pairs=[(read('base'+str(i)),read('new'+str(i))) for i in range(5)]
def stamp(t):
    return f'{t//60000}:{t%60000/1000:06.3f}'
lines=['# Luigi Circuit paired comparison','','Funky Kong / Spear. Same three RKGs in ghosts, fastest input 1:08.733. Quick effort, beam 128, 16 workers, 20-frame segments, 30-frame lookahead. Five seeds, alternating which version ran first. Each output was checked from frame zero in Kinoko. No Dolphin verification. Elapsed seconds are rounded by the search program. Positive savings mean diverse was faster on track.','','| Seed | Original | Diverse | Saved (ms) | Original elapsed (s) | Diverse elapsed (s) |','|---|---|---|---|---|---|']
for i,((a,x),(b,y)) in enumerate(pairs):
    lines.append(f'| {i} | {stamp(a)} | {stamp(b)} | {a-b} | {x} | {y} |')
diff=[a[0]-b[0] for a,b in pairs]
lines.extend(['',f'Mean savings {statistics.mean(diff):.1f} ms. Median savings {statistics.median(diff)} ms.'])
for j,name in enumerate(['base','new']):
    ts=[p[j][0] for p in pairs]
    lines.append(f'\n{name} averaged {statistics.mean(ts)/1000:.4f} s on track and {statistics.mean(p[j][1] for p in pairs):.1f} s elapsed. Best was {stamp(min(ts))} in {name}{ts.index(min(ts))}.rkg.')
lines.append('\nSmall single-course sample. This tests performance at equal search settings, not equal wall time.')
report='\n'.join(lines)
print(report)
(root/'results.md').write_text(report,encoding='utf8')
