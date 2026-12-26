"""Teresa desktop: pick a ghost, pick what to improve, watch the verified gains."""
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

from cpu_beam import clock, default_workers
import gamefiles
from names import CHARACTERS, COURSES, VEHICLES, ghost_name
from refine import best_name
from rkg import IllegalInputs, decode_rkg_bytes, parse_rkg
from section_search import FRAME
from win_dark import MenuBar, app_mode, title_bar, windows_dark
from win_drop import Drops

HOME = Path(gamefiles.HERE)
RUNS = HOME / 'runs'
# Green is only for time gained. Desktop.theme() copies one of these into the module, so the code says just FG or GRID.
LIGHT = dict(BG='SystemButtonFace', FG='SystemButtonText', GRAY='#5a5a5a', PAPER='SystemWindow', TIP='SystemInfoBackground', TIPTEXT='SystemInfoText',
             GREEN='#107c10', BLUE='#0a5ea8', RED='#b3261e', GOLD='#8a5a00',
             SPEED='#1f4e9e', ITEM='#d07a00', GROUND='#8c8c8c', GRID='#dcdcdc', CHOSEN='#d3e6f7', LAP='#a0a0a0', LANDING='#505050')
DARK = dict(BG='#202020', FG='#f0f0f0', GRAY='#a8a8a8', PAPER='#181818', TIP='#2d2d2d', TIPTEXT='#f1f1f1',
            GREEN='#6ccb5f', BLUE='#6cb8f0', RED='#ff8a80', GOLD='#e0b050',
            SPEED='#7ab0f5', ITEM='#f0a030', GROUND='#808080', GRID='#343434', CHOSEN='#1d3a55', LAP='#626262', LANDING='#c0c0c0')
globals().update(LIGHT)
THEMES = ('Match Windows', 'Light', 'Dark')
FONT = 'Segoe UI'

METHODS = ('Adaptive', 'Auto', 'Beam', 'Refine', 'Recovery')
# Search -> (what it does, its own fields, its fields under More settings)
GOALS = {
    'Whole race': ('Small fixes along the whole race. Best for normal player ghosts.',
                   ('strategy',), ('beam', 'samples', 'limit', 'dedup', 'wide')),
    'Ending': ('Deep search of the last frames. Every gain counts directly, so start here with a very fast ghost.',
               ('last_rows',), ('minutes', 'pop')),
    'Section': ('Deep search between two frames, then carries the lead to the finish if it can.',
                ('from_row', 'to_row'), ('minutes', 'pop', 'focus')),
    'Walk back': ('Ending first, then further and further back to the frame you choose.',
                  ('walk_row',), ('minutes', 'pop')),
}
SECTION = {k: v[1] + v[2] for k, v in GOALS.items() if k != 'Whole race'}
TIPS = dict(
    strategy='Adaptive gives more time to whatever is finding gains.\nAuto repeats Beam, Refine and Recovery. The others repeat one method.',
    seconds='Total search time without pauses. Plain numbers are minutes.\nYou can also write 90s, 10m or 2h. 0 means until you press Stop.',
    last_rows='How many frames before the finish may change. 130 covers a last turn and jump.\nYou can also click the timeline.',
    from_row='First frame that may change, numbered like in the web viewer: GO is 413.\nYou can also drag across the timeline.',
    to_row='Where the section ends. The grey strip under the speed line is steady ground, the best place to end.\nThe finish works too.\nThe search moves the end to a steadier frame nearby when it needs to.',
    walk_row='How far back to go, numbered like in the web viewer: GO is 413.\nYou can also click the timeline.',
    workers='Processor cores to use. Fewer keeps the computer free for other things.',
    seed='Another number gives other random tries. Worth changing when a search finds little.',
    beam='States kept at each step of a Beam search.', samples='Edits tried per window.',
    limit='Corrections tried per window in Recovery.',
    dedup='Diverse keeps different states apart in Beam. Legacy is the original rule.',
    wide='Wide also shifts drift, trick and item timing. Slower.',
    minutes='Longest time for one search. It stops sooner after 4 minutes without a gain.',
    pop='Runs per round. 4096 suits most sections.',
    focus='Two frames such as 5863-5895. Half of all tries make bigger changes there.\nUseful for wall tricks and take-offs. Leave empty otherwise.')


def crossing(row):
    return row.get('exact_ms', row['ms'])


def duration(seconds):
    n = int(seconds)
    return f'{n // 3600:02}:{n // 60 % 60:02}:{n % 60:02}'


def spell(seconds):
    """Seconds as the time limit field shows them."""
    if not seconds:
        return '0'
    return f'{seconds // 60}m' if seconds % 60 == 0 else f'{seconds}s'


def parse_time(text):
    """'10' and '10m' are minutes, '90s' seconds, '2h' hours. Returns whole seconds, 0 = no limit."""
    text = text.strip().lower()
    unit = {'s': 1, 'm': 60, 'h': 3600}.get(text[-1:], None)
    try:
        value = float(text[:-1] if unit else text or 0) * (unit or 60)
        if not 0 <= value <= 30 * 86400:
            raise ValueError
    except ValueError:
        raise ValueError('Write the time limit like 10m, 90s or 2h. 0 means no limit.') from None
    return max(1, round(value)) if value else 0


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def label(parent, text='', color=None, size=9, bold=False, **opts):
    return tk.Label(parent, text=text, fg=color or FG, bg=parent['bg'], font=(FONT, size, 'bold' if bold else 'normal'),
                    anchor='w', bd=0, **opts)


def button(parent, text, fn, default=False, **opts):
    return ttk.Button(parent, text=text, command=fn, default='active' if default else 'normal', **opts)


def child(name):
    """The start of the command for a search ('section' or 'race'), and settings that keep its window hidden."""
    if gamefiles.FROZEN:
        cmd = [str(HOME / 'teresa-search.exe'), name]
    else:                                                     # the console Python next to this one
        cmd = [str(Path(sys.executable).with_name('python.exe')), '-B', '-u', str(HOME / 'teresa_search.py'), name]
    return cmd, dict(
        stdin=subprocess.DEVNULL, cwd=HOME, creationflags=subprocess.CREATE_NO_WINDOW)


class Tip:
    """Explanation shown after resting on a setting."""

    def __init__(self, widget, text):
        self.widget, self.text, self.win, self.timer = widget, text, None, None
        widget.bind('<Enter>', self.wait, add='+')
        for event in ('<Leave>', '<Button>', '<Key>', '<Destroy>'):
            widget.bind(event, self.hide, add='+')

    def wait(self, event):
        self.hide()
        self.timer = self.widget.after(450, self.show)

    def show(self):
        self.timer = None
        self.win = tk.Toplevel(self.widget, bg=GRAY)
        self.win.overrideredirect(True)
        self.win.attributes('-topmost', True)
        box = tk.Label(self.win, text=self.text, bg=TIP, fg=TIPTEXT, font=(FONT, 9), justify='left', padx=5, pady=3)
        box.pack(padx=1, pady=1)
        self.win.geometry(f'+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 5}')

    def hide(self, event=None):
        if self.timer:
            self.widget.after_cancel(self.timer)
        if self.win:
            self.win.destroy()
        self.win = self.timer = None


