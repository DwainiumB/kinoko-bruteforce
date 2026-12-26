#!/usr/bin/env python3
"""Where the game's files are: asked once, then remembered in settings.json.

    python gamefiles.py                      # asks
    python gamefiles.py "D:\\Games\\Mario Kart Wii.rvz"
    python gamefiles.py "D:\\Games\\mkw-extracted"

Give your own Mario Kart Wii disc image (.iso, .wbfs, .rvz, ...) or a folder the game was already extracted to.
From a disc image only Race/Common.szs and the Race/Course folder are copied out, into the game folder here, by
DolphinTool, the command-line program that comes with the Dolphin emulator. This tool does not read or decrypt disc
images itself.

Kinoko reads two things: Race/Common.szs and Race/Course/<course>.szs. The folder that holds Race is looked for in
this order: the KINOKO_FILESYSTEM_ROOT environment variable, this tool's own folder, the remembered answer.
"""

import json
import os
import shutil
import subprocess
import sys

FROZEN = getattr(sys, "frozen", False)   # packed as teresa-search.exe (see package.py)
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))   # the tool's folder
SETTINGS = os.path.join(HERE, "settings.json")
GAME_CMD = "teresa-search game" if FROZEN else "python gamefiles.py"
IMAGE_TYPES = (".iso", ".wbfs", ".rvz", ".wia", ".gcz", ".ciso")


class GameError(Exception):
    """Something the user can fix; the text says how."""


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_setting(key, value):
    s = load_settings()
    s[key] = value
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)


def has_game(root):
    return bool(root) and os.path.isfile(os.path.join(root, "Race", "Common.szs")) \
        and os.path.isdir(os.path.join(root, "Race", "Course"))


def find_root(folder):
    """The folder that holds Race, given that folder, the Race folder itself, or a disc extracted by Dolphin
    (which puts it in DATA/files or files). None if there is no game here."""
    folder = os.path.abspath(folder)
    spots = [folder, os.path.join(folder, "files"), os.path.join(folder, "DATA", "files")]
    if os.path.basename(folder).lower() == "race":
        spots.append(os.path.dirname(folder))
    for root in spots:
        if has_game(root):
            return root
    return None


def game_root():
    """The folder that holds the game's Race folder, or None if it has not been set up yet."""
    env = os.environ.get("KINOKO_FILESYSTEM_ROOT")
    if env:
        return env   # the user's explicit choice: used as it is, right or wrong
    if has_game(HERE):
        return HERE
    saved = load_settings().get("game_root")
    return saved if has_game(saved) else None


def find_dolphin_tool(given=None):
    """DolphinTool.exe: from a Dolphin folder or Dolphin.exe the user gave, the remembered one, PATH, or the usual
    install folders. None if not found."""
    spots = []
    for p in (given, load_settings().get("dolphin_tool")):
        if p:
            p = os.path.abspath(p)
            spots += [p, os.path.join(p, "DolphinTool.exe"), os.path.join(os.path.dirname(p), "DolphinTool.exe")]
    for name in ("DolphinTool.exe", "dolphin-tool.exe", "dolphin-tool"):
        found = shutil.which(name)
        if found:
            spots.append(found)
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            spots += [os.path.join(base, d, "DolphinTool.exe") for d in ("Dolphin", "Dolphin-x64", "Dolphin Emulator")]
    for p in spots:
        if os.path.isfile(p) and os.path.basename(p).lower().startswith(("dolphintool", "dolphin-tool")):
            return p
    return None


def _run(cmd):
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))   # no console window from the desktop app


