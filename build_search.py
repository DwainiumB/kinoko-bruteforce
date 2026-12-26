"""Build the optional search extension with MinGW and this CPython version."""
from pathlib import Path
import subprocess
import sys
import sysconfig

if __name__=='__main__':
    root=Path(__file__).resolve().parent
    suffix=sysconfig.get_config_var('EXT_SUFFIX')
    dll=Path(sys.base_prefix)/f'python{sys.version_info.major}{sys.version_info.minor}.dll'
    tmp=root/('_search_native.build'+suffix)
    subprocess.run(['g++','-std=c++20','-O3','-ffp-contract=off','-Wall','-Wextra',
                    '-shared','-static','-I'+sysconfig.get_path('include'),'search_native.cpp',
                    str(dll),'-o',str(tmp)],check=True,cwd=root)  # the relative name keeps this folder's path out of the file
    tmp.replace(root/('_search_native'+suffix))
