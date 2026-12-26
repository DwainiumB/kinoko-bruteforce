"""Light, Dark and Match Windows: colours, the saved choice, and menu lines that are off.     (a few seconds, no search)"""
import tkinter as tk
import desktop as ui


def colours(root):
    """Every colour in use by the plain Tk widgets."""
    found = set()

    def visit(w):
        for name in ('background', 'foreground'):
            if name in w.keys() and w.winfo_class() in ('Tk', 'Toplevel', 'Frame', 'Label', 'Canvas'):
                found.add(str(w.cget(name)))
        for part in root.tk.splitlist(root.tk.call('winfo', 'children', w)):
            if 'popdown' not in str(part) and '#' not in str(part):
                visit(root.nametowidget(part))
    visit(root)
    return found


def main():
    saved, settings, windows = [], {}, [False]
    ui.gamefiles.load_settings = lambda: dict(settings)
    ui.gamefiles.save_setting = lambda key, value: saved.append((key, value))
    ui.gamefiles.game_root = lambda: 'x'
    ui.windows_dark = lambda: windows[0]
    root = tk.Tk()
    root.geometry('+2200+40')
    app = ui.Desktop(root)
    assert app.look.get() == 'Match Windows' and not app.dark
    light = colours(root)
    windows[0] = True
    root.after(700, root.quit)
    root.mainloop()
    assert app.dark                                           # followed Windows while open
    assert colours(root) <= set(ui.DARK.values()), colours(root) - set(ui.DARK.values())
    app.browse_run()
    app.game_setup()
    root.update()
    assert colours(root) <= set(ui.DARK.values()), colours(root) - set(ui.DARK.values())
    app.menus['View'].invoke('Light')                         # with both windows open
    root.update()
    assert not colours(root) & set(ui.DARK.values()), colours(root) & set(ui.DARK.values())
    app.runs_window.destroy()
    app.setup_window.close()
    assert colours(root) == light and saved == [('theme', 'Light')]
    assert app.menus['File'].entrycget('Export selected…', 'state') == 'disabled'
    app.menus['View'].invoke('Dark')
    opened = []
    ui.os.startfile = opened.append
    app.menus['File'].invoke('Open run folder')               # off, only drawn grey
    app.menu_on['Section'] = False
    app.menus['Search'].invoke('Section')
    assert not opened and app.goal_name.get() == app.goal() == 'Ending'
    app.close()
    settings['theme'] = 'Dark'
    windows[0] = False
    root = tk.Tk()
    app = ui.Desktop(root)
    assert app.dark
    app.close()
    print('PASSED')


if __name__ == '__main__':
    main()
