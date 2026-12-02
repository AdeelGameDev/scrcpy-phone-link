@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Phone-Link

rem ---------------------------------------------------------------------------
rem  Launch-Phone.bat  -  one-click scrcpy launcher for a wireless Android phone.
rem  Finds Python, then hands over to Phone-Link.py.
rem  Any arguments are passed straight through, e.g.:
rem      Launch-Phone.bat --screen-off
rem      Launch-Phone.bat --host 192.168.1.50
rem ---------------------------------------------------------------------------

set "PYEXE="

where py >nul 2>&1
if %errorlevel%==0 set "PYEXE=py -3"
if defined PYEXE goto :run

where python >nul 2>&1
if %errorlevel%==0 set "PYEXE=python"
if defined PYEXE goto :run

if exist "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
if defined PYEXE goto :run

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PYEXE goto :run

echo [!] Python 3 was not found on this PC.
echo     Install it from https://www.python.org/downloads/
echo     (tick "Add python.exe to PATH" during setup)
echo.
pause
exit /b 1

:run
if not exist "%~dp0scrcpy\scrcpy.exe" (
  echo [!] scrcpy.exe is missing from "%~dp0scrcpy\".
  echo     Download scrcpy-win64 from:
  echo       https://github.com/Genymobile/scrcpy/releases
  echo     and extract it into that folder.
  echo.
  pause
  exit /b 1
)

%PYEXE% "%~dp0Phone-Link.py" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo [!] Phone-Link exited with code %RC%.
  echo.
  pause
)

exit /b %RC%
