@echo off
rem Drag a folder of ghosts onto this file to search it. Works with the packed download and with the source code.
setlocal
cd /d "%~dp0"
title Kinoko CPU brute-forcer
if exist "%~dp0kinoko-search.exe" (set RUN="%~dp0kinoko-search.exe") else (set RUN=python "%~dp0cpu_beam.py")
if exist "%~dp0kinoko-search.exe" (set CHECK="%~dp0kinoko-search.exe" check) else (set CHECK=python "%~dp0check.py")
if not "%~1"=="" goto run_args
echo To search, drag a folder of ghosts onto Search.bat.
echo Or type the folder's path here and press Enter. Leave it empty to check the setup.
echo.
set "TARGET="
set /p "TARGET=Ghost folder: "
if not defined TARGET goto check
set "TARGET=%TARGET:"=%"
%RUN% "%TARGET%"
goto done
:run_args
%RUN% %*
goto done
:check
%CHECK%
:done
echo.
pause
