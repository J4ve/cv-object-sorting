@echo off
setlocal EnableExtensions
title HarveyRobot
rem Double-click this to run the HarveyRobot sorting loop from this repository's own code.
rem The first run on a computer sets the loop up here (tools\robot-loop\install.py with this
rem folder as --dest): a Python environment in .venv-detector, the YOLO26n weights, and
rem src\robot\profile.json and runs.json. Then it starts tools\robot-loop\HarveyRobot-live.cmd
rem with nothing to type: the live view opens in the browser with the robot stopped, the page
rem shows the motor warning, its Watch runs on the camera alone, and only its Start drives the
rem wheels.
cd /d "%~dp0"
set "PY=%~dp0.venv-detector\Scripts\python.exe"
if exist "%PY%" if exist "src\robot\profile.json" goto run

echo ==========================================================================
echo  First run here: setting up the robot loop in %~dp0
echo  It needs the Internet once and can take 10 minutes. Leave this window open.
echo ==========================================================================
set "BASE="
py -3.12 --version >nul 2>&1 && set "BASE=py -3.12"
if not defined BASE python -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1 && set "BASE=python"
if not defined BASE (
  echo PROBLEM: Python 3.12 is not installed. Install it from python.org, then run this again.
  goto end
)
rem The trailing dot keeps the folder's last backslash from escaping the closing quote.
%BASE% tools\robot-loop\install.py --dest "%~dp0."
if errorlevel 1 (
  echo.
  echo PROBLEM: The setup stopped before it finished; the lines above say why.
  echo Run this again when the computer is online. It starts the setup over.
  goto end
)
if not exist "%PY%" goto end

:run
set "CODE="
for /f "delims=" %%c in ('git -C "%~dp0." log -1 "--format=%%h %%cd" "--date=format:%%b %%d %%H:%%M" 2^>nul') do set "CODE=%%c"
echo  HarveyRobot sorting loop, from %~dp0
if defined CODE echo  Code: commit %CODE%
echo  The live view opens in the browser with the robot stopped.
echo  There, Watch runs it on the camera alone, Start drives the robot, Stop stops either.
echo  Type quit here to end.
call "%~dp0tools\robot-loop\HarveyRobot-live.cmd" --no-prompt
goto :eof

:end
echo.
echo Press any key to close this window.
pause >nul
