@echo off
setlocal
cd /d "%~dp0"
start "" pythonw.exe -B "%~dp0desktop.py" %*
