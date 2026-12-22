#!/usr/bin/env python3
"""Build worker/ksw.exe against Kinoko (https://github.com/vabold/Kinoko).

    git submodule update --init                         # gets Kinoko at the right commit, in the Kinoko folder
    python worker/build.py                              # builds Kinoko's library if needed, then ksw.exe

    python worker/build.py --kinoko D:\\src\\Kinoko       # Kinoko somewhere else (or set KINOKO_DIR)
    python worker/build.py --mingw-bin D:\\mingw64\\bin   # a MinGW-w64 that is not on PATH
    python worker/build.py --jobs 4                     # fewer compile jobs when memory is tight

Needs CMake, Ninja and a MinGW-w64 g++ with C++23 (GCC 13 or newer).
"""

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kinoko", default=os.environ.get("KINOKO_DIR") or os.path.join(ROOT, "Kinoko"),
                    help="Kinoko checkout (default: the KINOKO_DIR environment variable, else ./Kinoko)")
    ap.add_argument("--mingw-bin", help="folder with g++.exe (default: the g++ on PATH)")
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args()

    env = dict(os.environ)
    if args.mingw_bin:
        env["PATH"] = args.mingw_bin + os.pathsep + env["PATH"]
    gxx = shutil.which("g++", path=env["PATH"])
    for tool in ("g++", "cmake", "ninja"):
        if not shutil.which(tool, path=env["PATH"]):
            sys.exit(f"{tool} not found on PATH" + (" (see --mingw-bin)" if tool == "g++" else ""))
    up = os.path.abspath(args.kinoko)
    if not os.path.exists(os.path.join(up, "source", "host", "KHostSystem.hh")):
        sys.exit(f"Kinoko's source is not in {up}. Run  git submodule update --init  in {ROOT}\n"
                 f"(or pass --kinoko <a Kinoko checkout>)")
    want = open(os.path.join(ROOT, "KINOKO_COMMIT")).read().strip()
    try:
        have = subprocess.check_output(["git", "-C", up, "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        have = None
    if have != want:
        print(f"WARNING: Kinoko is at {have or 'an unknown commit'}, the worker was written against {want[:7]}.\n"
              f"         If it builds, run  python check.py <your ghosts>  before trusting any result.", flush=True)

    build = os.path.join(up, "build")
    lib = os.path.join(build, "liblibkinoko.a")
    if not os.path.exists(os.path.join(build, "build.ninja")):
        subprocess.check_call(["cmake", "-S", up, "-B", build, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
                               "-DCMAKE_CXX_COMPILER=" + gxx], env=env)
    subprocess.check_call(["cmake", "--build", build, "-j", str(args.jobs), "--target", "libkinoko"], env=env)

    out = os.path.join(HERE, "ksw.exe")
    # -ffp-contract=off and the rest are Kinoko's own flags: the physics must round exactly as the game does
    cmd = [gxx, "-std=c++23", "-O3", "-flto", "-flto-partition=one",
           "-fno-exceptions", "-fno-rtti", "-ffp-contract=off", "-fshort-wchar", "-fno-math-errno",
           "-fno-trapping-math", "-fno-access-control", "-DREVOLUTION", "-DNDEBUG",
           "-I" + os.path.join(up, "include"), "-I" + os.path.join(up, "source"),
           os.path.join(HERE, "ksw.cc"), lib,
           "-static", "-o", out]
    subprocess.check_call(cmd, env=env)
    print("built", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