class Timeline:
    """The race by frame: speed, laps, landings, items, steady ground, and the part to be searched."""
    TOP, LEFT, RIGHT = 24, 34, 12

    def __init__(self, parent, app):
        self.app, self.data, self.grab, self.message = app, None, None, 'Load a ghost to see its race here.'
        self.canvas = tk.Canvas(parent, bg=PAPER, height=230, highlightthickness=0, bd=1, relief='sunken')
        for event, fn in (('<Configure>', lambda e: self.draw()), ('<Motion>', self.hover), ('<Leave>', lambda e: self.hover(None)),
                          ('<Button-1>', self.press), ('<B1-Motion>', self.drag), ('<ButtonRelease-1>', self.release)):
            self.canvas.bind(event, fn)

    @property
    def bottom(self):
        return self.canvas.winfo_height() - 36

    @property
    def wide(self):
        return max(2, self.canvas.winfo_width() - self.LEFT - self.RIGHT)

    def set(self, data, message=''):
        self.data, self.message, self.grab = data, message, None
        self.draw()

    def x(self, row):
        return self.LEFT + self.wide * (row - self.data['go']) / (self.data['finish'] - self.data['go'])

    def row(self, x):
        go, end = self.data['go'], self.data['finish']
        n = go + round((x - self.LEFT) / self.wide * (end - go))
        return min(max(n, go), end - 1)

    def draw(self):
        c, bottom = self.canvas, self.bottom
        c.delete('all')
        if not self.data:
            c.create_text(c.winfo_width() / 2, c.winfo_height() / 2, text=self.message, fill=GRAY, font=(FONT, 9), width=max(200, c.winfo_width() - 60))
            return
        d, go, end = self.data, self.data['go'], self.data['finish']
        chosen = self.app.region(end)
        if chosen:
            c.create_rectangle(self.x(chosen[0]), self.TOP, max(self.x(chosen[1]), self.x(chosen[0]) + 2), bottom, fill=CHOSEN, outline='')
        top = max(d['speed']) or 1

        def height(speed):
            return bottom - (bottom - self.TOP - 8) * max(0, speed) / top
        for speed in range(0, int(top) + 1, 40):
            c.create_line(self.LEFT, height(speed), self.LEFT + self.wide, height(speed), fill=GRID)
            c.create_text(self.LEFT - 5, height(speed), text=speed, fill=GRAY, font=(FONT, 8), anchor='e')
        for n, row in enumerate([go, *d['laps']], 1):
            c.create_line(self.x(row), self.TOP - 16, self.x(row), bottom, fill=LAP)
            c.create_text(self.x(row) + 4, 10, text=f'Lap {n}', fill=FG, font=(FONT, 9), anchor='w')
        # Lowest speed per pixel, so short stops stay visible.
        step = max(1, (end - go) // self.wide)
        points = []
        for i in range(0, end - go, step):
            points += [self.x(go + i), height(min(d['speed'][i:i + step]))]
        c.create_line(*points, fill=SPEED)
        start = None
        for i, q in enumerate(d['quality'] + '0', go):
            if q >= '2' and start is None:
                start = i
            elif q < '2' and start is not None:
                c.create_rectangle(self.x(start), bottom + 4, max(self.x(i), self.x(start) + 1), bottom + 10, fill=GROUND, outline='')
                start = None
        for row in d['landings']:
            x = self.x(row)
            c.create_polygon(x - 4, self.TOP - 4, x + 4, self.TOP - 4, x, self.TOP + 3, fill=LANDING)
        for row in d['items']:
            x = self.x(row)
            c.create_rectangle(x - 3, bottom - 8, x + 3, bottom - 2, fill=ITEM, outline='')
        if chosen:
            for row in chosen:
                c.create_line(self.x(row), self.TOP, self.x(row), bottom, fill=BLUE)
        x, y = self.LEFT, self.canvas.winfo_height() - 12
        for kind, text in (('speed', 'speed'), ('ground', 'steady ground'), ('landing', 'landing'), ('item', 'item')):
            if kind == 'speed':
                c.create_line(x, y, x + 12, y, fill=SPEED)
            elif kind == 'ground':
                c.create_rectangle(x, y - 3, x + 12, y + 3, fill=GROUND, outline='')
            elif kind == 'landing':
                c.create_polygon(x + 2, y - 3, x + 10, y - 3, x + 6, y + 4, fill=LANDING)
            else:
                c.create_rectangle(x + 3, y - 3, x + 9, y + 3, fill=ITEM, outline='')
            x = c.bbox(c.create_text(x + 17, y, text=text, fill=GRAY, font=(FONT, 9), anchor='w'))[2] + 16

    def hover(self, event):
        c = self.canvas
        c.delete('hover')
        if not self.data:
            return
        self.app.timeline_text.config(text=self.app.region_text())
        c.config(cursor='crosshair' if self.app.can_pick() else '')
        if event is None:
            return
        row = self.row(event.x)
        lap = 1 + sum(row >= n for n in self.data['laps'])
        ground = {'3': 'steady ground', '2': 'steady ground, boost running'}.get(self.data['quality'][row - self.data['go']], 'not a good place to end a section')
        c.create_line(self.x(row), self.TOP - 4, self.x(row), self.bottom, fill=FG, dash=(2, 2), tags='hover')
        self.app.timeline_text.config(text=f"Frame {row}, lap {lap}, speed {self.data['speed'][row - self.data['go']]:.0f}, {ground}")

    def press(self, event):
        if self.data and self.app.can_pick():
            self.grab = self.row(event.x)
            self.app.pick(self.grab, self.grab)

    def drag(self, event):
        if self.grab is not None:
            self.app.pick(*sorted((self.grab, self.row(event.x))))
            self.hover(event)

    def release(self, event):
        self.grab = None


class GameSetup:
    """Asks once for the user's own copy of the game: a disc image, or a folder it was extracted to."""

    def __init__(self, app):
        self.app, self.path, self.answer, self.working = app, None, None, False
        win = self.win = tk.Toplevel(app.root)
        win.title('Game files')
        win.geometry(f'540x300+{app.root.winfo_rootx() + 200}+{app.root.winfo_rooty() + 110}')
        win.resizable(False, False)
        win.transient(app.root)
        win.protocol('WM_DELETE_WINDOW', self.close)
        win.bind('<Escape>', lambda e: self.close())
        box = tk.Frame(win)
        box.pack(fill='both', expand=True, padx=12, pady=12)
        label(box, 'Teresa needs your own copy of Mario Kart Wii for its tracks and physics data. You only do this once. '
              'Your disc image is only read, never changed.', justify='left', wraplength=510).pack(fill='x', pady=(0, 12))
        self.image = button(box, 'Choose disc image…', self.pick_image, True, width=30)
        self.image.pack(anchor='w')
        label(box, 'ISO, WBFS, RVZ, WIA, GCZ or CISO. Needs Dolphin on this computer, and about 200 MB of space.', GRAY).pack(fill='x', pady=(2, 10))
        self.folder = button(box, 'Choose extracted game folder…', self.pick_folder, width=30)
        self.folder.pack(anchor='w')
        label(box, 'A folder with Race\\Common.szs in it. Used where it is. You can also drop either one here.', GRAY).pack(fill='x', pady=(2, 0))
        self.message = label(box, '', GRAY, justify='left', wraplength=510)
        self.message.config(anchor='nw')
        self.message.pack(fill='both', expand=True, pady=(12, 0))
        self.dolphin = button(box, 'Choose Dolphin.exe…', self.pick_dolphin, True, width=30)
        title_bar(win, app.dark)
        root = gamefiles.game_root()
        if root:
            self.say(f'Now using {root}', FG)
        try:
            self.drops = Drops(win)
        except OSError:
            self.drops = None

    def say(self, text, color=None):
        self.message.config(text=text, fg=color or GRAY)

    def pick_image(self):
        types = ' '.join('*' + t for t in gamefiles.IMAGE_TYPES)
        path = fd.askopenfilename(parent=self.win, title='Choose your Mario Kart Wii disc image', filetypes=[('Wii disc images', types)])
        if path:
            self.use(path)

    def pick_folder(self):
        path = fd.askdirectory(parent=self.win, title='Choose the folder your game was extracted to')
        if path:
            self.use(path)

    def pick_dolphin(self):
        path = fd.askopenfilename(parent=self.win, title='Choose Dolphin.exe', filetypes=[('Dolphin', '*.exe')])
        if not path:
            return
        if gamefiles.find_dolphin_tool(path):
            self.use(self.path, path)
        else:
            self.say('There is no DolphinTool.exe next to that file. Recent versions of Dolphin have it in the same folder as Dolphin.exe.', RED)

    def use(self, path, dolphin=None):
        """Copying takes a while, so it runs beside the window. poll() picks up the answer."""
        if self.working:
            return
        self.path, self.answer, self.working = str(path), None, True
        self.dolphin.pack_forget()
        for b in (self.image, self.folder):
            b.config(state='disabled')
        self.say('Reading the game files. From a disc image this can take a minute…', BLUE)

        def work():
            try:
                self.answer = True, gamefiles.use(self.path, dolphin, say=lambda text: None)
            except gamefiles.GameError as exc:
                self.answer = False, str(exc)
            except Exception as exc:                          # a full disk, a folder that cannot be written, ...
                self.answer = False, f'The game files could not be set up: {exc}'
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        paths = self.drops and self.drops.take()
        if paths:
            self.use(paths[0])
        if not self.answer:
            return
        (ok, text), self.answer, self.working = self.answer, None, False
        for b in (self.image, self.folder):
            b.config(state='normal')
        if ok:
            self.close()
            self.app.game_ready()
        elif text == 'NEED_DOLPHIN':
            self.say('Dolphin was not found in the usual places. It is needed to read a disc image. Show me where your Dolphin.exe is.', GOLD)
            self.dolphin.pack(anchor='w', pady=(6, 0))
        else:
            self.say(text, RED)

    def close(self):
        if self.working:
            self.say('Still copying. This window closes by itself when it is done.', BLUE)
            return
        if self.drops:
            self.drops.close()
        self.app.setup_window = None
        self.win.destroy()


class Desktop:
    def __init__(self, root):
        self.root = root
        self.source = self.folder = self.proc = self.panel = self.drops = self.lister = self.sampler = self.setup_window = self.runs_window = self.bar_paint = None
        self.history, self.files, self.metrics = [], [], {}
        self.exact = None                                      # exact time of the loaded ghost, known once the race is read
        self.locked = self.destroyed = self.closing = self.stopped = False
        self.heartbeat = self.stamp = self.timer = 0
        self.pending = self.last_note = ''
        self.inputs, self.values, self.lines, self.menus = {}, {}, {}, {}
        self.menu_on = {}
        self.more, self.rate = False, None
        root.title('Teresa')
        root.geometry('1100x760')
        root.minsize(1000, 600)
        root.protocol('WM_DELETE_WINDOW', self.close)
        try:
            root.iconbitmap(default=str(HOME / 'teresa.ico'))
        except tk.TclError:                                   # only the picture is missing
            pass
        self.look = tk.StringVar(value=gamefiles.load_settings().get('theme'))
        if self.look.get() not in THEMES:
            self.look.set(THEMES[0])
        self.theme()
        self.menu()
        self.toolbar()
        self.statusbar()
        self.main()
        self.layout()
        self.controls()
        self.render()
        self.bar_paint = MenuBar(root)
        self.paint({})
        try:
            self.drops = Drops(root)
        except OSError as exc:
            self.note.config(text=f'{exc}. Use File, Open ghost instead.')
        root.after(200, self.tick)
        if not gamefiles.game_root():
            root.after(300, self.game_setup)

    # ---------------------------------------------------------------- window
    def theme(self):
        """Switch to the look chosen under View. Light is Windows' own style; that has no dark version, so Dark is drawn here."""
        self.dark = self.look.get() == 'Dark' or self.look.get() == THEMES[0] and windows_dark()
        before = [globals()[k] for k in LIGHT]
        globals().update(DARK if self.dark else LIGHT)
        s = ttk.Style(self.root)
        if self.dark:
            self.dark_style(s)
        else:
            s.theme_use('vista' if 'vista' in s.theme_names() else 'clam')
        s.configure('.', font=(FONT, 9))
        s.configure('Treeview', rowheight=20)
        for kind in ('Frame', 'Toplevel'):                    # the ones made later
            self.root.option_add(f'*{kind}.background', BG)
        self.paint(dict(zip(before, (globals()[k] for k in LIGHT))))

    @staticmethod
    def dark_style(s):
        if 'teresa-dark' not in s.theme_names():
            s.theme_create('teresa-dark', parent='clam')
        s.theme_use('teresa-dark')
        face, over, down, line, off, blue = '#333333', '#3d3d3d', '#2a2a2a', '#4d4d4d', '#777777', '#4ea3e0'
        s.configure('.', background=BG, foreground=FG, fieldbackground=PAPER, troughcolor=BG, bordercolor=line, lightcolor=face, darkcolor=face,
                    selectbackground='#0a5a9c', selectforeground='#ffffff', insertcolor=FG, arrowcolor=FG, focuscolor=BG)
        s.map('.', foreground=[('disabled', off)])
        s.configure('TButton', background=face, padding=(4, 2), anchor='center', focuscolor=face, relief='raised')
        s.map('TButton', background=[('disabled', '#262626'), ('pressed', down), ('active', over)],
              lightcolor=[('disabled', '#262626'), ('pressed', down), ('active', over)], darkcolor=[('disabled', '#262626'), ('pressed', down), ('active', over)],
              bordercolor=[('disabled', '#383838'), ('focus', blue)])
        for kind in ('TEntry', 'TCombobox'):
            s.configure(kind, background=face, lightcolor=PAPER, darkcolor=PAPER, padding=2)
            s.map(kind, fieldbackground=[('disabled', BG), ('readonly', face if kind == 'TCombobox' else BG)], bordercolor=[('disabled', '#383838'), ('focus', blue)],
                  lightcolor=[('disabled', BG), ('readonly', face)], darkcolor=[('disabled', BG), ('readonly', face)],
                  background=[('disabled', BG), ('active', over)], arrowcolor=[('disabled', off)],
                  selectbackground=[('readonly', face)], selectforeground=[('disabled', off), ('readonly', FG)])
        s.configure('Treeview', background=PAPER, fieldbackground=PAPER, lightcolor=PAPER, darkcolor=PAPER)
        s.map('Treeview', background=[('selected', '#0a5a9c')], foreground=[('selected', '#ffffff')])
        s.configure('Treeview.Heading', background='#2a2a2a', lightcolor='#2a2a2a', darkcolor='#2a2a2a', relief='flat', padding=(4, 2))
        s.map('Treeview.Heading', background=[('active', face)])
        s.configure('TScrollbar', background='#4a4a4a', lightcolor='#4a4a4a', darkcolor='#4a4a4a', bordercolor=BG, troughcolor='#262626', gripcount=0, arrowsize=14)
        s.map('TScrollbar', background=[('disabled', BG), ('active', '#5c5c5c')], lightcolor=[('disabled', BG)], darkcolor=[('disabled', BG)], arrowcolor=[('disabled', off)])
        s.configure('TProgressbar', background=GREEN, lightcolor=GREEN, darkcolor=GREEN, troughcolor='#2d2d2d')
        s.configure('Sash', background=BG, lightcolor=BG, bordercolor=BG, gripcount=0, sashthickness=5)

    def paint(self, change):
        """Recolour what is on screen. `change` maps old colours to new ones."""
        call = self.root.tk.call
        menu = dict(background='#2a2a2a', foreground=FG, activebackground='#3f3f3f', activeforeground=FG, disabledforeground='#777777', selectcolor=FG)
        chosen = dict(Listbox=dict(background=PAPER, foreground=FG, selectbackground='#0a5a9c', selectforeground='#ffffff', highlightbackground=PAPER), Menu=menu)

        def visit(path):
            kind = str(call('winfo', 'class', path))
            if kind == 'TCombobox':
                call('ttk::combobox::PopdownWindow', path)    # makes its list now, so that it is painted too
            elif kind in chosen:
                for name, color in chosen[kind].items():
                    call(path, 'configure', f'-{name}', color if self.dark else call(path, 'configure', f'-{name}')[3])
            elif kind in ('Tk', 'Toplevel', 'Frame', 'Label', 'Canvas'):
                for name in ('-background',) + (('-foreground',) if kind == 'Label' else ()):
                    now = str(call(path, 'cget', name))
                    call(path, 'configure', name, change.get(now, now))
                if kind in ('Label', 'Canvas') and int(str(call(path, 'cget', '-borderwidth'))):
                    call(path, 'configure', '-relief', 'solid' if self.dark else 'sunken')         # sunken has a bright edge on dark
            for part in self.root.tk.splitlist(call('winfo', 'children', path)):
                visit(str(part))
        visit('.')
        app_mode(self.dark)
        for win in (self.root, *(w for w in (self.runs_window, self.setup_window and self.setup_window.win) if w and w.winfo_exists())):
            title_bar(win, self.dark)
        if self.bar_paint:
            self.bar_paint.set(self.dark)
        if hasattr(self, 'table'):
            self.table.tag_configure('record', foreground=GREEN)
            self.timeline.draw()
            self.controls()

    def set_theme(self):
        self.theme()
        try:
            gamefiles.save_setting('theme', self.look.get())
        except OSError:                                       # it still changes, but only until the app closes
            self.note.config(text='The theme could not be saved for next time.')

    def menu(self):
        bar = tk.Menu(self.root)
        self.root.config(menu=bar)
        for name in ('File', 'Search', 'View', 'Help'):
            self.menus[name] = tk.Menu(bar, tearoff=False)
            bar.add_cascade(label=name, menu=self.menus[name], underline=0)
        def when(name, fn):
            """In the dark look a line that is off can still be clicked."""
            return lambda: fn() if self.menu_on.get(name, True) else self.layout()                 # layout puts the chosen goal back
        file, search = self.menus['File'], self.menus['Search']
        file.add_command(label='Open ghost…', accelerator='Ctrl+O', command=when('Open ghost…', self.browse))
        file.add_command(label='Saved runs…', command=when('Saved runs…', self.browse_run))
        file.add_separator()
        file.add_command(label='Export selected…', accelerator='Ctrl+E', command=when('Export selected…', self.save_as))
        file.add_command(label='Open run folder', command=when('Open run folder', self.open_folder))
        file.add_separator()
        file.add_command(label='Game files…', command=when('Game files…', self.game_setup))
        file.add_separator()
        file.add_command(label='Exit', command=self.close)
        search.add_command(label='Start', accelerator='F5', command=lambda: self.start.invoke())
        search.add_command(label='Pause', command=lambda: self.pause.invoke())
        search.add_command(label='Stop', command=lambda: self.stop.invoke())
        search.add_separator()
        self.goal_name = tk.StringVar(value='Ending')
        for name in GOALS:
            search.add_radiobutton(label=name, variable=self.goal_name, value=name, command=when(name, lambda n=name: self.set_goal(n)))
        search.add_separator()
        search.add_command(label='New run from best', command=when('New run from best', self.from_best))
        for name in THEMES:
            self.menus['View'].add_radiobutton(label=name, variable=self.look, value=name, command=self.set_theme)
        self.menus['Help'].add_command(label='Guide', command=lambda: subprocess.Popen(['notepad.exe', str(HOME / 'DESKTOP.md')]))
        for keys, fn in (('<Control-o>', self.browse), ('<Control-e>', lambda: self.export.invoke()), ('<F5>', lambda: self.start.invoke())):
            self.root.bind(keys, lambda e, fn=fn: fn())

    def toolbar(self):
        bar = self.bar = tk.Frame(self.root)
        bar.pack(fill='x', padx=8, pady=(8, 6))
        self.start = button(bar, 'Start', self.launch, True, width=15)
        self.pause = button(bar, 'Pause', self.toggle, width=8)
        self.stop = button(bar, 'Stop', lambda: self.send('stop'), width=8)
        for b in (self.start, self.pause, self.stop):
            b.pack(side='left', padx=(0, 4))
        ttk.Separator(bar, orient='vertical').pack(side='left', fill='y', padx=6)
        self.toggle_more = button(bar, 'More settings', self.show_more, width=14)
        self.toggle_more.pack(side='right')
        text = label(bar, 'Search')
        text.pack(side='left', padx=(2, 5))
        self.goal_box = ttk.Combobox(bar, textvariable=self.goal_name, state='readonly', values=list(GOALS), width=11)
        self.goal_box.pack(side='left', padx=(0, 12))
        self.goal_box.bind('<<ComboboxSelected>>', lambda e: (self.set_goal(self.goal_box.get()), self.goal_box.selection_clear()))
        for part in (text, self.goal_box):
            Tip(part, '\n'.join(f'{name}: {v[0]}' for name, v in GOALS.items()))
        self.main_fields = tk.Frame(bar)
        self.main_fields.pack(side='left')
        self.more_fields = tk.Frame(self.root)
        for i in range(4):
            self.more_fields.columnconfigure(i, uniform='more')
        # Whatever the goal, one value holds the search kind: a method for the whole race, or the goal itself.
        self.values['strategy'] = tk.StringVar(value='Ending')
        self.method = 'Adaptive'
        for args in (('strategy', 'Method', None, METHODS), ('last_rows', 'Frames before the finish', 130), ('from_row', 'From frame', ''),
                     ('to_row', 'To frame', ''), ('walk_row', 'Back to frame', '')):
            self.field(self.main_fields, *args)
        self.field(self.main_fields, 'seconds', 'Time limit (0 = none)', 0)
        for args in (('workers', 'Processor cores', default_workers()), ('seed', 'Random seed', 0), ('minutes', 'Minutes per search', 10),
                     ('pop', 'Tries per round', 4096), ('focus', 'Focus frames (optional)', ''), ('beam', 'Beam width', 16),
                     ('samples', 'Edits per window', 12), ('limit', 'Recovery limit', 8), ('dedup', 'Beam selection', 'Diverse', ['Diverse', 'Legacy']),
                     ('wide', 'Recovery search', 'Standard', ['Standard', 'Wide'])):
            self.field(self.more_fields, *args)
        self.values['strategy'].trace_add('write', lambda *_: self.layout())
        for key in ('last_rows', 'from_row', 'to_row', 'walk_row'):
            self.values[key].trace_add('write', lambda *_: self.show_region())

    def field(self, parent, key, title, default, choices=None):
        line = tk.Frame(parent)
        text = label(line, title)
        text.pack(side='left', padx=(0, 5))
        v = self.values.get(key) or tk.StringVar(value=str(default))
        self.values[key] = v
        if choices:
            w = ttk.Combobox(line, textvariable=v, state='readonly', values=choices, width=9)
            w.bind('<<ComboboxSelected>>', lambda e: w.selection_clear())
        else:
            w = ttk.Entry(line, textvariable=v, width=11 if key == 'focus' else 7, justify='right')
            w.bind('<Return>', lambda e: self.start.invoke())
        w.pack(side='right')
        for part in (text, w):
            Tip(part, TIPS[key])
        self.inputs[key], self.lines[key] = w, line

    def statusbar(self):
        foot = tk.Frame(self.root)
        foot.pack(side='bottom', fill='x')
        self.stats = {}
        numbers = tk.Frame(foot)
        numbers.pack(fill='x')
        for i, key in enumerate(('best', 'gain', 'active', 'rate')):
            numbers.columnconfigure(i, weight=1, uniform='stat')
            self.stats[key] = label(numbers, padx=6, pady=2)
            self.stats[key].config(bd=1, relief='sunken')
            self.stats[key].grid(row=0, column=i, sticky='ew')
        self.badge = label(foot, 'Idle', padx=6, pady=2, width=10)
        self.badge.config(bd=1, relief='sunken')
        self.badge.pack(side='left')
        self.note = label(foot, 'Drop a three-lap .rkg ghost anywhere in this window to begin.', padx=6, pady=2)
        self.note.config(bd=1, relief='sunken')
        self.note.pack(side='left', fill='x', expand=True)

    def main(self):
        ghost = tk.Frame(self.root)
        ghost.pack(fill='x', padx=8, pady=(2, 4))
        self.open = button(ghost, 'Open ghost…', self.browse)
        self.open.pack(side='left')
        self.ghost_info = label(ghost, 'No ghost loaded')
        self.ghost_info.pack(side='left', padx=8)
        self.library = ttk.Combobox(ghost, state='readonly', width=42)
        self.library.bind('<<ComboboxSelected>>', self.choose)
        split = ttk.PanedWindow(self.root, orient='vertical')
        split.pack(fill='both', expand=True, padx=8, pady=(0, 6))
        race = tk.Frame(split)
        split.add(race, weight=3)
        self.timeline_text = label(race, '', GRAY)
        self.timeline_text.pack(side='bottom', fill='x', pady=(3, 2))
        self.timeline = Timeline(race, self)
        self.timeline.canvas.pack(fill='both', expand=True)
        found = tk.Frame(split)
        split.add(found, weight=2)
        row = tk.Frame(found)
        row.pack(side='bottom', fill='x', pady=(6, 0))
        self.export = button(row, 'Export selected…', self.save_as, width=17)
        self.export.pack(side='left')
        self.again = button(row, 'New run from best', self.from_best, width=18)
        self.again.pack(side='left', padx=4)
        Tip(self.again, 'Loads the best ghost of this run as a new starting point,\nso you can improve another part of the race.')
        self.show_folder = button(row, 'Open folder', self.open_folder, width=12)      # packed by controls() once a search has ended
        Tip(self.show_folder, 'Opens the folder of this run, with its best ghost.')
        self.progress = ttk.Progressbar(row, length=130, maximum=1)
        self.progress.pack(side='right', padx=(8, 0))
        self.detail = label(row, '', GRAY)
        self.detail.pack(side='right')
        self.stage = label(row)
        self.stage.pack(side='right', padx=(0, 10))
        box = tk.Frame(found)
        box.pack(fill='both', expand=True)
        scroll = ttk.Scrollbar(box, orient='vertical')
        scroll.pack(side='right', fill='y')
        cols = ['Found after', 'By', 'Race time', 'Step', 'Total saved']
        self.table = ttk.Treeview(box, columns=cols, show='headings', height=5, yscrollcommand=scroll.set, selectmode='browse')
        scroll.config(command=self.table.yview)
        for i, col in enumerate(cols):
            anchor = 'w' if i < 2 else 'e'
            self.table.heading(col, text=col, anchor=anchor)
            self.table.column(col, width=96, anchor=anchor)
        self.table.pack(fill='both', expand=True)
        self.table.bind('<Double-1>', lambda e: self.table.identify_row(e.y) and self.save_as())
        self.table.tag_configure('record', foreground=GREEN)

    # ------------------------------------------------------------- settings
    def section(self):
        return self.values['strategy'].get() in SECTION

    def goal(self):
        return self.values['strategy'].get() if self.section() else 'Whole race'

    def set_goal(self, name):
        self.values['strategy'].set(self.method if name == 'Whole race' else name)

    def show_more(self):
        self.more = not self.more
        self.layout()

    def layout(self):
        """Show only what the chosen goal uses."""
        goal, strategy = self.goal(), self.values['strategy'].get()
        if strategy in METHODS:
            self.method = strategy
        self.goal_name.set(goal)
        for line in self.lines.values():
            line.pack_forget()
            line.grid_forget()
        _, own, extra = GOALS[goal]
        for key in (*own, 'seconds'):
            self.lines[key].pack(side='left', padx=(0, 12))
        for i, key in enumerate(('workers', 'seed', *extra)):
            self.lines[key].grid(row=i // 4, column=i % 4, sticky='ew', padx=(0, 24), pady=2)
        self.toggle_more.config(text='Fewer settings' if self.more else 'More settings')
        if self.more:
            self.more_fields.pack(fill='x', padx=(8, 0), pady=(0, 6), after=self.bar)
        else:
            self.more_fields.pack_forget()
        self.show_region()

    def number(self, key, title, minimum, maximum, kind=int):
        try:
            n = kind(self.values[key].get())
        except ValueError:
            raise ValueError(f'Enter a number for "{title}".') from None
        if not minimum <= n <= maximum:
            raise ValueError(f'"{title}" must be between {minimum} and {maximum}.')
        return n

    @staticmethod
    def to_finish(row, finish):
        """A section ending this late is searched to the finish, scored on the real time."""
        return row >= finish - 40

    def region(self, finish):
        """(first row, last row) the settings point at, None if they are not complete."""
        def get(key):
            try:
                return int(self.values[key].get())
            except ValueError:
                return None
        goal = self.goal()
        a, b = dict(zip(GOALS, ((FRAME, finish), (finish - (get('last_rows') or finish), finish), (get('from_row'), get('to_row')),
                                (get('walk_row'), finish))))[goal]
        if goal == 'Ending' and self.locked and self.metrics.get('first_row'):
            a = self.metrics['first_row'] + FRAME
        if goal == 'Section' and b is not None and self.to_finish(b, finish):
            b = finish
        return (a, b) if a is not None and b is not None and FRAME <= a < b <= finish else None

    def region_text(self):
        if not self.timeline.data:
            return ''
        found, goal = self.region(self.timeline.data['finish']), self.goal()
        if found:
            size = f'Frames {found[0]} to ' + ('the finish' if found[1] == self.timeline.data['finish'] else str(found[1])) + f' ({(found[1] - found[0]) / 59.94:.1f} s)'
            return 'Whole race' if goal == 'Whole race' else size
        return {'Section': 'Drag here to choose a section', 'Walk back': 'Click here to choose how far back'}.get(goal, '')

    def show_region(self):
        if hasattr(self, 'timeline_text'):
            self.timeline.draw()
            self.timeline_text.config(text=self.region_text())

    def can_pick(self):
        return bool(self.source and not self.proc and not self.locked and self.section())

    def pick(self, a, b):
        """A click or drag on the timeline."""
        end, goal = self.timeline.data['finish'], self.goal()
        if goal == 'Ending':
            self.values['last_rows'].set(str(min(max(end - a, 10), end - FRAME - 10)))
        elif goal == 'Walk back':
            self.values['walk_row'].set(str(min(max(a, FRAME + 10), end - 10)))
        else:
            a, b = min(max(a, FRAME + 10), end - 60), max(b, FRAME + 20)
            b = end if self.to_finish(max(b, a + 10), end) else b
            self.values['from_row'].set(str(a))
            self.values['to_row'].set(str(max(b, a + 10)))

    def section_command(self):
        """Arguments of section_search.py for the chosen settings."""
        goal = self.goal()
        cmd = ['--workers', self.number('workers', 'Processor cores', 1, max(64, os.cpu_count() or 1)),
               '--seed', self.number('seed', 'Random seed', 0, 2147483647), '--minutes', self.number('minutes', 'Minutes per search', .05, 1440, float),
               '--pop', self.number('pop', 'Tries per round', 96, 32768)]
        if goal == 'Ending':
            cmd += ['--last', self.number('last_rows', 'Frames before the finish', 10, 20000), '--repeat']
        elif goal == 'Walk back':
            cmd += ['--walk', self.number('walk_row', 'Back to frame', FRAME + 10, 20000)]
        else:
            a, b = self.number('from_row', 'From frame', FRAME + 10, 20000), self.number('to_row', 'To frame', FRAME + 10, 20000)
            if b <= a:
                raise ValueError('"To frame" must be after "From frame".')
            data = self.timeline.data
            to_finish = data and self.to_finish(b, data['finish'])
            cmd += ['--from', a, '--repeat'] if to_finish else ['--from', a, '--to', b, '--carry']
            focus = self.values['focus'].get().strip()
            if focus:
                try:
                    x, y = [int(n) for n in focus.replace(',', '-').split('-')]
                except ValueError:
                    raise ValueError('Write the focus frames as two numbers, like 5863-5895, or leave them empty.') from None
                if not a <= x < y <= b:
                    raise ValueError('The focus frames must be inside the section.')
                cmd += ['--focus', f'{x},{y}']
        return [str(x) for x in cmd]

    def controls(self):
        running = self.proc is not None
        paused = bool(self.metrics.get('paused'))

        def state(widget, on, **more):
            widget.config(state='normal' if on else 'disabled', **more)
        ready = bool(self.source and not running)
        state(self.open, not running)
        self.library.config(state='disabled' if running else 'readonly')
        state(self.start, ready, text='Running' if running else 'Continue run' if self.locked else 'Start')
        state(self.pause, running and not self.pending, text='Resume' if paused else 'Pause')
        state(self.stop, running and self.pending != 'stop')
        state(self.export, bool(self.history))
        state(self.again, bool(not running and self.locked and len(self.history) > 1))
        if not running and self.folder and self.folder.exists():
            self.show_folder.pack(side='left', after=self.again)
        else:
            self.show_folder.pack_forget()
        self.goal_box.config(state='disabled' if running or self.locked else 'readonly')
        file, search = self.menus['File'], self.menus['Search']
        for menu, name, on in ((file, 'Open ghost…', not running), (file, 'Saved runs…', not running), (file, 'Game files…', not running),
                               (file, 'Export selected…', self.history), (file, 'Open run folder', self.folder and self.folder.exists()),
                               (search, 'Start', ready), (search, 'Pause', running and not self.pending), (search, 'Stop', running and self.pending != 'stop'),
                               (search, 'New run from best', not running and self.locked and len(self.history) > 1),
                               *((search, name, not running and not self.locked) for name in GOALS)):
            self.menu_on[name] = bool(on)
            if self.dark:                                     # Tk gives disabled lines a white shadow, so they are only grey and do nothing
                look = {} if on else dict(foreground='#777777', activeforeground='#777777', activebackground='#2a2a2a')
                menu.entryconfig(name, state='normal', **{k: look.get(k, '') for k in ('foreground', 'activeforeground', 'activebackground')})
            else:
                menu.entryconfig(name, state='normal' if on else 'disabled', foreground='', activeforeground='', activebackground='')
        for key, w in self.inputs.items():
            normal = 'readonly' if isinstance(w, ttk.Combobox) else 'normal'
            w.config(state='disabled' if running or (self.locked and key != 'seconds') else normal)

    # ------------------------------------------------------------ game files
    def game_setup(self):
        if self.destroyed or self.proc:
            return
        if self.setup_window:
            self.setup_window.win.lift()
        else:
            self.setup_window = GameSetup(self)

    def game_ready(self):
        self.note.config(text='The game files are ready.' + ('' if self.source else ' Now drop a three-lap .rkg ghost anywhere in this window.'))
        if self.source:
            self.scan()

    # ---------------------------------------------------------------- ghosts
    def browse(self, event=None):
        if self.proc:
            return
        paths = fd.askopenfilenames(title='Choose a ghost', filetypes=[('Mario Kart Wii ghosts', '*.rkg')])
        if paths:
            self.load([Path(p) for p in paths])

    def load(self, paths):
        if self.proc:
            self.note.config(text='Stop the search before loading another ghost.')
            return
        if len(paths) == 1 and (paths[0].suffix.lower() in gamefiles.IMAGE_TYPES or (paths[0].is_dir() and gamefiles.find_root(paths[0]))):
            self.game_setup()
            return self.setup_window.use(paths[0])
        if len(paths) == 1 and (paths[0] / 'checkpoint.json').is_file():
            return self.open_run(paths[0])
        files = []
        for p in paths:
            files.extend(sorted(p.glob('*.rkg')) if p.is_dir() else [p])
        good, illegal = [], None
        for p in dict.fromkeys(files):
            try:
                if p.suffix.lower() != '.rkg' or p.stat().st_size > 1024 * 1024:
                    continue
                data = p.read_bytes()
                h = parse_rkg(data)
                if h['driftAuto'] or h['laps'] != 3 or not h['timeMs']:
                    continue
                decode_rkg_bytes(data, p)
                good.append((p.resolve(), h))
            except IllegalInputs as exc:
                illegal = exc
            except Exception:
                continue
        if not good:
            mb.showerror('This ghost cannot be used', str(illegal) if illegal else 'Choose a finished three-lap .rkg ghost driven with manual drift.')
            return
        self.files = good
        self.library.config(values=[p.name for p, h in good])
        self.library.current(0)
        if len(good) > 1:
            self.library.pack(side='right')
        else:
            self.library.pack_forget()
        self.choose()
        if len(files) > 1:
            skipped = len(files) - len(good)
            self.note.config(text=f'{len(good)} ghosts loaded' + (f', {skipped} skipped' if skipped else '') + '. Choose one from the list.')

    def choose(self, event=None):
        i = self.library.current()
        if i < 0 or self.proc:
            return
        self.source, h = self.files[i]
        self.exact = None
        self.folder, self.locked, self.history, self.metrics, self.sampler = None, False, [], {}, None
        self.ghost_info.config(text=', '.join((COURSES.get(h['course'], 'Unknown track'), CHARACTERS.get(h['character'], '?'),
                                               VEHICLES.get(h['vehicle'], '?'), clock(h['timeMs']))))
        self.badge.config(text='Ready', fg=FG)
        self.note.config(text=self.source.name)
        self.stage.config(text='')
        self.scan()
        self.render()
        self.controls()

    def scan(self):
        """Read the race for the timeline, in the background."""
        self.end_scan()
        if not gamefiles.game_root():
            self.timeline.set(None, 'The race shows here once the game files are set up.')
            self.game_setup()
            return
        self.timeline.set(None, 'Reading the race…')
        cmd, opts = child('section')
        self.listing = tempfile.TemporaryFile()                # a pipe would fill up and block
        self.lister = subprocess.Popen([*cmd, str(self.source), '--list', '--json', '--workers', '1'],
                                       stdout=self.listing, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONIOENCODING='utf-8'), **opts)

    def end_scan(self):
        if self.lister:
            self.lister.kill()
            self.listing.close()
        self.lister = None

    def scanned(self):
        self.listing.seek(0)
        text = self.listing.read().decode('utf8', 'replace').strip()
        failed = self.lister.returncode
        self.listing.close()
        self.lister = None
        try:
            if failed:
                raise ValueError(text.splitlines()[-1].removeprefix('ERROR: ') if text else 'the replay ended unexpectedly')
            data = json.loads(text)
            self.timeline.set(data)
            self.exact = data['exact_ms']
            self.render(False)
        except ValueError as exc:
            self.timeline.set(None, f'The race could not be read: {exc}')
        self.show_region()

    def open_folder(self):
        try:
            os.startfile(self.folder)
        except OSError as exc:
            mb.showerror('Cannot open the folder', str(exc))

    def from_best(self):
        folder = self.folder
        self.load([folder / self.history[-1]['file']])
        self.note.config(text=f'New run from the best ghost of {folder.name}. Choose what to improve next.')

    # ------------------------------------------------------------ saved runs
    def browse_run(self):
        win = self.runs_window = tk.Toplevel(self.root)
        win.title('Saved runs')
        win.geometry(f'820x480+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 60}')
        win.minsize(640, 300)
        win.transient(self.root)
        found = []
        for f in RUNS.glob('*/checkpoint.json'):
            try:
                found.append((f.stat().st_mtime, f.parent))
            except OSError:
                continue
        found.sort(reverse=True)
        foot = tk.Frame(win)
        foot.pack(side='bottom', fill='x', padx=10, pady=10)
        frame = tk.Frame(win)
        frame.pack(fill='both', expand=True, padx=10, pady=(10, 0))
        bar = ttk.Scrollbar(frame, orient='vertical')
        bar.pack(side='right', fill='y')
        cols = [('Last used', 130, 'w'), ('Track', 190, 'w'), ('Goal', 100, 'w'), ('Start', 90, 'e'), ('Best', 90, 'e'), ('Saved', 110, 'e')]
        table = win.table = ttk.Treeview(frame, columns=[c[0] for c in cols], show='headings', yscrollcommand=bar.set, selectmode='browse')
        bar.config(command=table.yview)
        for name, width, anchor in cols:
            table.heading(name, text=name, anchor=anchor)
            table.column(name, width=width, anchor=anchor)
        table.pack(fill='both', expand=True)
        folders = {}
        for when, folder in found[:200]:
            try:
                state = read(folder / 'checkpoint.json')
                first, last = state['history'][0], state['history'][-1]
                track = COURSES.get(parse_rkg((folder / 'input.rkg').read_bytes())['course'], '?')
                item = table.insert('', 'end', values=(datetime.fromtimestamp(when).strftime('%d %b %Y  %H:%M'), track,
                    state.get('strategy', 'adaptive').capitalize(), clock(first['ms']), clock(last['ms']), f'{crossing(first) - crossing(last):.3f} ms'))
                folders[item] = folder
            except (OSError, ValueError, KeyError, IndexError):
                continue
        if folders:
            table.selection_set(next(iter(folders)))
        else:
            tk.Label(frame, text='No saved runs yet. They appear here after your first search.', fg=GRAY, bg=PAPER, font=(FONT, 9)).place(relx=.5, rely=.5, anchor='center')

        def use(event=None):
            if event is not None and not table.identify_row(event.y):
                return
            chosen = table.selection()
            if chosen:
                win.destroy()
                self.open_run(folders[chosen[0]])

        def elsewhere():
            folder = fd.askdirectory(parent=win, initialdir=RUNS, title='Choose a run folder')
            if folder:
                win.destroy()
                self.open_run(Path(folder))
        go = win.go = button(foot, 'Open run', use, True)
        go.pack(side='right')
        if not folders:
            go.config(state='disabled')
        button(foot, 'Other folder…', elsewhere).pack(side='left')
        table.bind('<Double-1>', use)
        win.bind('<Return>', lambda e: use())
        win.bind('<Escape>', lambda e: win.destroy())
        table.focus_set()
        title_bar(win, self.dark)

    def open_run(self, folder):
        try:
            state = read(folder / 'checkpoint.json')
            if state['version'] != 1 or not state['history']:
                raise ValueError('This checkpoint cannot be read.')
            source = folder / 'input.rkg'
            self.load([source])
            if self.source != source.resolve():
                return
            self.locked, self.folder = True, folder
            if state.get('kind') == 'section':
                saved = state['settings']
                def shown(n):                                 # runs are saved in rows from GO
                    return None if n is None or n == 'finish' else int(n) + FRAME
                fields = dict(workers=saved['workers'], seed=saved['seed'], minutes=saved['minutes'], pop=saved['pop'], from_row=shown(saved.get('start')),
                              to_row=shown(saved['to']), walk_row=shown(saved.get('walk')), last_rows=saved.get('last_rows'),
                              focus='-'.join(str(shown(n)) for n in (saved.get('focus') or '').split(',') if n))
                for key, value in fields.items():
                    self.values[key].set('' if value is None else value)
            else:
                for key, value in state['options'].items():
                    if key in self.values:
                        self.values[key].set({'wide': 'Wide' if value else 'Standard', 'dedup': str(value).title()}.get(key, value))
            self.values['strategy'].set(state.get('strategy', 'adaptive').capitalize())
            self.snapshot(state)
            self.badge.config(text='Saved', fg=FG)
            self.note.config(text='Settings are fixed for a saved run. Only the time limit can change.')
            self.show_region()
            self.controls()
        except Exception as exc:
            mb.showerror('Cannot open this run', str(exc))

    # --------------------------------------------------------------- running
    def launch(self):
        if not self.source or self.proc:
            return
        if not gamefiles.game_root():
            return self.game_setup()
        try:
            seconds = parse_time(self.values['seconds'].get())
            cmd, opts = child('section' if self.section() else 'race')
            folder = self.folder
            if self.locked:
                cmd += ['--resume', str(self.folder)]
            elif self.section():
                folder = RUNS / datetime.now().strftime('desktop-section-%Y%m%d-%H%M%S-%f')
                cmd += [str(self.source), '--out', str(folder), *self.section_command()]
            else:
                folder = RUNS / datetime.now().strftime('desktop-%Y%m%d-%H%M%S-%f')
                cmd += [str(self.source), '--mode', 'continuous', '--out', str(folder)]
                for key, title, low, high in (('workers', 'Processor cores', 1, max(64, os.cpu_count() or 1)), ('beam', 'Beam width', 1, 2048),
                                              ('samples', 'Edits per window', 1, 4096), ('limit', 'Recovery limit', 1, 4096),
                                              ('seed', 'Random seed', 0, 2147483647)):
                    cmd += ['--' + key, str(self.number(key, title, low, high))]
                cmd += ['--dedup', self.values['dedup'].get().lower()]
                if self.values['wide'].get() == 'Wide':
                    cmd.append('--wide')
            if seconds:
                cmd += ['--seconds', str(seconds)]
            self.folder = folder
            self.panel = tempfile.TemporaryDirectory(prefix='teresa-ui-')
            self.ipc = Path(self.panel.name)
            (self.ipc / 'command').write_text('run')
            (self.ipc / 'alive').touch()
            env = dict(os.environ, KINOKO_PANEL=str(self.ipc), KINOKO_STRATEGY=self.values['strategy'].get().lower(), PYTHONIOENCODING='utf-8')
            with (self.ipc / 'log').open('wb') as log:
                self.proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, **opts)
            self.timer, self.heartbeat, self.stamp = seconds, 0, 0
            self.last_note = self.pending = ''
            self.sampler, self.stopped = None, False
            self.metrics['paused'] = False
            self.badge.config(text='Starting', fg=FG)
            self.note.config(text='Checking the ghost in Kinoko…')
            self.controls()
        except Exception as exc:
            if self.panel and not self.proc:
                self.panel.cleanup()
                self.panel = None
            mb.showerror('Cannot start', str(exc))

    def send(self, verb):
        if self.proc is None:
            return
        try:
            f = self.ipc / 'request'
            f.write_text(verb)
            f.replace(self.ipc / 'command')
        except PermissionError:
            self.root.after(60, lambda: self.send(verb) if self.proc and self.pending != 'stop' else None)
            return
        self.pending = verb
        self.stopped |= verb == 'stop'
        self.badge.config(text=dict(stop='Stopping', pause='Pausing', run='Resuming')[verb], fg=FG)
        self.controls()

    def toggle(self):
        self.send('run' if self.metrics.get('paused') else 'pause')

    def snapshot(self, state):
        changed = self.history != state['history']
        self.history = state['history']
        self.metrics.update(seconds=state['seconds'], frames=state['frames'], stages=sum(state['planner']['count'].values()),
                            sections=state['sections']['turn'], ms=self.history[-1]['ms'], first_row=state.get('settings', {}).get('start'))
        self.render(changed)

    def tick(self):
        try:
            if self.look.get() == THEMES[0] and windows_dark() != self.dark:
                self.theme()                                  # Windows was switched meanwhile
            if self.lister is not None and self.lister.poll() is not None:
                self.scanned()
            if self.setup_window:
                self.setup_window.poll()
            if self.proc is not None:
                self.follow()
        finally:
            if not self.destroyed:
                self.root.after(250, self.tick)
        paths = self.drops and self.drops.take()
        if paths:                                             # last, because an error message waits for a click
            self.load(paths)

    def follow(self):
        """Take over what the running search has written."""
        done = self.proc.poll()
        if done is None and time.monotonic() >= self.heartbeat:
            (self.ipc / 'alive').touch()
            self.heartbeat = time.monotonic() + 4
        try:
            file = self.folder / 'checkpoint.json'
            stamp = file.stat().st_mtime_ns
            if stamp != self.stamp or done is not None:
                state = read(file)
                self.locked = True
                self.snapshot(state)
                self.stamp = stamp
            msg = read(self.ipc / 'status.json')
            self.last_note = msg.get('note', '')
            if done is None:
                self.metrics.update(msg)
                if self.pending == ('pause' if msg['paused'] else 'run'):
                    self.pending = ''
                if not self.pending:
                    self.badge.config(text='Paused' if msg['paused'] else 'Running', fg=FG)
                left = f", {duration(max(0, self.timer - msg['session']))} left" if self.timer else ''
                self.stage.config(text=msg['stage'].capitalize() + left)
                self.note.config(text='Paused. The search clock is stopped too.' if msg['paused']
                                 else self.last_note or 'Faster ghosts are saved as soon as they are found.')
                self.render(False)
                self.controls()
        except (OSError, json.JSONDecodeError):
            pass
        if done is not None:
            self.finished(done)

    def finished(self, code):
        log = (self.ipc / 'log').read_text(encoding='utf8', errors='replace').strip()
        self.panel.cleanup()
        self.panel = self.proc = None
        self.metrics.update(paused=False, search_limit=0)
        self.pending = ''
        ended = self.section() and not self.stopped
        saved = len(self.history) > 1
        self.badge.config(text='Error' if code else 'Finished' if ended else 'Stopped', fg=RED if code else FG)
        self.stage.config(text='')
        if code:
            self.note.config(text='The search ended with an error.')
        elif ended and self.last_note and not self.last_note.startswith('Searching'):
            self.note.config(text=self.last_note)
        else:
            self.note.config(text='Saved. Export the ghost, continue this run, or start a new run from the best.' if saved
                             else 'No faster finish yet. Continue this run, or load the ghost again to try something else.')
        self.render(False)
        self.controls()
        if code and not self.closing:
            mb.showerror('The search stopped', log[-900:] or 'The search process ended unexpectedly.')
        if self.closing:
            self.close()

    # --------------------------------------------------------------- display
    def render(self, table=True):
        m = self.metrics
        t, frames = m.get('seconds', 0), m.get('frames', 0)
        initial = crossing(self.history[0]) if self.history else 0
        best = crossing(self.history[-1]) if self.history else 0
        gain, when = initial - best, self.history[-1]['seconds'] if len(self.history) > 1 else None
        start = dict(ms=self.files[self.library.current()][1]['timeMs'], exact_ms=self.exact) if self.exact is not None else None
        row = self.history[-1] if self.history else start      # before a run, the loaded ghost is the best one
        if row:
            # The shown time is the exact one rounded up, so the next one down starts at the whole millisecond below.
            ms = row['ms']
            self.stats['best'].config(text=f'Best {clock(ms)}, {crossing(row) - ms + 1:.3f} ms to {clock(ms - 1)}')
        else:
            self.stats['best'].config(text='Best time')
        if self.history:
            self.stats['gain'].config(text=f"Saved {gain:.4f} ms from {clock(self.history[0]['ms'])}", fg=GREEN if gain > 0 else FG)
        else:
            self.stats['gain'].config(text='Time saved', fg=FG)
        self.stats['active'].config(text=f'Active {duration(t)}' + (f', last gain {duration(max(0, t - when))} ago' if when is not None
                                                                    else ', no gain yet' if self.history else ''))
        if not self.proc or m.get('paused'):
            self.rate = None
        elif not self.sampler:
            self.sampler = t, frames
        elif t - self.sampler[0] >= 1:
            self.rate = max(0, (frames - self.sampler[1]) / (t - self.sampler[0]))
            self.sampler = t, frames
        speed = [f'{self.rate / 1e6:.2f} M frames/s'] if self.rate is not None else []
        self.stats['rate'].config(text=', '.join(speed + [f'{frames / 1e6:,.0f} M tried'] if frames else speed) or 'Search speed')
        limit = m.get('search_limit') or 0
        parts = []
        if self.section() and self.proc and limit:
            parts = [f"Search {m.get('stages', 0)}: {duration(m['search_seconds'])[3:]} of {duration(limit)[3:] if limit < 3600 else duration(limit)}",
                     f"{m.get('valid', 0):.0%} of tries count"]
            if m.get('goal') != 'finish' and m.get('lead') is not None:
                parts.insert(1, f"best score {m['lead']:+.2f} ms at frame {m['goal']}")
        elif self.history:
            words = (('search', 'searches'), ('round', 'rounds')) if self.section() else (('stage', 'stages'), ('window', 'windows'))
            parts = [f'{n:,} {one if n == 1 else many}' for n, (one, many) in zip((m.get('stages', 0), m.get('sections', 0)), words)]
        self.detail.config(text=', '.join(parts))
        self.progress['value'] = min(1, m['search_seconds'] / limit) if limit and self.proc else 0
        if table:
            sel = self.table.selection()
            follow = not sel or self.table.index(sel[0]) == 0
            self.table.delete(*self.table.get_children())
            for i, r in enumerate(self.history):
                step = crossing(self.history[i - 1]) - crossing(r) if i else 0
                self.table.insert('', 0, iid=str(i), values=(duration(r['seconds']) if i else 'Start', r['stage'].capitalize() if i else 'Your ghost',
                    clock(r['ms']), f'{step:.4f} ms' if i else '—', f'{initial - crossing(r):.4f} ms' if i else '—'),
                    tags=('record',) if i and i == len(self.history) - 1 else ())
            if self.history:
                self.table.selection_set(str(len(self.history) - 1) if follow else sel[0])

    def export_name(self, src, r):
        """Such as MH-Flame-Runner-1m40s853.rkg."""
        s, ms = divmod(r['ms'], 1000)
        return ghost_name(parse_rkg(src.read_bytes()), f'{s // 60}m{s % 60:02d}s{ms:03d}')

    def save_as(self):
        selected = self.table.selection()
        if not selected:
            return
        r = self.history[int(selected[0])]
        src = self.folder / r['file']
        if (src.name not in ('input.rkg', f"best-{r['ms']}.rkg", best_name(r['ms'], r.get('exact_ms', 0)))
                or src.resolve().parent != self.folder.resolve()):
            return mb.showerror('Export', 'This run names a file that does not belong to it.')
        dst = fd.asksaveasfilename(initialfile=self.export_name(src, r), defaultextension='.rkg', filetypes=[('Ghost', '*.rkg')])
        if dst:
            try:
                if Path(dst).resolve().parent == self.folder.resolve():
                    raise ValueError('Choose a folder outside this run.')
                shutil.copyfile(src, dst)
                self.note.config(text='Exported ' + Path(dst).name)
            except Exception as exc:
                mb.showerror('Export', str(exc))

    def close(self):
        if self.proc:
            if self.closing or not mb.askyesno('Stop and close', 'Stop the search and close? Everything found so far is saved.'):
                return
            self.closing = True
            self.send('stop')
            return
        self.end_scan()
        if self.setup_window and self.setup_window.drops:
            self.setup_window.drops.close()
        if self.drops:
            self.drops.close()
        self.bar_paint.close()
        self.destroyed = True
        self.root.destroy()


