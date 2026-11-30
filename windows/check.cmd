@echo off
setlocal
set KITVER=0.1
set ACTION=check
title A7S open gate kit %KITVER% - %ACTION%
echo ======================================================================
echo  A7S open gate kit %KITVER%  -  %ACTION%
echo  Stage 1: 3:2 window, about 1.185x crop. ILCE-7S, firmware 3.20 only. Check only: nothing is written to the camera memory.
echo ======================================================================
set "PYEXE="
where py >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE where python >nul 2>nul && set "PYEXE=python"
if not defined PYEXE (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ and run this again.
  goto :end
)
if not defined A7S_HOST set /p A7S_HOST=Camera IP address (shown on the Tweak Developer tab, e.g. 192.168.1.50):
%PYEXE% "%~dp0..\a7s_open_gate.py" %ACTION% --host "%A7S_HOST%"
:end
echo.
echo (%ACTION% finished, kit %KITVER%)
pause
endlocal
