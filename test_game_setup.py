"""First start of the app without game files, in a copy of this folder: python test_game_setup.py [DISC_IMAGE DOLPHIN_EXE]

Without a disc image it checks everything but the copying (about 10 s). Your own settings.json is not touched."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

HOME = Path(__file__).resolve().parent


def inside(known, image, dolphin):
    import tkinter as tk
    import desktop as ui
    import gamefiles
    assert Path(gamefiles.HERE) == HOME and not gamefiles.game_root()
    find = gamefiles.find_dolphin_tool
    gamefiles.find_dolphin_tool = lambda given=None: find(given) if given or gamefiles.load_settings().get('dolphin_tool') else None   # as if not installed
    root = tk.Tk()
    root.geometry('+2200+40')
    errors = []
    root.report_callback_exception = lambda *info: errors.append(str(info))
    ui.mb.showerror = lambda title, text: errors.append(text)
    app = ui.Desktop(root)

    def wait(condition, sec=15):
        end = time.monotonic() + sec
        while not condition():
            root.update()
            assert not errors, errors
            assert time.monotonic() < end, app.setup_window and app.setup_window.message.cget('text')
            time.sleep(.03)
    said = lambda: app.setup_window.message.cget('text')
    try:
        wait(lambda: app.setup_window)                        # asks by itself
        app.setup_window.close()
        app.load([HOME / 'start-68706.rkg'])                  # and again when a ghost needs it
        assert app.setup_window and app.lister is None and 'game files' in app.timeline.message
        app.setup_window.close()
        app.start.invoke()
        assert app.setup_window and app.proc is None
        for bad, text in ((HOME / 'worker', 'Race\\Common.szs'), (HOME / 'README.md', 'not a disc image'), (HOME / 'gone.iso', 'no such file')):
            app.setup_window.use(bad)
            wait(lambda: not app.setup_window.working)
            assert text in said(), said()
            assert not gamefiles.game_root()
        fake = HOME / 'fake.iso'
        fake.write_bytes(b'not a disc')
        app.load([fake])                                      # dropped on the main window
        wait(lambda: app.setup_window.dolphin.winfo_ismapped())
        w = app.setup_window.dolphin
        root.update()
        assert w.winfo_rooty() + w.winfo_height() <= app.setup_window.win.winfo_rooty() + app.setup_window.win.winfo_height()
        if image:
            ui.fd.askopenfilename = lambda **kw: str(HOME / 'Teresa.bat')
            w.invoke()
            assert 'no DolphinTool.exe' in said()
            ui.fd.askopenfilename = lambda **kw: dolphin
            w.invoke()
            wait(lambda: not app.setup_window.working)
            assert 'is not Mario Kart Wii' in said(), said()
            ui.fd.askopenfilename = lambda **kw: image
            started = time.monotonic()
            app.setup_window.image.invoke()
            app.setup_window.close()                          # not while it copies
            assert app.setup_window and 'Still copying' in said()
            wait(lambda: app.setup_window is None or not app.setup_window.working, 200)
            assert app.setup_window is None, said()
            print(f'Copied from the disc image in {time.monotonic() - started:.0f} s')
            assert Path(gamefiles.game_root()) in (HOME / 'game', HOME / 'game/files', HOME / 'game/DATA/files')
        else:
            ui.fd.askdirectory = lambda **kw: known
            app.setup_window.folder.invoke()
            wait(lambda: app.setup_window is None)
        wait(lambda: app.timeline.data)                       # the waiting ghost is read right away
        app.values['seconds'].set('3s')
        app.values['workers'].set('4')
        app.start.invoke()
        wait(lambda: app.proc is None and app.history, 30)
        app.menus['File'].invoke('Game files…')
        assert 'Now using' in said()
        print('PASSED')
    finally:
        if app.proc:
            app.send('stop')
            app.proc.wait(timeout=15)
        app.proc = None
        if not app.destroyed:
            app.close()


def main():
    import gamefiles
    known = gamefiles.game_root()
    assert known, 'Set up the game files here first'
    (HOME / 'runs').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME / 'runs') as folder:
        copy = Path(folder) / 'app'
        shutil.copytree(HOME, copy, ignore=lambda d, names: [n for n in names if n in ('runs', 'game', 'Race', 'settings.json', '__pycache__')])
        env = {k: v for k, v in os.environ.items() if k != 'KINOKO_FILESYSTEM_ROOT'}
        args = [known, *sys.argv[1:3]] if len(sys.argv) > 2 else [known]
        return subprocess.run([sys.executable, '-B', str(copy / 'test_game_setup.py'), '--inside', *args], cwd=copy, env=env).returncode


if __name__ == '__main__':
    if sys.argv[1:2] == ['--inside']:
        inside(sys.argv[2], *(sys.argv[3:5] if len(sys.argv) > 4 else (None, None)))
    else:
        sys.exit(main())
