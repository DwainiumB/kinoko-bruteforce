"""Build only the optional search worker from a matching prebuilt Kinoko checkout."""
from pathlib import Path
import subprocess as sp
import shutil,sys,tempfile

here=Path(__file__).resolve().parent
root=here.parent
up=Path(sys.argv[1]).resolve()
if sp.check_output(['git','-C',up,'rev-parse','HEAD'],text=True).strip()!=(root/'KINOKO_COMMIT').read_text().strip():
    sys.exit('Use the Kinoko revision specified by KINOKO_COMMIT')
flags=['-std=c++23','-O3','-flto','-fno-exceptions','-fno-rtti','-ffp-contract=off',
       '-fshort-wchar','-fno-math-errno','-fno-trapping-math','-DREVOLUTION','-DNDEBUG',
       '-I'+str(up/'include'),'-I'+str(up/'source'),'-I'+str(here)]
def replace(s,old,new):
    if s.count(old)!=1:
        sys.exit('Unexpected source layout: '+old)
    return s.replace(old,new)
with tempfile.TemporaryDirectory(dir=here) as scratch:
    path=Path(scratch)
    rail=up/'source/game/field/RailInterpolator.cc'
    text=replace(rail.read_text(),'''    pos = CalcCubicBezierPos(t, transition);
    dir = calcCubicBezierTangentDir(t, transition);''','#include "rail_cache.inc"')
    (path/rail.name).write_text('unsigned long long railHits=0,railMisses=0;\n'+text)
    obj=rail.name+'.obj'
    sp.run(['g++',*flags,'-fno-asynchronous-unwind-tables','--param','inline-unit-growth=1000',
            '-I'+str(rail.parent),'-c',rail.name,'-o',obj],cwd=path,check=True)
    shutil.copyfile(up/'build/liblibkinoko.a',path/'cache.a')
    sp.run(['gcc-ar','rcs','cache.a',obj],cwd=path,check=True)
    worker=replace((here/'ksw.cc').read_text(),'printf("ok %llu %llu %llu %d\\n",','printf("ok %llu %llu %llu %d %llu %llu\\n",')
    worker=replace(worker,'g_slotOverflow ? 1 : 0);','g_slotOverflow ? 1 : 0,railHits,railMisses);\n            railHits=railMisses=0;')
    (path/'ksw.cc').write_text('extern unsigned long long railHits,railMisses;\n'+worker)
    sp.run(['g++',*flags,'-flto-partition=one','-fno-access-control','ksw.cc','cache.a',
            '-static','-o','ksw-rail.exe'],cwd=path,check=True)
    (path/'ksw-rail.exe').replace(here/'ksw-rail.exe')
