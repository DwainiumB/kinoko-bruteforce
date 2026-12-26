@echo off
cd /d "%~dp0"
python -B refine.py %*
pause
