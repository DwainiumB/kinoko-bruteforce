#!/usr/bin/env python3
"""Make the no-install download: dist/kinoko-cpu-bruteforcer-win64.zip

    python -m venv .pkgvenv
    .pkgvenv\\Scripts\\python -m pip install numpy pyinstaller
    python worker/build.py                      # worker/ksw.exe must exist
    .pkgvenv\\Scripts\\python package.py

The zip holds kinoko-search.exe (the search and the check, with Python and numpy inside), the worker, Search.bat
and the documents. It holds no game files and no ghosts.
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "kinoko-cpu-bruteforcer"

START_HERE = """Kinoko CPU brute-forcer
=======================

1. Put a few ghosts (.rkg) of one course, all with the same character and
   vehicle, into the my_ghosts folder.

2. Drag the my_ghosts folder onto Search.bat.

3. The first time, it asks where your game is. Drag your own Mario Kart Wii
   disc image (.iso, .wbfs, .rvz) into the window and press Enter. A folder
   the game was already extracted to works too. It is remembered.

The result is saved in the runs folder.

A disc image is opened with the Dolphin emulator's own DolphinTool, so
Dolphin must be on this PC for that. An extracted folder needs nothing.

To check the setup, double-click Search.bat and press Enter.
README.md has the options and the details.
"""


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is not installed in this Python: see the top of package.py")
    ksw = os.path.join(HERE, "worker", "ksw.exe")
    if not os.path.exists(ksw):
        sys.exit("worker/ksw.exe is missing: run  python worker/build.py  first")
    dist = os.path.join(HERE, "dist")
    out = os.path.join(dist, NAME)
    shutil.rmtree(out, ignore_errors=True)
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
                           "--name", "kinoko-search", "--distpath", out, "--workpath", os.path.join(HERE, "build"),
                           "--specpath", os.path.join(HERE, "build"),
                           "--exclude-module", "scipy", "--exclude-module", "pandas", "--exclude-module", "matplotlib",
                           "--exclude-module", "tkinter", os.path.join(HERE, "app.py")], cwd=HERE)
    os.makedirs(os.path.join(out, "worker"))
    shutil.copy2(ksw, os.path.join(out, "worker", "ksw.exe"))
    for f in ("Search.bat", "README.md", "LICENSE", "NOTICE"):
        shutil.copy2(os.path.join(HERE, f), os.path.join(out, f))
    shutil.copytree(os.path.join(HERE, "docs"), os.path.join(out, "docs"))
    os.makedirs(os.path.join(out, "my_ghosts"))
    open(os.path.join(out, "my_ghosts", "put your ghosts here.txt"), "w").write(
        "Put .rkg ghosts of one course here, all with the same character and vehicle.\n")
    open(os.path.join(out, "START HERE.txt"), "w", newline="\r\n").write(START_HERE)
    zip_path = shutil.make_archive(os.path.join(dist, NAME + "-win64"), "zip", dist, NAME)
    print(f"made {zip_path} ({os.path.getsize(zip_path) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
