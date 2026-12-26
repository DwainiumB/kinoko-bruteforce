@echo off
cd /d "%~dp0"
python -B recover.py --wide --last 640 --samples 96 --limit 2500 --seed 3 %*
pause
