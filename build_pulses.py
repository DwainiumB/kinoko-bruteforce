"""Build the optional CPU pulse generator with MinGW-w64."""
import subprocess
from pathlib import Path

if __name__=='__main__':
    root=Path(__file__).resolve().parent
    tmp=root/'pulse_native.build.dll'
    subprocess.run(['g++','-std=c++20','-O3','-ffp-contract=off','-Wall','-Wextra',
                    '-shared','-static','-o',str(tmp),str(root/'pulse_native.cpp')],check=True)
    tmp.replace(root/'pulse_native.dll')