def from_image(image, tool, say=print):
    """Copy Race/Common.szs and Race/Course out of a disc image into the game folder here. Returns the root."""
    old = ("This Dolphin cannot do it (it is probably too old). Update Dolphin, or extract the disc yourself:\n"
           "in Dolphin, right-click the game > Properties > Filesystem, right-click Disc > Extract Entire Disc,\n"
           "then give that folder here instead of the disc image.")
    r = _run([tool, "header", "-j", "-i", image])
    try:
        head = json.loads(r.stdout[r.stdout.index("{"):])
    except ValueError:
        raise GameError(f"DolphinTool could not read {image}.\n{old}") from None
    game = str(head.get("game_id", ""))
    if not game.startswith("RMC"):
        raise GameError(f"{os.path.basename(image)} is not Mario Kart Wii (its game ID is {game or 'unknown'}).")
    dest = os.path.join(HERE, "game")
    say(f"Copying the race files out of {os.path.basename(image)} ({head.get('region', '?')}) ...")
    for part in ("Race/Common.szs", "Race/Course"):
        r = _run([tool, "extract", "-q", "-p", "DATA", "-s", part, "-i", image, "-o", dest])
        if r.returncode != 0:
            raise GameError(f"DolphinTool could not copy {part} out of the disc image:\n{r.stdout.strip()}\n{old}")
    root = find_root(dest)
    if not root:
        raise GameError(f"DolphinTool ran, but the race files are not in {dest}.\n{old}")
    return root


def use(path, tool_hint=None, say=print):
    """Set the game up from a disc image or an extracted folder, and remember it. Returns the root."""
    path = os.path.abspath(path.strip().strip('"'))
    if os.path.isdir(path):
        root = find_root(path)
        if not root:
            raise GameError(f"There is no Race\\Common.szs and Race\\Course in {path}.\n"
                            f"Give the folder the game was extracted to, or the disc image itself.")
    elif os.path.isfile(path):
        if not path.lower().endswith(IMAGE_TYPES):
            raise GameError(f"{os.path.basename(path)} is not a disc image ({', '.join(IMAGE_TYPES)}) or a folder.")
        tool = find_dolphin_tool(tool_hint)
        if not tool:
            raise GameError("NEED_DOLPHIN")
        save_setting("dolphin_tool", tool)
        root = from_image(path, tool, say)
    else:
        raise GameError(f"{path}: no such file or folder")
    save_setting("game_root", root)
    n = len([f for f in os.listdir(os.path.join(root, "Race", "Course")) if f.lower().endswith(".szs")])
    say(f"Game files ready: {root} ({n} course files). This is remembered for next time.")
    return root


def ask():
    """Ask where the game is until it works or the user gives up (an empty answer). Returns the root or None."""
    print("\nThe game's files are needed once. They come from your own copy of Mario Kart Wii.\n"
          "Drag your disc image (.iso, .wbfs, .rvz) or your extracted game folder into this window, then press Enter.\n"
          "(Just Enter to stop.)")
    tool_hint = None
    path = None
    while True:
        if path is None:
            path = input("Game: ").strip()
            if not path:
                return None
        try:
            return use(path, tool_hint)
        except GameError as e:
            if str(e) != "NEED_DOLPHIN":
                print(f"\n{e}\n")
                path = None
                continue
        print("\nA disc image is opened with Dolphin's own DolphinTool, and Dolphin was not found in the usual places.\n"
              "Drag your Dolphin folder (or Dolphin.exe) into this window, then press Enter. (Just Enter to stop.)")
        tool_hint = input("Dolphin: ").strip().strip('"')
        if not tool_hint:
            return None
        if not find_dolphin_tool(tool_hint):
            print("\nThere is no DolphinTool.exe there. It is next to Dolphin.exe in recent versions of Dolphin.")


def ensure():
    """The game root; asks for it when it is not set up and someone is there to answer. Exits if it stays missing."""
    root = game_root()
    if root:
        return root
    if sys.stdin is not None and sys.stdin.isatty():
        try:
            root = ask()
        except (EOFError, KeyboardInterrupt):
            root = None
    if not root:
        sys.exit(f"The game's files are not set up. Run:  {GAME_CMD} <your disc image or extracted game folder>")
    return root


def main():
    if len(sys.argv) > 1:
        try:
            use(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
        except GameError as e:
            if str(e) == "NEED_DOLPHIN":
                sys.exit(f"Dolphin's DolphinTool.exe was not found. Give your Dolphin folder as well:\n"
                         f"  {GAME_CMD} <disc image> <Dolphin folder>")
            sys.exit(str(e))
        return 0
    return 0 if ask() else 1


if __name__ == "__main__":
    sys.exit(main())
