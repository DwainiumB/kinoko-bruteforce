@echo off
setlocal
cd /d "%~dp0"
python -B suite.py %*
pause
