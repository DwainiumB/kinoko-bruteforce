#!/usr/bin/env python3
"""Make the download that needs no Python: dist/Teresa-win64.zip

    python -m venv .pkgvenv
    .pkgvenv\\Scripts\\python -m pip install numpy pyinstaller      (Python 3.11, like _search_native)
    .pkgvenv\\Scripts\\python package.py

It holds Teresa.exe (the app), teresa-search.exe (the searches, which the app starts), the workers and the guides.
It holds no game files, no ghosts and no settings."""
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig

HERE = Path(__file__).resolve().parent
OUT = HERE / 'dist' / 'Teresa'
NATIVE = ('_search_native' + sysconfig.get_config_var('EXT_SUFFIX'), 'beam_native.dll', 'pulse_native.dll')
WORKERS = ('ksw.exe', 'ksw-rail.exe')

SPEC = """
skip = ['scipy', 'pandas', 'matplotlib', 'PIL', 'pytest', 'IPython']
native = [(root + '/' + n, '.') for n in {native!r}]
app = Analysis([root + '/desktop.py'], pathex=[root], binaries=native, hiddenimports=['_search_native'], excludes=skip)
cli = Analysis([root + '/teresa_search.py'], pathex=[root], binaries=native, hiddenimports=['_search_native'], excludes=skip + ['tkinter'])
gui = EXE(PYZ(app.pure), app.scripts, exclude_binaries=True, name='Teresa', icon=root + '/teresa.ico', console=False, upx=False)
con = EXE(PYZ(cli.pure), cli.scripts, exclude_binaries=True, name='teresa-search', console=True, upx=False)
COLLECT(gui, app.binaries, app.datas, con, cli.binaries, cli.datas, name='Teresa', upx=False)
"""

START = """# Teresa

Makes a Mario Kart Wii time trial ghost faster.

## You need

- Windows 10 or 11, 64-bit. Python is not needed.
- Your own copy of Mario Kart Wii, as one of these:
    - a disc image (ISO, WBFS, RVZ, WIA, GCZ or CISO). This also needs the Dolphin
      emulator on this PC (https://dolphin-emu.org) and about 200 MB of space.
    - an extracted game folder with Race\\Common.szs in it. No Dolphin needed.
- A finished three-lap .rkg ghost, driven with manual drift.

## Start

1. Unzip the whole folder somewhere you can write to, such as your Desktop.
   Do not run it from inside the zip, and keep the files together.
2. Double-click Teresa.exe.
   The program is not signed, so Windows may show a blue warning the first time.
   Choose More info, then Run anyway.
3. Choose your disc image or game folder when it asks. It asks only once.
4. Drop the ghost on the window, choose what to improve and press Start.
5. When the search ends, or you press Stop, press Open folder to see the results.

Results are saved in the runs folder here. The best ghost has the track and
vehicle in its name, such as MH-Flame-Runner-best.rkg.

Races are simulated by Kinoko (https://github.com/vabold/Kinoko), a separate
project. Teresa is not part of it.

Times are checked in Kinoko only. Play the ghost in Dolphin or on a Wii before
you share it.

Searches never use inputs a controller cannot make: a drift always has A and B
held. Any stick direction is allowed, as on the Wii Wheel. The GameCube
controller cannot reach the outer corners.

DESKTOP.md explains the app, also under Help > Guide. SECTION_SEARCH.md explains
the command line, teresa-search.exe.
"""


def main():
    missing = [n for n in (*NATIVE, *('worker/' + w for w in WORKERS)) if not (HERE / n).is_file()]
    if missing:
        sys.exit(f'Missing: {", ".join(missing)}. Use Python 3.11 and build the C++ parts first.')
    build = HERE / 'build'
    build.mkdir(exist_ok=True)
    spec = build / 'teresa.spec'
    spec.write_text(f'root = {HERE.as_posix()!r}\n' + SPEC.format(native=NATIVE), encoding='utf-8')
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', str(HERE / 'dist'), '--workpath', str(build), str(spec)],
                   check=True, cwd=HERE)
    (OUT / 'worker').mkdir()
    for w in WORKERS:
        shutil.copy2(HERE / 'worker' / w, OUT / 'worker' / w)
    for name in ('teresa.ico', 'DESKTOP.md', 'SECTION_SEARCH.md', 'LICENSE', 'NOTICE'):
        shutil.copy2(HERE / name, OUT / name)
    (OUT / 'START HERE.md').write_text(START, encoding='utf-8', newline='\r\n')
    licences = OUT / 'licences'                               # of what is packed inside
    licences.mkdir()
    shutil.copy2(Path(sys.base_prefix) / 'LICENSE.txt', licences / 'Python.txt')
    import numpy
    for f in Path(numpy.__file__).parent.parent.glob('numpy-*.dist-info/**/LICENSE*'):
        if f.is_file():
            shutil.copy2(f, licences / f'numpy-{f.name}')
    made = Path(shutil.make_archive(str(HERE / 'dist' / 'Teresa-win64'), 'zip', HERE / 'dist', 'Teresa'))
    print(f'Made {made} ({made.stat().st_size / 1e6:.1f} MB)')


if __name__ == '__main__':
    main()