def selftest(root, app, ghost, report):
    """Teresa.exe --selftest GHOST REPORT: one short search of each kind, then the result as a file. For trying a build."""
    def problem(kind, text):
        raise RuntimeError(f'{kind}: {text}')
    result = {}
    mb.showerror, root.report_callback_exception = problem, lambda *exc: result.update(error=repr(exc[1]))
    end = time.monotonic() + 90

    def wait(done):
        while not done():
            if result or time.monotonic() > end:
                raise RuntimeError(result.get('error') or 'timed out: ' + app.note.cget('text'))
            root.update()
            time.sleep(.03)
    try:
        app.load([Path(ghost).resolve()])
        wait(lambda: app.timeline.data)
        runs = {}
        for goal in ('Whole race', 'Ending'):
            app.load([Path(ghost).resolve()])
            app.set_goal(goal)
            app.values['seconds'].set('8s')
            app.start.invoke()
            wait(lambda: app.proc is None)
            runs[goal] = dict(folder=str(app.folder), frames=app.metrics.get('frames', 0), start=crossing(app.history[0]), best=crossing(app.history[-1]))
        result = dict(ok=all(r['frames'] > 0 for r in runs.values()), runs=runs)
    except Exception as exc:
        result = dict(ok=False, error=str(exc))
    Path(report).write_text(json.dumps(result, indent=2), encoding='utf-8')
    if app.proc:
        app.send('stop')
        app.proc.wait(timeout=20)
        app.proc = None
    app.close()


def main():
    os.chdir(HOME)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Teresa.Desktop')      # its own taskbar button and icon
    root = tk.Tk()
    app = Desktop(root)
    if sys.argv[1:2] == ['--selftest'] and len(sys.argv) == 4:
        return selftest(root, app, *sys.argv[2:])
    if sys.argv[1:]:
        root.after(100, app.load, [Path(s).resolve() for s in sys.argv[1:]])
    root.mainloop()


if __name__ == '__main__':
    main()
