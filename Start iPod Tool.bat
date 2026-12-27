@echo off
setlocal
title iPod Tool
pushd "%~dp0"

if not exist "ipod_tool.py" goto notunzipped
if exist "%~d0\iPod_Control" goto onipod

rem Skip setup if it was done before and still works
if exist ".venv\Scripts\python.exe" ".venv\Scripts\python.exe" -c "import mutagen" >nul 2>nul && goto run

set "PY="
set "CHECK=import sys; sys.exit(sys.version_info < (3, 10))"
py -3 -c "%CHECK%" >nul 2>nul && set "PY=py -3"
if not defined PY call python -c "%CHECK%" >nul 2>nul && set "PY=call python"
if not defined PY goto nopython

echo Setting up. This needs the internet and takes a minute...
%PY% -m venv --clear .venv || goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto failed

:run
".venv\Scripts\python.exe" ipod_tool.py %*
pause
popd
exit /b

:notunzipped
echo The rest of the tool is missing. If you opened this from inside a ZIP file,
echo close this, right-click the ZIP file, choose "Extract All", and start it from there.
goto stop

:onipod
echo The tool is on the iPod itself. Move it to a folder on this computer first.
goto stop

:nopython
echo This needs Python 3.10 or newer. Get it from https://www.python.org/downloads/
echo then double-click this file again.
goto stop

:failed
echo.
echo Setup didn't finish. The lines above say why; often it's the internet connection.

:stop
echo.
pause
popd
exit /b 1
