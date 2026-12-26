"""Try dist/Teresa-win64.zip as a new user gets it: unzipped elsewhere, without Python or any developer tool on the PATH.

    python test_package.py GAME [DOLPHIN]        GAME: extracted game folder, or a disc image and Dolphin.exe     (about 40 s)"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

from rkg import decode_rkg, parse_rkg

HOME = Path(__file__).resolve().parent


def main(game, *dolphin):
    ghost = HOME / 'suite-inputs/ryf-rta-0-58-648.rkg'
    with tempfile.TemporaryDirectory(dir=HOME / 'runs', prefix='package test é ') as folder:
        with zipfile.ZipFile(HOME / 'dist/Teresa-win64.zip') as z:
            names = z.namelist()
            z.extractall(folder)
        assert not [n for n in names if n.lower().endswith(('.rkg', '.szs', 'settings.json')) or '/runs/' in n]
        app = Path(folder) / 'Teresa'
        for guide in ('START HERE.md', 'DESKTOP.md', 'SECTION_SEARCH.md'):      # may only name files a new user has
            text = (app / guide).read_text(encoding='utf-8')
            named = set(re.findall(r'[\w-]+\.(?:py|bat|exe|md|txt|dll)\b', text)) - {'Dolphin.exe'}
            absent = [n for n in named if not (app / n).is_file()]
            assert not absent, (guide, absent)
        me = [os.environ['USERNAME'].encode(), str(HOME).encode()]
        me += [m.decode().encode('utf-16-le') for m in me]
        for f in app.rglob('*'):
            if f.is_file() and f.name != 'LICENSE':
                data = f.read_bytes().lower()
                found = [m for m in me if m.lower() in data]
                assert not found, (f, found)
        root = os.environ['SystemRoot']
        env = {k: v for k, v in os.environ.items() if k.upper() in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'COMSPEC')}
        env['PATH'] = f'{root}\\System32;{root}'

        def run(*cmd, ok=True):
            p = subprocess.run([str(c) for c in cmd], cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=150)
            assert (p.returncode == 0) == ok, (cmd, p.stdout[-1500:], p.stderr[-1500:])
            return p.stdout + p.stderr
        cli = app / 'teresa-search.exe'
        assert 'not set up' in run(cli, 'section', ghost, '--list', ok=False)
        run(cli, 'game', game, *dolphin)
        assert (app / 'settings.json').is_file() or (app / 'game').is_dir()
        assert '--walk' in run(cli, 'section', '--help') and '--mode' in run(cli, 'race', '--help')
        for mode in ('beam', 'refine'):                       # beam starts itself again from the source; not here
            out = app / 'runs' / mode
            run(cli, 'race', ghost, '--mode', mode, '--effort', 'quick', '--samples', '8', '--last', '200', '--out', out)
            decode_rkg(next(out.glob('*-best.rkg')))
        report = Path(folder) / 'report.json'
        run(app / 'Teresa.exe', '--selftest', ghost, report)
        result = json.loads(report.read_text(encoding='utf-8'))
        assert result['ok'], result
        for goal, r in result['runs'].items():
            out = Path(r['folder'])
            assert out.parent == app / 'runs', out
            best = next(out.glob('*-best.rkg'))
            decode_rkg(best)
            assert parse_rkg(best.read_bytes())['timeMs'] <= parse_rkg(Path(ghost).read_bytes())['timeMs']
            print(f"{goal}: {r['frames']:,} frames, {r['start']:.3f} -> {r['best']:.3f}")
    print('PASSED')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(*sys.argv[1:])
