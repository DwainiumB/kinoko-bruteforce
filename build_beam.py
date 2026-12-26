"""Build the optional Beam helper with MinGW-w64. No Kinoko rebuild required."""
from pathlib import Path
import subprocess
root=Path(__file__).resolve().parent
if __name__=='__main__':
    tmp=root/'beam_native.build.dll'
    subprocess.run(['g++','-std=c++20','-O3','-ffp-contract=off','-Wall','-Wextra',
                    '-shared','-static','-o',str(tmp),str(root/'beam_native.cpp')],check=True)
    tmp.replace(root/'beam_native.dll')
