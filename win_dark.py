"""Dark title bar, menu bar and menu borders for a Tk window. Windows draws these itself, so Tk cannot colour them.

The menu messages and the app mode are not documented by Microsoft, but Windows has used them since 2019. Where they are
missing, those parts simply stay light."""
import ctypes as C
from ctypes import wintypes as W
import sys
import winreg

from win_drop import Proc, common, user

gdi, dwm = C.WinDLL('gdi32'), C.WinDLL('dwmapi')
BACK, HOT, TEXT = 0x202020, 0x3f3f3f, 0xf0f0f0                # the same greys as DARK in desktop.py
MENU = -3
for fn, result, args in ((gdi.CreateSolidBrush, W.HBRUSH, [W.COLORREF]), (gdi.SetTextColor, W.COLORREF, [W.HDC, W.COLORREF]),
                         (gdi.SetBkMode, C.c_int, [W.HDC, C.c_int]), (user.FillRect, C.c_int, [W.HDC, C.POINTER(W.RECT), W.HBRUSH]),
                         (user.GetWindowRect, W.BOOL, [W.HWND, C.POINTER(W.RECT)]), (user.GetWindowDC, W.HDC, [W.HWND]),
                         (user.ReleaseDC, C.c_int, [W.HWND, W.HDC]), (user.DrawMenuBar, W.BOOL, [W.HWND]), (user.SetMenuInfo, W.BOOL, [W.HMENU, C.c_void_p]),
                         (user.GetMenuBarInfo, W.BOOL, [W.HWND, W.LONG, W.LONG, C.c_void_p]),
                         (user.GetMenuStringW, C.c_int, [W.HMENU, W.UINT, W.LPWSTR, C.c_int, W.UINT]),
                         (user.DrawTextW, C.c_int, [W.HDC, W.LPCWSTR, C.c_int, C.POINTER(W.RECT), W.UINT]),
                         (dwm.DwmSetWindowAttribute, C.c_long, [W.HWND, W.DWORD, C.c_void_p, W.DWORD])):
    fn.restype, fn.argtypes = result, args
BRUSH, HOT_BRUSH, LIST_BRUSH = (gdi.CreateSolidBrush(c) for c in (BACK, HOT, 0x2a2a2a))


class MenuInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('mask', W.DWORD), ('style', W.DWORD), ('height', W.UINT), ('brush', W.HBRUSH), ('help', W.DWORD),
                ('data', C.c_size_t)]


class BarInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('bar', W.RECT), ('menu', W.HMENU), ('window', W.HWND), ('focus', W.DWORD)]


class DrawMenu(C.Structure):
    _fields_ = [('menu', W.HMENU), ('dc', W.HDC), ('flags', W.DWORD)]


class DrawItem(C.Structure):
    _fields_ = [('kind', W.UINT), ('control', W.UINT), ('id', W.UINT), ('action', W.UINT), ('state', W.UINT), ('window', W.HWND), ('item_dc', W.HDC),
                ('rect', W.RECT), ('data', C.c_size_t), ('draw', DrawMenu), ('position', C.c_int)]


def windows_dark():
    """Whether Windows is set to dark apps."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return not winreg.QueryValueEx(key, 'AppsUseLightTheme')[0]
    except OSError:
        return False


def app_mode(dark):
    """Borders of the menus."""
    if sys.getwindowsversion().build >= 18362:
        try:
            theme = C.WinDLL('uxtheme')
            theme[135](2 if dark else 3)                      # SetPreferredAppMode: force dark, force light
            theme[136]()                                      # FlushMenuThemes
        except (OSError, AttributeError):
            pass


def handle(win):
    win.update_idletasks()
    return user.GetAncestor(win.winfo_id(), 2)


def title_bar(win, dark):
    value = C.c_int(dark)
    dwm.DwmSetWindowAttribute(handle(win), 20, C.byref(value), 4)


class MenuBar:
    """Draws the menu bar of a window while .dark is set."""

    def __init__(self, win):
        self.hwnd, self.dark = handle(win), False

        # Runs inside Tk's event loop, so nothing here may call Tk (see win_drop.py).
        @Proc
        def callback(hwnd, msg, w, l, ident, unused):
            if self.dark and msg == 0x91:                     # the bar behind the names
                self.fill(hwnd, C.cast(l, C.POINTER(DrawMenu)).contents.dc)
                return 0
            if self.dark and msg == 0x92:                     # one name
                self.name(C.cast(l, C.POINTER(DrawItem)).contents)
                return 0
            if msg == 0x117:                                  # a menu opens: the edge around its lines
                user.SetMenuInfo(w, C.byref(MenuInfo(C.sizeof(MenuInfo), 2, brush=LIST_BRUSH if self.dark else None)))
            answer = common.DefSubclassProc(hwnd, msg, w, l)
            if self.dark and msg in (0x85, 0x86):             # Windows leaves a light line under the bar
                dc = user.GetWindowDC(hwnd)
                self.fill(hwnd, dc, line=True)
                user.ReleaseDC(hwnd, dc)
            return answer
        self.proc = callback
        common.SetWindowSubclass(self.hwnd, self.proc, 2, 0)

    def fill(self, hwnd, dc, line=False):
        info, frame = BarInfo(C.sizeof(BarInfo)), W.RECT()
        if user.GetMenuBarInfo(hwnd, MENU, 0, C.byref(info)) and user.GetWindowRect(hwnd, C.byref(frame)):
            bar = info.bar
            top, bottom = (bar.bottom, bar.bottom + 1) if line else (bar.top, bar.bottom)
            user.FillRect(dc, W.RECT(bar.left - frame.left, top - frame.top, bar.right - frame.left, bottom - frame.top), BRUSH)

    @staticmethod
    def name(item):
        text, dc = C.create_unicode_buffer(64), item.draw.dc
        user.GetMenuStringW(item.draw.menu, item.position, text, 64, 0x400)
        user.FillRect(dc, item.rect, HOT_BRUSH if item.state & 0x41 else BRUSH)              # selected or under the mouse
        gdi.SetBkMode(dc, 1)
        gdi.SetTextColor(dc, TEXT)
        user.DrawTextW(dc, text, -1, item.rect, 0x25 | (0x100000 if item.state & 0x100 else 0))    # centred; underline only after Alt

    def set(self, dark):
        self.dark = dark
        user.DrawMenuBar(self.hwnd)

    def close(self):
        common.RemoveWindowSubclass(self.hwnd, self.proc, 2)
