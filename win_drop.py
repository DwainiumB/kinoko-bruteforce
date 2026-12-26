"""Windows Explorer file drops for a Tk toplevel, using the shell's Unicode paths."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path

shell=C.WinDLL('shell32')
common=C.WinDLL('comctl32')
user=C.WinDLL('user32')
uintp=C.c_size_t
result=C.c_ssize_t
Proc=C.WINFUNCTYPE(result,W.HWND,W.UINT,W.WPARAM,W.LPARAM,uintp,uintp)
user.GetAncestor.argtypes=[W.HWND,W.UINT]
user.GetAncestor.restype=W.HWND
common.SetWindowSubclass.argtypes=[W.HWND,Proc,uintp,uintp]
common.RemoveWindowSubclass.argtypes=[W.HWND,Proc,uintp]
common.DefSubclassProc.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
common.DefSubclassProc.restype=result
shell.DragAcceptFiles.argtypes=[W.HWND,W.BOOL]
shell.DragFinish.argtypes=[W.HANDLE]
shell.DragQueryFileW.argtypes=[W.HANDLE,W.UINT,W.LPWSTR,W.UINT]
shell.DragQueryFileW.restype=W.UINT

class Drops:
    def __init__(self,root):
        self.waiting=[]
        root.update_idletasks()
        self.hwnd=user.GetAncestor(root.winfo_id(),2)
        # Runs inside Tk's event loop. Calling Tk from here aborts Python, so only note the paths.
        @Proc
        def callback(hwnd,msg,w,l,ident,unused):
            if msg==0x233:
                try:
                    paths=[]
                    for i in range(shell.DragQueryFileW(w,0xffffffff,None,0)):
                        n=shell.DragQueryFileW(w,i,None,0)
                        buf=C.create_unicode_buffer(n+1)
                        shell.DragQueryFileW(w,i,buf,n+1)
                        paths.append(Path(buf.value))
                    self.waiting.append(paths)
                finally:
                    shell.DragFinish(w)
                return 0
            return common.DefSubclassProc(hwnd,msg,w,l)
        self.proc=callback
        if not common.SetWindowSubclass(self.hwnd,self.proc,1,0):
            raise OSError('Windows drag and drop could not be initialized')
        shell.DragAcceptFiles(self.hwnd,True)

    def take(self):
        """The next dropped group of paths, or None."""
        return self.waiting.pop(0) if self.waiting else None

    def close(self):
        shell.DragAcceptFiles(self.hwnd,False)
        common.RemoveWindowSubclass(self.hwnd,self.proc,1)
