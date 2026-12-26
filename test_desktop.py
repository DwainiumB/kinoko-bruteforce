"""Short integration test of Windows file drops, controls and checkpoint replay."""
import ctypes as C
from pathlib import Path
import time, tempfile, tkinter as tk
import desktop as ui
import win_drop
from refine import verify

def drop(app,path):
    kernel=C.WinDLL('kernel32')
    kernel.GlobalAlloc.argtypes=[C.c_uint,C.c_size_t]
    kernel.GlobalAlloc.restype=C.c_void_p
    kernel.GlobalLock.argtypes=[C.c_void_p]
    kernel.GlobalLock.restype=C.c_void_p
    kernel.GlobalUnlock.argtypes=[C.c_void_p]
    import struct
    data=struct.pack('<IiiII',20,0,0,0,1)+(str(path)+'\0\0').encode('utf-16-le')
    h=kernel.GlobalAlloc(0x42,len(data))
    C.memmove(kernel.GlobalLock(h),data,len(data))
    kernel.GlobalUnlock(h)
    # Posted, not sent: Windows then delivers it inside Tk's event loop, like a real drop.
    win_drop.user.PostMessageW.argtypes=[C.c_void_p,C.c_uint,C.c_size_t,C.c_ssize_t]
    win_drop.user.PostMessageW(app.drops.hwnd,0x233,h,0)

def main():
    with tempfile.TemporaryDirectory(dir=ui.RUNS) as tmp:
        ui.RUNS=Path(tmp)
        root=tk.Tk()
        root.geometry('+2200+40')
        app=ui.Desktop(root)
        errors=[]
        ui.mb.showerror=lambda title,msg:errors.append(str(msg))
        root.report_callback_exception=lambda *info:errors.append(str(info))
        def wait(condition,sec=12):
            start=time.monotonic()
            while time.monotonic()-start<sec:
                root.update()
                assert not errors,errors
                if condition():return
                time.sleep(.03)
            raise AssertionError((app.badge.cget('text'),app.metrics))
        try:
            root.update()
            root.geometry('1060x790+2200+40');app.menus['Search'].invoke('Whole race');app.toggle_more.invoke();root.update()
            print('layout',app.inputs['wide'].winfo_ismapped(),app.start.winfo_ismapped(),app.table.winfo_height())
            assert app.inputs['wide'].winfo_ismapped() and app.start.winfo_ismapped()
            source=ui.HOME/'suite-inputs'/'ryf-rta-0-58-648.rkg'
            drop(app,source)
            wait(lambda:app.source==source)
            app.values['workers'].set('4')
            app.values['seconds'].set('20s')
            app.start.invoke()
            wait(lambda:len(app.history)>1 and app.metrics.get('frames',0)>0)
            assert not app.show_folder.winfo_ismapped()
            app.pause.invoke()
            wait(lambda:app.metrics.get('paused'))
            t=app.metrics['seconds'];frames=app.metrics['frames']
            time.sleep(.65);root.update()
            assert t==app.metrics['seconds'] and frames==app.metrics['frames']
            app.pause.invoke()
            wait(lambda:not app.metrics['paused'] and app.metrics['frames']>frames)
            app.stop.invoke()
            wait(lambda:app.proc is None)
            folder=app.folder
            root.update()
            assert app.show_folder.winfo_ismapped()
            opened=[];real=ui.os.startfile;ui.os.startfile=opened.append
            app.show_folder.invoke();ui.os.startfile=real
            assert opened==[folder] and list(folder.glob('*-best.rkg'))
            print('Stopped',app.metrics,app.history[-1])
            app.load([source]);root.update()
            assert not app.show_folder.winfo_ismapped()
            app.open_run(folder)
            assert app.locked and app.values['workers'].get()=='4'
            ui.fd.asksaveasfilename=lambda **kw:str(Path(tmp)/'export.rkg')
            app.export.invoke()
            verify(Path(tmp)/'export.rkg',app.history[-1]['ms'])
            app.values['seconds'].set('3s')
            app.start.invoke()
            wait(lambda:app.proc is None)
            assert app.metrics['frames']>frames and app.metrics['seconds']>=t+2.9
            print('Reopened',app.metrics)
            verify(folder/'rYF-Spear-best.rkg',app.history[-1]['ms'])
            app.load([source,ui.HOME/'start-68706.rkg'])
            assert len(app.files)==2
            app.values['strategy'].set('Beam')
            app.values['seconds'].set('0')
            app.start.invoke()
            wait(lambda:app.metrics.get('frames',0)>0)
            app.pause.invoke()
            wait(lambda:app.metrics.get('paused'))
            ui.mb.askyesno=lambda *args:True
            app.close()
            wait(lambda:app.destroyed)
            assert not errors,errors
            assert ui.read(app.folder/'checkpoint.json')['strategy']=='beam'
            verify(next(app.folder.glob('*-best.rkg')),app.history[-1]['ms'])
            print('Stop on close while paused passed')
            print('Drag and drop, settings, live counters, pause/resume, stop, export and restart passed.')
        finally:
            if app.proc:
                app.send('stop')
                app.proc.wait(timeout=10)
            app.proc=None
            if not app.destroyed:app.close()
if __name__=='__main__':main()
