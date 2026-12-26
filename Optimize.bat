@echo off
setlocal
cd /d "%~dp0"
if not "%~1"=="" goto args
echo Drag matching ghosts or a folder onto Optimize.bat for automatic optimization.
echo Or enter a path below. Press Enter for options.
set "target="
set /p "target=Ghost or folder: "
if not defined target goto help
python -B optimizer.py "%target:"=%"
goto done
:help
python -B optimizer.py --help
goto done
:args
python -B optimizer.py %*
:done
pause
